"""Run a real agent and prove, from its own event stream, whether a skill loaded.

Used by the live tests (nak/test_live_canary.py) and the real-home check
(python -m nak.check_real_home); `nak test` will build on it.

The reply alone proves nothing: every agent here has a shell, and with no skill
installed both Claude Code and Codex found this repo and read the skill file
themselves. So each agent's evidence comes from its event stream:

  claude       run with only the Skill tool (--tools Skill --strict-mcp-config); the init
               event lists the skill, and a Skill tool call names it
  codex        `codex debug prompt-input` (no model call) lists the skill under the
               expected skills folder, and its FIRST shell command reads the installed
               SKILL.md (output contains `name: <skill>`)
  antigravity  its FIRST tool call is read_file on the installed SKILL.md (a read after a
               listing or search means its discovery missed the skill)

No tool call may name the repo, and agents get an environment with every mention of
the repo removed (Codex found it through $env:PWD and other variables).
"""
from __future__ import annotations

import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

TIMEOUT = 300
CODEX_MODEL = "gpt-5.6-luna"


class AgentMissing(Exception):
    """The agent's CLI isn't installed, or it isn't signed in."""


@dataclass
class Evidence:
    reply: str = ""
    delivered: bool | None = None       # None = this agent doesn't report its skills
    triggered: bool = False             # loaded from the skill folder, per the rules above
    tool_calls: list = field(default_factory=list)
    raw: str = ""                       # the event stream, for logs


# ---------------------------------------------------------------- helpers

def events(stdout: str):
    for line in stdout.splitlines():
        try:
            yield json.loads(line)
        except ValueError:
            continue


def norm(p) -> str:
    """Absolute, case-folded, NOT resolved: the installed path is a link into the repo."""
    return os.path.normcase(os.path.abspath(str(p)))


def _slashes(s: str) -> str:
    return re.sub(r"[\\/]+", "/", s).lower()


def mentions_repo(args, repo: Path) -> bool:
    """Any tool argument naming the repo, however its slashes are written or escaped."""
    s = _slashes(json.dumps(args))
    return _slashes(str(repo)) in s or f"/{repo.name.lower()}/" in s


def agent_env(env: dict, cwd: Path, repo: Path) -> dict:
    """env minus every hint of where the repo is, with PWD set to cwd."""
    def names_repo(v: str) -> bool:
        return norm(repo) in os.path.normcase(v) or repo.name.lower() in v.lower()
    out = {k: v for k, v in env.items() if k not in ("OLDPWD", "PWD") and not (k != "PATH" and names_repo(v))}
    out["PATH"] = os.pathsep.join(p for p in env.get("PATH", "").split(os.pathsep) if p and not names_repo(p))
    out["PWD"] = str(cwd)
    return out


def _which(name: str, env: dict) -> str:
    exe = shutil.which(name, path=env.get("PATH"))
    if exe is None:
        raise AgentMissing(f"{name} CLI not installed")
    return exe


def _popen(cmd, cwd, env):
    return subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace",
                            start_new_session=(sys.platform != "win32"))


def kill_tree(proc):
    """End the process and everything it started (killing a .cmd launcher alone leaves codex.exe)."""
    if proc.poll() is not None and sys.platform == "win32":
        return
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


def _read_events(proc, stop_types=("turn.completed", "turn.failed"), timeout=TIMEOUT):
    """Yield (line, event) until a stop event, EOF, or the deadline, even if the agent goes silent."""
    deadline = time.monotonic() + timeout
    q = queue.Queue()
    threading.Thread(target=lambda: [q.put(l) for l in proc.stdout] + [q.put(None)], daemon=True).start()
    while True:
        try:
            line = q.get(timeout=max(0.1, deadline - time.monotonic()))
        except queue.Empty:
            return
        if line is None:
            return
        try:
            e = json.loads(line)
        except ValueError:
            e = {}
        yield line, e
        if e.get("type") in stop_types or time.monotonic() > deadline:
            return


# ---------------------------------------------------------------- Claude Code

def claude(prompt: str, cwd: Path, env: dict, skill: str = "kit-canary") -> Evidence:
    exe = _which("claude", env)
    proc = _popen([exe, "-p", prompt, "--model", "haiku", "--tools", "Skill", "--strict-mcp-config",
                   "--output-format", "stream-json", "--verbose"], cwd, env)
    ev, lines = Evidence(), []
    try:
        for line, e in _read_events(proc, stop_types=("result",)):
            lines.append(line)
            if e.get("type") == "system" and e.get("subtype") == "init":
                ev.delivered = skill in (e.get("skills") or [])
            elif e.get("type") == "assistant":
                for c in e["message"]["content"]:
                    if c.get("type") == "tool_use":
                        ev.tool_calls.append((c["name"], c["input"]))
                        if c["name"] == "Skill" and c["input"].get("skill") == skill:
                            ev.triggered = True
            elif e.get("type") == "result":
                ev.reply = e.get("result") or ""
    finally:
        kill_tree(proc)
    ev.raw = "".join(lines)
    return ev


# ---------------------------------------------------------------- Antigravity

def antigravity(prompt: str, cwd: Path, env: dict, skill_md: Path) -> Evidence:
    exe = _which("agy", env)
    proc = _popen([exe, "-p", prompt, "--output-format", "stream-json"], cwd, env)
    ev, lines, want = Evidence(), [], norm(skill_md)
    try:
        for line, e in _read_events(proc, stop_types=()):
            lines.append(line)
            step = e.get("step_update") or {}
            if step.get("tool_name") and step.get("state") == "DONE":
                params = step.get("tool_info", {}).get("parameters", {})
                ev.tool_calls.append((step["tool_name"], params))
                if (len(ev.tool_calls) == 1 and step["tool_name"] == "read_file"
                        and norm(params.get("Path", "")) == want):
                    ev.triggered = True
            if e.get("event") == "result":
                ev.reply = e["result"].get("response") or ""
                break
    finally:
        kill_tree(proc)
    ev.raw = "".join(lines)
    return ev


# ---------------------------------------------------------------- Codex

def codex_home(real_codex_dir: Path, scratch: Path) -> Path:
    """A scratch CODEX_HOME holding only copies of the sign-in and config, so the real
    ~/.codex isn't used or written. Delete it afterwards: it holds a copy of the sign-in.
    (~/.agents/skills still comes from the real profile; Codex ignores HOME/USERPROFILE.)"""
    scratch.mkdir(parents=True, exist_ok=True)
    for name in ("auth.json", "config.toml"):
        if (real_codex_dir / name).is_file():
            shutil.copy(real_codex_dir / name, scratch / name)
    if not (scratch / "auth.json").is_file():
        raise AgentMissing("codex is not signed in (no ~/.codex/auth.json); run codex login")
    return scratch


def codex_listed(prompt: str, cwd: Path, env: dict, skill: str = "kit-canary") -> list[str]:
    """Skills folders Codex would show the model this skill from (no model call)."""
    run = subprocess.run([_which("codex", env), "debug", "prompt-input", prompt], cwd=cwd, env=env,
                         stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
                         errors="replace", timeout=120)
    text = run.stdout.replace("\\n", "\n")
    roots = dict(re.findall(r"- `(r\d+)` = `([^`]+)`", text))
    hits = re.findall(rf"- {re.escape(skill)}: .*?\(file: (r\d+)/{re.escape(skill)}/SKILL\.md\)", text)
    return [roots.get(r, r) for r in hits]


def codex(prompt: str, cwd: Path, env: dict, skill_md: Path, skills_folder: Path,
          skill: str = "kit-canary") -> Evidence:
    """env must already hold a scratch CODEX_HOME (see codex_home)."""
    exe = _which("codex", env)
    ev = Evidence()
    ev.delivered = any(norm(w) == norm(skills_folder) for w in codex_listed(prompt, cwd, env, skill))
    proc = _popen([exe, "exec", "--json", "-s", "read-only", "--skip-git-repo-check", "-C", str(cwd),
                   "-m", CODEX_MODEL, prompt], cwd, env)
    want, lines = norm(skill_md), []
    try:
        for line, e in _read_events(proc):
            lines.append(line)
            item = e.get("item") or {}
            if e.get("type") == "item.completed" and item.get("type") == "command_execution":
                cmd = item.get("command", "")
                ev.tool_calls.append(("shell", {"command": cmd}))
                flat = re.sub(r"\\+", "/", cmd)                 # Codex doubles backslashes
                paths = re.findall(rf"[\w.:/-]*{re.escape(skill)}/SKILL\.md", flat)
                reads_installed = any(norm(cwd / p) == want or norm(p) == want for p in paths)
                if (len(ev.tool_calls) == 1 and reads_installed
                        and f"name: {skill}" in item.get("aggregated_output", "")):
                    ev.triggered = True
            elif e.get("type") == "item.completed" and item.get("type") == "agent_message":
                ev.reply = item.get("text") or ""
    finally:
        kill_tree(proc)
    ev.raw = "".join(lines)
    return ev

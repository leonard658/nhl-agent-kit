"""Live check that kit-canary loads in each real agent (opt-in: pytest -m live).

The reply alone proves nothing: an agent with a shell can search the disk, find
this repo and read core/kit-canary/SKILL.md itself (Claude Code did exactly that).
So each case reads the agent's own event stream and requires evidence that the
skill came from the agent's skill folder:

  claude       only the Skill tool is available (--tools Skill, no MCP servers), the
               init event lists kit-canary, and a Skill call names kit-canary
  codex        `codex debug prompt-input` (no model call) lists kit-canary under the
               project's .agents/skills root, and its FIRST shell command reads the
               installed SKILL.md (its output must contain `name: kit-canary`). Codex has a
               shell and, in a control run with no skill, found this repo and read the file
               itself, so the no-repo check matters here too.
  antigravity  its FIRST tool call is read_file on the installed SKILL.md. It has no tool
               limit, so it can also find the file by searching; a read that comes after
               a listing or search means discovery missed the skill (this is how we saw
               that it skips junctions). No tool call may touch this repo either.

Each agent also runs once with no skill installed (a control): it must not trigger
or produce the marker.

The skill is installed by nak itself (`nak --home <temp project> apply --yes`), so
this also proves agents follow nak's links (a junction on Windows without
Developer Mode). With the temp project as nak's home, targets.toml's ~/.claude/skills
and ~/.agents/skills land exactly on Claude Code's and Codex's project-scope folders,
and Antigravity reads project-scope .agents/skills too. The real home is never
written. Agents run with the real environment (real home) because they keep their
sign-in there.
"""
import os
import sys
import json
import queue
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import pytest
import yaml

from nak.conftest import REAL_HOME

REPO = Path(__file__).resolve().parents[1]
SKILL = REPO / "core" / "kit-canary"
MARKER = "KIT-CANARY-OK kit-canary v1"


@dataclass
class Evidence:
    reply: str = ""
    delivered: bool | None = None       # None = this agent doesn't report its skills
    triggered: bool = False
    tool_calls: list = field(default_factory=list)


def _events(stdout: str):
    for line in stdout.splitlines():
        try:
            yield json.loads(line)
        except ValueError:
            continue


def _norm(p) -> str:
    """Absolute, case-folded, NOT resolved: the installed path is a link into the repo."""
    return os.path.normcase(os.path.abspath(str(p)))


def _mentions_repo(args) -> bool:
    """Any tool argument naming this repo, however its slashes are written or escaped."""
    s = re.sub(r"[\\/]+", "/", json.dumps(args)).lower()
    repo = re.sub(r"[\\/]+", "/", str(REPO)).lower()
    return repo in s or "downloads/nhl-agent-kit" in s


def claude_evidence(stdout: str, skill_md: Path) -> Evidence:
    ev = Evidence()
    for e in _events(stdout):
        if e.get("type") == "system" and e.get("subtype") == "init":
            ev.delivered = "kit-canary" in (e.get("skills") or [])
        elif e.get("type") == "assistant":
            for c in e["message"]["content"]:
                if c.get("type") == "tool_use":
                    ev.tool_calls.append((c["name"], c["input"]))
                    if c["name"] == "Skill" and c["input"].get("skill") == "kit-canary":
                        ev.triggered = True
        elif e.get("type") == "result":
            ev.reply = e.get("result") or ""
    return ev


def antigravity_evidence(stdout: str, skill_md: Path) -> Evidence:
    ev = Evidence()
    want = _norm(skill_md)
    for e in _events(stdout):
        step = e.get("step_update") or {}
        if step.get("tool_name") and step.get("state") == "DONE":
            params = step.get("tool_info", {}).get("parameters", {})
            ev.tool_calls.append((step["tool_name"], params))
            if (len(ev.tool_calls) == 1 and step["tool_name"] == "read_file"
                    and _norm(params.get("Path", "")) == want):
                ev.triggered = True
        if e.get("event") == "result":
            ev.reply = e["result"].get("response") or ""
    return ev


# agent -> (project-scope skill folder, command, evidence parser). Test-only knowledge for
# now; it moves into targets.toml if nak ever writes project scope.
AGENTS = {
    "claude": (".claude/skills",
               lambda p: ["claude", "-p", p, "--model", "haiku", "--tools", "Skill", "--strict-mcp-config",
                          "--output-format", "stream-json", "--verbose"],
               claude_evidence),
    "antigravity": (".agents/skills",
                    lambda p: ["agy", "-p", p, "--output-format", "stream-json"],
                    antigravity_evidence),
}

CODEX_LIVE = {"codex": ".agents/skills"}    # run by run_codex(), not the generic runner


def codex_home(tmp: Path) -> Path:
    """A scratch CODEX_HOME with only the sign-in, so the real ~/.codex isn't used or written.
    (~/.agents/skills still comes from the real profile; Codex ignores HOME/USERPROFILE.)"""
    real = Path(REAL_HOME) / ".codex"
    home = tmp / "codex-home"
    home.mkdir()
    for name in ("auth.json", "config.toml"):
        if (real / name).is_file():
            shutil.copy(real / name, home / name)
    if not (home / "auth.json").is_file():
        pytest.skip("codex is not signed in (no ~/.codex/auth.json)")
    return home


def codex_delivered(cwd: Path, env: dict, prompt: str, folder: Path) -> tuple[bool, list[str]]:
    """Ask Codex which skills it would show the model (no model call)."""
    run = subprocess.run([shutil.which("codex", path=env.get("PATH")), "debug", "prompt-input", prompt],
                         cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                         text=True, encoding="utf-8", errors="replace", timeout=120)
    text = run.stdout.replace("\\n", "\n")
    roots = dict(re.findall(r"- `(r\d+)` = `([^`]+)`", text))
    hits = re.findall(r"- kit-canary: .*?\(file: (r\d+)/kit-canary/SKILL\.md\)", text)
    where = [roots.get(r, r) for r in hits]
    return any(_norm(w) == _norm(folder) for w in where), where


def _kill_tree(proc):
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
    else:
        proc.kill()


def run_codex(prompt: str, project: Path, env: dict, installed: bool) -> Evidence:
    exe = shutil.which("codex", path=env.get("PATH"))
    if exe is None:
        pytest.skip("codex CLI not installed")
    env = {**env, "CODEX_HOME": str(codex_home(project.parent))}
    folder = project / ".agents" / "skills"
    try:
        ev = Evidence()
        ev.delivered, where = codex_delivered(project, env, prompt, folder)
        if not installed and where:
            pytest.skip(f"kit-canary is installed for real at {where}; the control can't run")
        # Popen + stop at turn.completed: on Windows `codex exec` can stay alive after the turn
        # (a leftover background command), and killing the .cmd shim doesn't end codex.exe.
        proc = subprocess.Popen([exe, "exec", "--json", "-s", "read-only", "--skip-git-repo-check",
                                 "-C", str(project), "-m", "gpt-5.6-luna", prompt],
                                cwd=project, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace")
        deadline = time.monotonic() + 300
        want = _norm(project / ".agents" / "skills" / "kit-canary" / "SKILL.md")
        lines = queue.Queue()
        threading.Thread(target=lambda: [lines.put(l) for l in proc.stdout] + [lines.put(None)], daemon=True).start()
        try:
            while True:
                try:
                    line = lines.get(timeout=max(0.1, deadline - time.monotonic()))
                except queue.Empty:
                    break                                    # silent past the deadline
                if line is None:
                    break
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                item = e.get("item") or {}
                if e.get("type") == "item.completed" and item.get("type") == "command_execution":
                    cmd = item.get("command", "")
                    ev.tool_calls.append(("shell", {"command": cmd}))
                    flat = re.sub(r"\\+", "/", cmd)            # Codex writes paths with doubled backslashes
                    paths = re.findall(r"[\w.:/-]*kit-canary/SKILL\.md", flat)
                    reads_installed = any(_norm(project / x) == want or _norm(x) == want for x in paths)
                    if (len(ev.tool_calls) == 1 and reads_installed
                            and "name: kit-canary" in item.get("aggregated_output", "")):
                        ev.triggered = True
                elif e.get("type") == "item.completed" and item.get("type") == "agent_message":
                    ev.reply = item.get("text") or ""
                if e.get("type") in ("turn.completed", "turn.failed") or time.monotonic() > deadline:
                    break
        finally:
            _kill_tree(proc)
        return ev
    finally:
        shutil.rmtree(env["CODEX_HOME"], ignore_errors=True)     # holds a copy of the sign-in

_tests = yaml.safe_load((SKILL / "tests.yaml").read_text(encoding="utf-8"))
LIVE_AGENTS = list(AGENTS) + list(CODEX_LIVE)
CASES = [(agent, kind, prompt, True)
         for agent in LIVE_AGENTS
         for kind in ("should_trigger", "should_not_trigger")
         for prompt in _tests[kind]]
CASES += [(agent, "control_no_skill", _tests["should_trigger"][0], False) for agent in LIVE_AGENTS]


def run_agent(agent: str, prompt: str, project: Path, env: dict) -> Evidence:
    folder, command, parse = AGENTS[agent]
    cmd = command(prompt)
    exe = shutil.which(cmd[0], path=env.get("PATH"))
    if exe is None:
        pytest.skip(f"{agent} CLI not installed")
    cmd[0] = exe
    run = subprocess.run(cmd, cwd=project, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                         text=True, encoding="utf-8", errors="replace", timeout=300)
    if run.returncode != 0 and not run.stdout.strip():
        pytest.fail(f"{agent} failed (exit {run.returncode}): {run.stderr.strip()[-400:]}")
    return parse(run.stdout, project / folder / "kit-canary" / "SKILL.md")


# In a temp project Antigravity reads .agents/skills, which nak fills for Codex (a junction
# on Windows). In a real home Antigravity has its own folder, which nak copies into because
# targets.toml says junctions = false. Install the way Antigravity really gets it.
INSTALL_MODE = {"antigravity": "copy"}


def agent_env(env: dict, cwd: Path) -> dict:
    """The real environment minus every hint of where this repo is. In control runs Codex
    found the repo through $env:PWD and through variables like CLAUDE_PROJECT_DIR, then read
    the skill file from there."""
    def names_repo(v: str) -> bool:
        return _norm(REPO) in os.path.normcase(v) or "nhl-agent-kit" in v.lower()
    out = {k: v for k, v in env.items() if k not in ("OLDPWD", "PWD") and not (k != "PATH" and names_repo(v))}
    out["PATH"] = os.pathsep.join(p for p in env.get("PATH", "").split(os.pathsep) if p and not names_repo(p))
    out["PWD"] = str(cwd)
    return out


def install_with_nak(project: Path, env: dict, agent: str):
    mode = ["--mode", INSTALL_MODE[agent]] if agent in INSTALL_MODE else []
    run = subprocess.run([sys.executable, "-m", "nak", "--home", str(project), "--repo", str(REPO),
                          "apply", "--yes", "--json", *mode], cwd=project, env=env, stdin=subprocess.DEVNULL,
                         capture_output=True, text=True, encoding="utf-8")
    body = json.loads(run.stdout)
    assert run.returncode == 0 and body["data"]["applied"], run.stdout + run.stderr
    for folder in [f for f, _, _ in AGENTS.values()] + list(CODEX_LIVE.values()):
        assert os.path.lexists(project / folder / "kit-canary"), folder


@pytest.mark.live
@pytest.mark.parametrize("agent,kind,prompt,installed", CASES)
def test_canary(agent, kind, prompt, installed, tmp_path, real_env):
    project = tmp_path / "project"
    project.mkdir()
    real_env = agent_env(real_env, project)
    if installed:
        install_with_nak(project, real_env, agent)
    if agent in CODEX_LIVE:
        ev = run_codex(prompt, project, real_env, installed)
    else:
        ev = run_agent(agent, prompt, project, real_env)
    detail = f"reply={ev.reply[:200]!r} tools={ev.tool_calls}"

    assert not any(_mentions_repo(args) for _, args in ev.tool_calls), \
        f"a tool call touched the repo, so the reply can't prove the skill loaded: {detail}"
    if ev.delivered is not None:
        assert ev.delivered == installed, f"skill listed by the agent: {ev.delivered}, installed: {installed}"
    if kind == "should_trigger":
        assert ev.triggered, f"no evidence the skill was loaded from the skill folder: {detail}"
        assert MARKER in ev.reply, detail
    else:
        assert not ev.triggered, f"skill loaded but shouldn't have: {detail}"
        assert MARKER not in ev.reply, detail

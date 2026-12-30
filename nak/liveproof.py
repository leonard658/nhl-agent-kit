"""Run a real agent and prove, from its own event stream, whether a skill loaded.

Used by the live tests (nak/test_live_canary.py), the real-home check
(python -m nak.check_real_home) and `nak test`.

The reply alone proves nothing: an agent with a shell can find this repo and read the skill
file itself (Claude Code did, with no skill installed). So the evidence comes from its event
stream. Claude Code runs with only the Skill tool (--tools Skill --strict-mcp-config): the
init event lists the skill, and a Skill tool call names it.

No tool call may name the repo, and agents get an environment with every mention of
the repo removed.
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


class AgentMissing(Exception):
    """The agent's CLI isn't installed, or it isn't signed in."""


@dataclass
class Evidence:
    reply: str = ""
    delivered: bool | None = None       # the agent lists the skill (None: it never said)
    triggered: bool = False             # loaded from the skill folder, per the rules above
    tool_calls: list = field(default_factory=list)
    raw: str = ""                       # the event stream, for logs
    error: str = ""                     # the agent itself failed (not a skill result)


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
    """End the process and everything it started (killing a .cmd launcher alone leaves the agent)."""
    if proc.poll() is not None and sys.platform == "win32":
        return
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


def _read_events(proc, stop_type: str, timeout=TIMEOUT):
    """Yield (line, event) until the stop event, EOF, or the deadline, even if the agent goes silent."""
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
        if e.get("type") == stop_type or time.monotonic() > deadline:
            return


SKILL_FOLDERS = (".claude/skills",)


def strip_to_skills(project: Path):
    """After `nak --home <project> apply`, leave only the skills folders in the project.
    nak also writes roles, hooks and other agent files into that home; in a project they'd
    be project-scope config the agent picks up (Claude Code would run nak's session-check
    hook), and the skill tests prove skills alone. nak's own config and state (.config,
    .local) are left for the caller, which may move them."""
    import shutil
    keep = {Path(f).parts[0] for f in SKILL_FOLDERS}
    for top in list(project.iterdir()):
        if top.name in (".config", ".local"):
            continue
        if top.name not in keep:
            shutil.rmtree(top) if top.is_dir() and not top.is_symlink() else top.unlink()
            continue
        _prune_to(top,[project / f for f in SKILL_FOLDERS if Path(f).parts[0] == top.name])


def _prune_to(folder: Path, keep: list[Path]):
    """Remove everything under folder that isn't one of keep or on the way to one."""
    import shutil
    for c in list(folder.iterdir()):
        if any(c == k for k in keep):
            continue
        if any(k.is_relative_to(c) for k in keep) and c.is_dir() and not c.is_symlink():
            _prune_to(c, keep)
            continue
        shutil.rmtree(c) if c.is_dir() and not c.is_symlink() and not os.path.isjunction(c) else c.unlink()


# ---------------------------------------------------------------- Claude Code

def claude(prompt: str, cwd: Path, env: dict, skill: str = "kit-canary", tools: str = "Skill",
           allowed: list[str] | None = None, cmd: list[str] | None = None) -> Evidence:
    """tools: the only tools Claude gets. allowed: permission rules for them (headless runs
    deny anything not allowed). cmd: start this instead of claude (e.g. `nak run claude ...`);
    the print-mode flags are appended."""
    flags = ["-p", prompt, "--model", "haiku", "--tools", tools, "--strict-mcp-config",
             "--output-format", "stream-json", "--verbose"]
    if allowed:
        # dontAsk denies commands that would ask (cat was denied in a control run), but Claude
        # Code's built-in read-only commands (pwd, ls, find) still run. The repo guard
        # (mentions_repo) and an empty workspace are what keep a run honest, not this flag.
        flags += ["--permission-mode", "dontAsk", "--allowedTools", *allowed]
    proc = _popen([*(cmd or [_which("claude", env)]), *flags], cwd, env)
    ev, lines = Evidence(), []
    try:
        for line, e in _read_events(proc, stop_type="result"):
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


# ---------------------------------------------------------------- following help to a library skill

SHELL_TOOL = {"claude": "Bash"}         # agent -> the tool that runs shell commands


def _command(agent: str, name: str, args) -> str | None:
    """The shell command in one tool call, or None."""
    return args.get("command", "") if name == SHELL_TOOL[agent] else None


def commands(agent: str, ev: Evidence) -> list[str]:
    """The shell commands an agent ran, in order."""
    return [c for n, a in ev.tool_calls if (c := _command(agent, n, a)) is not None]


@dataclass
class HelpChain:
    help_loaded: bool = False       # help came from the agent's skill folder
    listed: bool = False            # ran `nak list --library`
    shown: bool = False             # ran `nak show <skill>`
    in_order: bool = False          # help loaded, then list, then show
    read_directly: bool = False     # opened <skill>/SKILL.md itself instead of asking nak
    marker: bool = False

    @property
    def followed(self) -> bool:
        return (self.help_loaded and self.listed and self.shown and self.in_order
                and not self.read_directly and self.marker)


def help_chain(agent: str, ev: Evidence, help_md: Path, skill: str, marker: str, cwd: Path) -> HelpChain:
    """help must come first: an agent can find `nak` on PATH by itself, so running nak alone
    proves nothing. help_md and cwd are for agents that load a skill by reading its file;
    Claude Code names it in a Skill call."""
    def first(pred):
        return next((i for i, (n, a) in enumerate(ev.tool_calls) if pred(n, a)), None)

    c = HelpChain()
    i_help = first(lambda n, a: n == "Skill" and a.get("skill") == "help")
    i_list = first(lambda n, a: "nak list --library" in (_command(agent, n, a) or ""))
    i_show = first(lambda n, a: f"nak show {skill}" in (_command(agent, n, a) or ""))
    c.help_loaded, c.listed, c.shown = i_help is not None, i_list is not None, i_show is not None
    c.in_order = c.help_loaded and c.listed and c.shown and i_help < i_list < i_show
    c.read_directly = any(f"{skill}/skill.md" in _slashes(json.dumps(a)) for _, a in ev.tool_calls)
    c.marker = marker in ev.reply
    return c

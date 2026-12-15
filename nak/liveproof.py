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

import contextlib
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


SKILL_FOLDERS = (".claude/skills", ".agents/skills", ".gemini/config/skills")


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

def antigravity(prompt: str, cwd: Path, env: dict, skill_md: Path, extra: list[str] | None = None) -> Evidence:
    exe = _which("agy", env)
    proc = _popen([exe, "-p", prompt, "--output-format", "stream-json", *(extra or [])], cwd, env)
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
                if e["result"].get("status") == "ERROR":     # seen once: "plan model not specified"
                    ev.error = e["result"].get("error") or "agent reported an error"
                break
    finally:
        kill_tree(proc)
    ev.raw = "".join(lines)
    return ev


# ---------------------------------------------------------------- Codex

KEEP = (".sandbox", "sandbox")       # name prefixes in a Codex home: its Windows sandbox setup


def test_codex_dir(real_codex_dir: Path) -> Path:
    """The one Codex home the live checks share: ~/.nak-test/codex-home. Codex's elevated
    Windows sandbox is set up once per CODEX_HOME through a UAC prompt, so a fresh scratch
    home per test meant a prompt per test (and failed commands when nobody approved it).
    Outside %TEMP%, since Codex won't put its sandbox helpers there."""
    return real_codex_dir.parent / ".nak-test" / "codex-home"


@contextlib.contextmanager
def codex_home(real_codex_dir: Path, link: Path | None = None, config: str | None = None):
    """Yield the shared test CODEX_HOME holding copies of the sign-in and config (config:
    this text instead of the real config.toml). Everything from earlier runs is cleared
    except Codex's sandbox setup; afterwards the sign-in copy is removed. link: also make
    this path (e.g. <scratch nak home>/.codex) a link to it, so nak can apply into it.
    The real ~/.codex is never used or written. (~/.agents/skills still comes from the real
    profile; Codex ignores HOME/USERPROFILE.)"""
    home = test_codex_dir(real_codex_dir)
    home.mkdir(parents=True, exist_ok=True)
    for c in list(home.iterdir()):
        if c.name.startswith(KEEP):
            continue
        try:
            shutil.rmtree(c) if c.is_dir() and not c.is_symlink() else c.unlink()
        except OSError:
            pass            # Codex's own history databases, held open by a Codex still exiting
    if not (real_codex_dir / "auth.json").is_file():
        raise AgentMissing("codex is not signed in (no ~/.codex/auth.json); run codex login")
    shutil.copy(real_codex_dir / "auth.json", home / "auth.json")
    real = real_codex_dir / "config.toml"
    text = config if config is not None else (real.read_text(encoding="utf-8") if real.is_file() else "")
    (home / "config.toml").write_text(text, encoding="utf-8")
    if link is not None:
        link.parent.mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            import _winapi
            _winapi.CreateJunction(str(home), str(link))
        else:
            os.symlink(home, link, target_is_directory=True)
    try:
        yield home
    finally:
        (home / "auth.json").unlink(missing_ok=True)            # the sign-in copy
        if link is not None and os.path.lexists(link):
            os.unlink(link) if link.is_symlink() else os.rmdir(link)


def codex_listed(prompt: str, cwd: Path, env: dict, skill: str = "kit-canary",
                 cmd: list[str] | None = None) -> list[str]:
    """Skills folders Codex would show the model this skill from (no model call).
    cmd: start this instead of codex (e.g. `nak run codex ... --`); the subcommand is appended."""
    run = subprocess.run([*(cmd or [_which("codex", env)]), "debug", "prompt-input", prompt], cwd=cwd, env=env,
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


# ---------------------------------------------------------------- following help to a library skill

def _command(agent: str, name: str, args) -> str | None:
    """The shell command in one tool call (as text, wrappers included), or None."""
    if (agent, name) in (("claude", "Bash"), ("codex", "shell")):
        return args.get("command", "")
    if agent == "antigravity" and name == "run_command":
        return json.dumps(args)
    return None


def commands(agent: str, ev: Evidence) -> list[str]:
    """The shell commands an agent ran, in order."""
    return [c for n, a in ev.tool_calls if (c := _command(agent, n, a)) is not None]


def _reads(agent: str, name: str, args, skill_md: Path, cwd: Path) -> bool:
    """Did this tool call read skill_md (the installed copy, not the repo's)?"""
    want = norm(skill_md)
    if agent == "antigravity":
        return name == "read_file" and norm(args.get("Path", "")) == want
    if agent == "codex" and name == "shell":
        flat = re.sub(r"\\+", "/", args.get("command", ""))          # Codex doubles backslashes
        found = re.findall(rf"[\w.:/-]*{re.escape(skill_md.parent.name)}/SKILL\.md", flat)
        return any(norm(cwd / p) == want or norm(p) == want for p in found)
    return False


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
    """help must come first: an agent that can't be limited to some tools (Antigravity)
    found `nak` on PATH by itself in a control run, so running nak alone proves nothing."""
    def loads_help(n, a):
        if agent == "claude":
            return n == "Skill" and a.get("skill") == "help"
        return _reads(agent, n, a, help_md, cwd)

    def first(pred):
        return next((i for i, (n, a) in enumerate(ev.tool_calls) if pred(n, a)), None)

    c = HelpChain()
    i_help = first(loads_help)
    i_list = first(lambda n, a: "nak list --library" in (_command(agent, n, a) or ""))
    i_show = first(lambda n, a: f"nak show {skill}" in (_command(agent, n, a) or ""))
    c.help_loaded, c.listed, c.shown = i_help is not None, i_list is not None, i_show is not None
    c.in_order = c.help_loaded and c.listed and c.shown and i_help < i_list < i_show
    c.read_directly = any(f"{skill}/skill.md" in _slashes(json.dumps(a)) for _, a in ev.tool_calls)
    c.marker = marker in ev.reply
    return c

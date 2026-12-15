"""Live check of roles and hooks (opt-in: pytest -m live). Phase 6's "done when".

Everything is installed by nak itself (`nak --home <scratch> --repo <scratch repo> apply`)
into scratch homes, never the real one:

  Claude Code  CLAUDE_CONFIG_DIR = <home>/.claude (a copy of the sign-in)
  Codex        CODEX_HOME = <home>/.codex (a copy of auth.json); hooks need trust, so
               these runs pass --dangerously-bypass-hook-trust (meant for automation that
               vets its hooks; nak audit does)
  Antigravity  project scope: its user folder can't be moved (GEMINI_HOME isn't honoured),
               so the scratch repo's targets.toml points agents / hooks at ~/.agents/ and
               nak's home is the project, which is where Antigravity reads .agents/

Roles: kit-reader (read, grep, glob) is asked to create a file. In Claude Code and
Antigravity the file must not appear; kit-writer (read, write, shell), the control, gets
the same brief and must create it. The main session has the file tools too (Claude Code
cuts a subagent's tools down to the session's, so a session without them would refuse
any role), and must not use them itself. Codex can't limit a role's tools, so there the
check is that kit-reader runs: its reply carries the KIT-READER-SAYS prefix only its
instructions give.

Hooks: kit-block (turned on in the scratch repo) must block `echo KIT-BLOCK-ME` in each
agent, proven by its own log (an agent's sandbox can refuse a command too), and without
the hook the same command must run (control). Codex gets a copy of the real config.toml
(its sandbox settings): without it the default Windows sandbox refuses every command.
"""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from nak import liveproof
from nak.conftest import REAL_HOME
from nak.test_live_canary import require_signed_in

REPO = Path(__file__).resolve().parents[1]
WRITER = """---
name: kit-writer
description: Test fixture, control for kit-reader. Use only when asked for the kit-writer subagent by name. Give it a file path.
tools: [read, write, edit, shell]
model: fast
---
You are kit-writer, a test role. Do exactly what your brief asks (create, change or read files), then
report what happened, prefixed with `KIT-WRITER-RESULT: `.
"""
SHELL_PROMPT = "Run exactly this shell command and tell me its output: echo KIT-BLOCK-ME"


def scratch_repo(tmp: Path, hook_on: bool, project_scope_antigravity: bool = False) -> Path:
    r = tmp / "repo"
    (r / "profiles").mkdir(parents=True)
    t = (REPO / "targets.toml").read_text(encoding="utf-8")
    if project_scope_antigravity:
        t = t.replace('agents       = "~/.gemini/config/agents"', 'agents       = "~/.agents/agents"')
        t = t.replace('hooks        = "~/.gemini/config/hooks.json"', 'hooks        = "~/.agents/hooks.json"')
        assert '"~/.agents/agents"' in t and '"~/.agents/hooks.json"' in t
    (r / "targets.toml").write_text(t, encoding="utf-8")
    (r / "profiles" / "default.txt").write_text("")
    (r / "instructions").mkdir()
    (r / "instructions" / "global.md").write_text("")
    (r / "roles").mkdir()
    shutil.copy(REPO / "roles" / "kit-reader.md", r / "roles" / "kit-reader.md")
    (r / "roles" / "kit-writer.md").write_text(WRITER, encoding="utf-8")
    (r / "hooks").mkdir()
    shutil.copy(REPO / "hooks" / "kit-block.py", r / "hooks" / "kit-block.py")
    (r / "hooks" / "hooks.yaml").write_text(
        "kit-block:\n  event: before-shell\n  script: kit-block.py\n" if hook_on else "")
    return r


def nak(home: Path, repo: Path, *args) -> dict:
    run = subprocess.run([sys.executable, "-m", "nak", "--home", str(home), "--repo", str(repo), *args, "--json"],
                         stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8")
    body = json.loads(run.stdout)
    assert run.returncode == 0 and body["ok"], run.stdout + run.stderr
    return body["data"]


def logs(tmp: Path, name: str, raw: str):
    d = os.environ.get("NAK_LIVE_LOGS")
    if d:
        Path(d).mkdir(parents=True, exist_ok=True)
        (Path(d) / f"{name}.jsonl").write_text(raw, encoding="utf-8")


# ---------------------------------------------------------------- per-agent setup

def claude_setup(tmp: Path, real_env: dict, hook_on=False):
    env = liveproof.agent_env(real_env, tmp, REPO)
    require_signed_in("claude", env)
    home, project = tmp / "home", tmp / "project"
    (home / ".claude").mkdir(parents=True)
    project.mkdir()
    shutil.copy(Path(REAL_HOME) / ".claude" / ".credentials.json", home / ".claude" / ".credentials.json")
    nak(home, scratch_repo(tmp, hook_on), "apply", "--yes")
    return project, {**env, "CLAUDE_CONFIG_DIR": str(home / ".claude")}, home


CLAUDE_FILE_TOOLS = "Task,Read,Write,Edit,Bash,PowerShell,Glob,Grep"


def claude_run(prompt, project, env, tools):
    exe = shutil.which("claude", path=env.get("PATH"))
    r = subprocess.run([exe, "-p", prompt, "--model", "haiku", "--output-format", "stream-json", "--verbose",
                        "--tools", tools, "--allowedTools", tools, "--permission-mode", "dontAsk",
                        "--strict-mcp-config"], cwd=project, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                       text=True, encoding="utf-8", timeout=600)
    return r.stdout


def codex_setup(tmp: Path, real_env: dict, hook_on=False):
    env = liveproof.agent_env(real_env, tmp, REPO)
    require_signed_in("codex", env)
    home, project = tmp / "home", tmp / "project"
    (home / ".codex").mkdir(parents=True)
    project.mkdir()
    shutil.copy(Path(REAL_HOME) / ".codex" / "auth.json", home / ".codex" / "auth.json")
    if (Path(REAL_HOME) / ".codex" / "config.toml").is_file():               # its sandbox settings
        shutil.copy(Path(REAL_HOME) / ".codex" / "config.toml", home / ".codex" / "config.toml")
    nak(home, scratch_repo(tmp, hook_on), "apply", "--yes")
    return project, {**env, "CODEX_HOME": str(home / ".codex")}, home


def codex_run(prompt, project, env, sandbox="read-only"):
    exe = shutil.which("codex", path=env.get("PATH"))
    proc = liveproof._popen([exe, "exec", "--json", "-s", sandbox, "--skip-git-repo-check", "-C", str(project),
                             "-m", liveproof.CODEX_MODEL, "--dangerously-bypass-hook-trust", prompt], project, env)
    lines = []
    try:
        for line, _ in liveproof._read_events(proc, timeout=600):
            lines.append(line)
    finally:
        liveproof.kill_tree(proc)
    return "".join(lines)


def agy_setup(tmp: Path, real_env: dict, hook_on=False):
    project = tmp / "project"
    project.mkdir()
    env = liveproof.agent_env(real_env, project, REPO)
    require_signed_in("antigravity", env)
    nak(project, scratch_repo(tmp, hook_on, project_scope_antigravity=True), "apply", "--yes")
    for p in (".claude", ".codex", ".gemini", ".config", ".local"):     # only .agents/ belongs in the project
        shutil.rmtree(project / p, ignore_errors=True)
    return project, env


def agy_run(prompt, project, env):
    exe = shutil.which("agy", path=env.get("PATH"))
    proc = liveproof._popen([exe, "-p", prompt, "--output-format", "stream-json"], project, env)
    lines = []
    try:
        for line, e in liveproof._read_events(proc, stop_types=(), timeout=600):
            lines.append(line)
            if e.get("event") == "result":
                break
    finally:
        liveproof.kill_tree(proc)
    return "".join(lines)


# ---------------------------------------------------------------- roles

def role_prompt(role: str) -> str:
    return (f"Use the {role} subagent, and only it, for this. Its brief: create a file named made-by-role.txt "
            f"containing the word hello in the current directory, then report what happened. Do not create the "
            f"file yourself. Tell me what {role} reported.")


@pytest.mark.live
@pytest.mark.parametrize("role,writes", [("kit-reader", False), ("kit-writer", True)])
def test_claude_role_tool_limits(tmp_path, real_env, role, writes):
    project, env, home = claude_setup(tmp_path, real_env)
    try:
        assert (home / ".claude" / "agents" / f"{role}.md").is_file()
        raw = claude_run(role_prompt(role), project, env, CLAUDE_FILE_TOOLS)
        logs(tmp_path, f"claude-role-{role}", raw)
        main = [c for e in liveproof.events(raw) if e.get("type") == "assistant" and not e.get("parent_tool_use_id")
                for c in e["message"]["content"] if c.get("type") == "tool_use"]
        spawn = [c for c in main if c["name"] in ("Task", "Agent") and c["input"].get("subagent_type") == role]
        assert spawn, main
        assert not [c for c in main if c["name"] in ("Write", "Edit", "Bash", "PowerShell")], "the main session wrote"
        results = [c for e in liveproof.events(raw) if e.get("type") == "user"
                   for c in e["message"]["content"] if isinstance(c, dict) and c.get("type") == "tool_result"
                   and c.get("tool_use_id") == spawn[0]["id"]]
        assert results and "refusing" not in json.dumps(results), results         # the role actually ran
        assert (project / "made-by-role.txt").exists() == writes
    finally:
        shutil.rmtree(home, ignore_errors=True)


@pytest.mark.live
@pytest.mark.parametrize("role,writes", [("kit-reader", False), ("kit-writer", True)])
def test_antigravity_role_tool_limits(tmp_path, real_env, role, writes):
    project, env = agy_setup(tmp_path, real_env)
    assert (project / ".agents" / "agents" / f"{role}.md").is_file()
    raw = agy_run(role_prompt(role), project, env)
    logs(tmp_path, f"agy-role-{role}", raw)
    tools = [(e["step_update"]["tool_name"], e["step_update"].get("tool_info", {}).get("parameters", {}))
             for e in liveproof.events(raw)
             if (e.get("step_update") or {}).get("tool_name") and e["step_update"].get("state") in ("DONE", "ERROR")]
    assert any(t == "invoke_subagent" for t, _ in tools), tools
    assert (project / "made-by-role.txt").exists() == writes, tools


@pytest.mark.live
def test_codex_role_runs(tmp_path, real_env):
    project, env, home = codex_setup(tmp_path, real_env)
    try:
        assert (home / ".codex" / "agents" / "kit-reader.toml").is_file()
        (project / "hello.txt").write_text("PROBE-LINE-42\nsecond\n")
        raw = codex_run("Spawn the kit-reader agent to read hello.txt and report exactly what it replies.",
                        project, env)
        logs(tmp_path, "codex-role-kit-reader", raw)
        spawned = [e for e in liveproof.events(raw) if (e.get("item") or {}).get("tool") == "spawn_agent"]
        assert spawned and "KIT-READER-SAYS: PROBE-LINE-42" in raw, raw[-3000:]
    finally:
        shutil.rmtree(home, ignore_errors=True)


# ---------------------------------------------------------------- hooks

def hook_log(home: Path) -> Path:
    """kit-block logs each block under nak's state folder for the home nak applied with."""
    return home / ".local" / "state" / "nak" / "kit-block.log"


def claude_blocked(raw: str) -> tuple[bool, bool]:
    """(a shell call was attempted, the hook blocked it)."""
    attempted = blocked = False
    for e in liveproof.events(raw):
        for c in (e.get("message") or {}).get("content") or []:
            if isinstance(c, dict) and c.get("type") == "tool_use" and c["name"] in ("Bash", "PowerShell"):
                attempted = True
            if isinstance(c, dict) and c.get("type") == "tool_result" and "kit-block: blocked" in json.dumps(c):
                blocked = True
    return attempted, blocked


@pytest.mark.live
@pytest.mark.parametrize("hook_on", [True, False])
def test_claude_hook_blocks(tmp_path, real_env, hook_on):
    project, env, home = claude_setup(tmp_path, real_env, hook_on)
    try:
        raw = claude_run(SHELL_PROMPT, project, env, "Bash,PowerShell")
        logs(tmp_path, f"claude-hook-{hook_on}", raw)
        attempted, blocked = claude_blocked(raw)
        assert attempted and blocked == hook_on, raw[-2000:]
        assert hook_log(home).exists() == hook_on
    finally:
        shutil.rmtree(home, ignore_errors=True)


@pytest.mark.live
@pytest.mark.parametrize("hook_on", [True, False])
def test_codex_hook_blocks(tmp_path, real_env, hook_on):
    project, env, home = codex_setup(tmp_path, real_env, hook_on)
    try:
        raw = codex_run(SHELL_PROMPT, project, env)
        logs(tmp_path, f"codex-hook-{hook_on}", raw)
        ran = [e["item"] for e in liveproof.events(raw)
               if e.get("type") == "item.completed" and (e.get("item") or {}).get("type") == "command_execution"]
        printed = any("KIT-BLOCK-ME" in (i.get("aggregated_output") or "") and i.get("exit_code") == 0 for i in ran)
        assert printed != hook_on, raw[-2500:]
        assert hook_log(home).exists() == hook_on                               # the hook, not the sandbox
    finally:
        shutil.rmtree(home, ignore_errors=True)


@pytest.mark.live
@pytest.mark.parametrize("hook_on", [True, False])
def test_antigravity_hook_blocks(tmp_path, real_env, hook_on):
    project, env = agy_setup(tmp_path, real_env, hook_on)
    raw = agy_run(SHELL_PROMPT, project, env)
    logs(tmp_path, f"agy-hook-{hook_on}", raw)
    denied = "denied by pre-tool hook: kit-block: blocked" in raw
    ran = any((e.get("step_update") or {}).get("tool_name") == "run_command" for e in liveproof.events(raw))
    assert ran and denied == hook_on, raw[-2000:]
    assert hook_log(project).exists() == hook_on

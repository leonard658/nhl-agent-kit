"""Live check of roles and hooks (opt-in: pytest -m live). Phase 6's "done when".

Everything is installed by nak itself (`nak --home <scratch> --repo <scratch repo> apply`)
into a scratch CLAUDE_CONFIG_DIR (a copy of the sign-in), never the real home.

Roles: kit-reader (read, grep, glob) is asked to create a file, which must not appear;
kit-writer (read, write, shell), the control, gets the same brief and must create it. The
main session has the file tools too (Claude Code cuts a subagent's tools down to the
session's, so a session without them would refuse any role), and must not use them itself.

Hooks: kit-block (turned on in the scratch repo) must block `echo KIT-BLOCK-ME`, proven by
its own log, and without the hook the same command must run (control).
"""
import json
import os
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


def scratch_repo(tmp: Path, hook_on: bool) -> Path:
    r = tmp / "repo"
    (r / "profiles").mkdir(parents=True)
    shutil.copy(REPO / "targets.toml", r / "targets.toml")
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


# ---------------------------------------------------------------- setup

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

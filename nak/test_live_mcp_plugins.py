"""Live check of mcp.yaml and plugins.toml (opt-in: pytest -m live). Phase 8.

nak applies into scratch homes, running the real agent CLIs where it uses them:

  MCP   kit-echo (mcp/kit-echo.py, a standard-library MCP server) must be called and its
        marker returned. Claude Code: `claude mcp add-json` into a scratch
        CLAUDE_CONFIG_DIR. Codex: [mcp_servers] in a scratch CODEX_HOME. Antigravity: its
        MCP file can't be moved out of the real home, so the scratch targets.toml points
        it at the project's .agents/mcp_config.json; headless Antigravity may refuse the
        call itself (permission), so its proof is that it calls the server's tool.
        After nak undo the server is gone. Controls: no mcp.yaml, no call.
  Plugins  a local fixture marketplace with kit-plugin (one skill, kit-plugin-probe):
        Claude Code must list kit-plugin:kit-plugin-probe in its session, Codex must list
        kit-plugin-probe in `codex debug prompt-input`; after nak undo neither does.
        Antigravity's `agy plugin install` only writes the real home, so it isn't run here.
"""
import contextlib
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
MARKER = "KIT-ECHO-OK kit-echo v1"
PROMPT = "Run the kit echo check: call the kit_echo tool with text 'live' and tell me exactly what it returned."


def scratch_repo(tmp: Path, mcp_on: bool, plugins: str = "", agy_project=False) -> Path:
    r = tmp / "repo"
    (r / "profiles").mkdir(parents=True)
    t = (REPO / "targets.toml").read_text(encoding="utf-8")
    if agy_project:
        t = t.replace('mcp          = "~/.gemini/config/mcp_config.json"', 'mcp          = "~/.agents/mcp_config.json"')
        assert '"~/.agents/mcp_config.json"' in t
    (r / "targets.toml").write_text(t, encoding="utf-8")
    (r / "profiles" / "default.txt").write_text("")
    (r / "instructions").mkdir()
    (r / "instructions" / "global.md").write_text("")
    (r / "mcp").mkdir()
    shutil.copy(REPO / "mcp" / "kit-echo.py", r / "mcp" / "kit-echo.py")
    if mcp_on:
        (r / "mcp.yaml").write_text("kit-echo:\n  script: kit-echo.py\n  approve: true\n")
    if plugins:
        (r / "plugins.toml").write_text(plugins)
    return r


def nak(home: Path, repo: Path, *args):
    run = subprocess.run([sys.executable, "-m", "nak", "--home", str(home), "--repo", str(repo), *args, "--yes"]
                         if args[0] == "apply" else
                         [sys.executable, "-m", "nak", "--home", str(home), "--repo", str(repo), *args],
                         stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8")
    assert run.returncode == 0, run.stdout + run.stderr
    return run.stdout


def claude_home(tmp: Path) -> Path:
    home = tmp / "agent-home"
    (home / ".claude").mkdir(parents=True)
    shutil.copy(Path(REAL_HOME) / ".claude" / ".credentials.json", home / ".claude" / ".credentials.json")
    return home


@contextlib.contextmanager
def codex_home(tmp: Path):
    """A scratch nak home whose .codex is the shared test Codex home (liveproof.codex_home)."""
    home = tmp / "agent-home"
    home.mkdir(parents=True)
    with liveproof.codex_home(Path(REAL_HOME) / ".codex", link=home / ".codex"):
        yield home


def run_claude(prompt, project, env):
    exe = shutil.which("claude", path=env.get("PATH"))
    r = subprocess.run([exe, "-p", prompt, "--model", "haiku", "--output-format", "stream-json", "--verbose"],
                       cwd=project, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                       encoding="utf-8", timeout=600)
    return r.stdout


# ---------------------------------------------------------------- MCP

@pytest.mark.live
@pytest.mark.parametrize("on", [True, False])
def test_claude_mcp(tmp_path, real_env, on):
    env = liveproof.agent_env(real_env, tmp_path, REPO)
    require_signed_in("claude", env)
    home, project = claude_home(tmp_path), tmp_path / "project"
    project.mkdir()
    repo = scratch_repo(tmp_path, on)
    try:
        nak(home, repo, "apply")
        env = {**env, "CLAUDE_CONFIG_DIR": str(home / ".claude")}
        raw = run_claude(PROMPT, project, env)
        called = any(c.get("type") == "tool_use" and c["name"] == "mcp__kit-echo__kit_echo"
                     for e in liveproof.events(raw) if e.get("type") == "assistant" for c in e["message"]["content"])
        assert called == on and (MARKER in raw) == on, raw[-2000:]
        if on:
            nak(home, repo, "undo")
            state = json.loads((home / ".claude" / ".claude.json").read_text(encoding="utf-8"))
            assert "kit-echo" not in (state.get("mcpServers") or {})
    finally:
        shutil.rmtree(home, ignore_errors=True)


@pytest.mark.live
@pytest.mark.parametrize("on", [True, False])
def test_codex_mcp(tmp_path, real_env, on):
    env = liveproof.agent_env(real_env, tmp_path, REPO)
    require_signed_in("codex", env)
    stack = contextlib.ExitStack()
    home, project = stack.enter_context(codex_home(tmp_path)), tmp_path / "project"
    project.mkdir()
    before = (home / ".codex" / "config.toml").read_bytes() if (home / ".codex" / "config.toml").exists() else None
    repo = scratch_repo(tmp_path, on)
    try:
        nak(home, repo, "apply")
        exe = shutil.which("codex", path=env.get("PATH"))
        proc = liveproof._popen([exe, "exec", "--json", "-s", "read-only", "--skip-git-repo-check", "-C",
                                 str(project), "-m", liveproof.CODEX_MODEL, PROMPT], project,
                                {**env, "CODEX_HOME": str(home / ".codex")})
        lines = []
        try:
            for line, _ in liveproof._read_events(proc, timeout=600):
                lines.append(line)
        finally:
            liveproof.kill_tree(proc)
        raw = "".join(lines)
        ok_calls = [e["item"] for e in liveproof.events(raw) if (e.get("item") or {}).get("type") == "mcp_tool_call"
                    and e["item"].get("status") == "completed"]
        assert bool(ok_calls) == on and (MARKER in raw) == on, raw[-2500:]
        if on:
            nak(home, repo, "undo")
            now = (home / ".codex" / "config.toml").read_bytes() if (home / ".codex" / "config.toml").exists() else None
            assert now == before
    finally:
        stack.close()                       # removes the sign-in copy and the link


@pytest.mark.live
@pytest.mark.parametrize("on", [True, False])
def test_antigravity_mcp(tmp_path, real_env, on):
    project = tmp_path / "project"
    project.mkdir()
    env = liveproof.agent_env(real_env, project, REPO)
    require_signed_in("antigravity", env)
    nak(project, scratch_repo(tmp_path, on, agy_project=True), "apply")
    for p in (".claude", ".codex", ".gemini", ".config", ".local"):
        shutil.rmtree(project / p, ignore_errors=True)
    assert (project / ".agents" / "mcp_config.json").exists() == on
    exe = shutil.which("agy", path=env.get("PATH"))
    proc = liveproof._popen([exe, "-p", PROMPT, "--output-format", "stream-json"], project, env)
    lines = []
    try:
        for line, e in liveproof._read_events(proc, stop_types=(), timeout=600):
            lines.append(line)
            if e.get("event") == "result":
                break
    finally:
        liveproof.kill_tree(proc)
    raw = "".join(lines)
    calls = [((e["step_update"].get("tool_info") or {}).get("parameters") or {}) for e in liveproof.events(raw)
             if (e.get("step_update") or {}).get("tool_name") == "call_mcp_tool"]
    called = any(c.get("ToolName") == "kit_echo" and "kit-echo" in str(c.get("ServerName")) for c in calls)
    assert called == on, raw[-2000:]


# ---------------------------------------------------------------- plugins

def market(tmp: Path) -> Path:
    m = tmp / "kit-market"
    plug = m / "kit-plugin"
    (plug / "skills" / "kit-plugin-probe").mkdir(parents=True)
    (plug / "skills" / "kit-plugin-probe" / "SKILL.md").write_text(
        "---\nname: kit-plugin-probe\ndescription: Test fixture. Use only for the kit plugin check.\n---\n"
        "Reply KIT-PLUGIN-OK.\n")
    for d in (".claude-plugin", ".codex-plugin"):
        (plug / d).mkdir()
        (plug / d / "plugin.json").write_text(json.dumps({"name": "kit-plugin", "version": "1.0.0",
                                                          "description": "Test fixture plugin", "skills": "./skills/"}))
    (m / ".claude-plugin").mkdir()
    (m / ".claude-plugin" / "marketplace.json").write_text(json.dumps(
        {"name": "kit-market", "owner": {"name": "kit"},
         "plugins": [{"name": "kit-plugin", "source": "./kit-plugin", "description": "Test fixture plugin"}]}))
    (m / ".agents" / "plugins").mkdir(parents=True)
    (m / ".agents" / "plugins" / "marketplace.json").write_text(json.dumps(
        {"name": "kit-market", "plugins": [{"name": "kit-plugin", "source": {"source": "local", "path": "./kit-plugin"}}]}))
    return m


def plugins_toml(agent: str, m: Path) -> str:
    return (f'[{agent}]\nmarketplaces = {{ kit-market = "{m.as_posix()}" }}\n'
            f'plugins = ["kit-plugin@kit-market"]\n')


@pytest.mark.live
def test_claude_plugin(tmp_path, real_env):
    env = liveproof.agent_env(real_env, tmp_path, REPO)
    require_signed_in("claude", env)
    home, project = claude_home(tmp_path), tmp_path / "project"
    project.mkdir()
    repo = scratch_repo(tmp_path, False, plugins_toml("claude", market(tmp_path)))
    env = {**env, "CLAUDE_CONFIG_DIR": str(home / ".claude")}

    def skills():
        for e in liveproof.events(run_claude("say ok", project, env)):
            if e.get("type") == "system" and e.get("subtype") == "init":
                return e.get("skills") or []
        return []
    try:
        assert "kit-plugin:kit-plugin-probe" not in skills()
        nak(home, repo, "apply")
        assert "kit-plugin:kit-plugin-probe" in skills()
        nak(home, repo, "undo")
        assert "kit-plugin:kit-plugin-probe" not in skills()
    finally:
        shutil.rmtree(home, ignore_errors=True)


@pytest.mark.live
def test_codex_plugin(tmp_path, real_env):
    env = liveproof.agent_env(real_env, tmp_path, REPO)
    require_signed_in("codex", env)
    stack = contextlib.ExitStack()
    home, project = stack.enter_context(codex_home(tmp_path)), tmp_path / "project"
    project.mkdir()
    repo = scratch_repo(tmp_path, False, plugins_toml("codex", market(tmp_path)))
    env = {**env, "CODEX_HOME": str(home / ".codex")}

    def listed():
        r = subprocess.run([shutil.which("codex", path=env.get("PATH")), "debug", "prompt-input", "hi"], cwd=project,
                           env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
                           timeout=120)
        return "kit-plugin-probe" in r.stdout
    try:
        assert not listed()
        nak(home, repo, "apply")
        assert listed()
        nak(home, repo, "undo")
        assert not listed()
    finally:
        stack.close()                       # removes the sign-in copy and the link

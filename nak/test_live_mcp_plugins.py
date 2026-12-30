"""Live check of mcp.yaml and plugins.toml (opt-in: pytest -m live). Phase 8.

nak applies into a scratch CLAUDE_CONFIG_DIR, running the real claude CLI:

  MCP      kit-echo (mcp/kit-echo.py, a standard-library MCP server), added with
           `claude mcp add-json`, must be called and its marker returned. After nak undo
           the server is gone. Control: no mcp.yaml, no call.
  Plugins  a local fixture marketplace with kit-plugin (one skill, kit-plugin-probe):
           Claude Code must list kit-plugin:kit-plugin-probe in its session; after nak
           undo it doesn't.
"""
import json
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


def scratch_repo(tmp: Path, mcp_on: bool, plugins: str = "") -> Path:
    r = tmp / "repo"
    (r / "profiles").mkdir(parents=True)
    shutil.copy(REPO / "targets.toml", r / "targets.toml")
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


# ---------------------------------------------------------------- plugins

def market(tmp: Path) -> Path:
    m = tmp / "kit-market"
    plug = m / "kit-plugin"
    (plug / "skills" / "kit-plugin-probe").mkdir(parents=True)
    (plug / "skills" / "kit-plugin-probe" / "SKILL.md").write_text(
        "---\nname: kit-plugin-probe\ndescription: Test fixture. Use only for the kit plugin check.\n---\n"
        "Reply KIT-PLUGIN-OK.\n")
    (plug / ".claude-plugin").mkdir()
    (plug / ".claude-plugin" / "plugin.json").write_text(json.dumps(
        {"name": "kit-plugin", "version": "1.0.0", "description": "Test fixture plugin", "skills": "./skills/"}))
    (m / ".claude-plugin").mkdir()
    (m / ".claude-plugin" / "marketplace.json").write_text(json.dumps(
        {"name": "kit-market", "owner": {"name": "kit"},
         "plugins": [{"name": "kit-plugin", "source": "./kit-plugin", "description": "Test fixture plugin"}]}))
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

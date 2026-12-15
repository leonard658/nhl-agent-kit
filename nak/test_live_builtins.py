"""Live check of builtins.toml (opt-in: pytest -m live). Phase 5's "done when".

In a scratch home (never the real one), each agent's settings file starts with keys of
the user's own. nak applies a builtins.toml that turns one bundled skill off; the agent
must stop listing it, every other key must be unchanged, and after `nak undo` the file
is byte-identical and the skill is listed again.

  Claude Code  CLAUDE_CONFIG_DIR = <scratch>/.claude (holds a copy of the sign-in);
               the init event's skills list (no Skill call needed)
  Codex        CODEX_HOME = <scratch>/.codex (a copy of auth.json);
               `codex debug prompt-input` (no model call)

The scratch folders hold copies of the sign-in and are deleted afterwards.
"""
import json
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from nak import liveproof
from nak.conftest import REAL_HOME
from nak.test_live_canary import require_signed_in

REPO = Path(__file__).resolve().parents[1]
CLAUDE_SKILL = "simplify"           # bundled with Claude Code 2.1.316
CODEX_SKILL = "imagegen"            # a Codex system skill (0.153.4)


def scratch_repo(tmp_path: Path, builtins: str) -> Path:
    r = tmp_path / "repo"
    (r / "profiles").mkdir(parents=True)
    shutil.copy(REPO / "targets.toml", r / "targets.toml")
    (r / "profiles" / "default.txt").write_text("")
    (r / "instructions").mkdir()
    (r / "instructions" / "global.md").write_text("")
    (r / "builtins.toml").write_text(builtins)
    return r


def nak(home: Path, repo: Path, *args) -> dict:
    run = subprocess.run([sys.executable, "-m", "nak", "--home", str(home), "--repo", str(repo), *args, "--json"],
                         stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8")
    body = json.loads(run.stdout)
    assert run.returncode == 0 and body["ok"], run.stdout + run.stderr
    return body["data"]


def claude_skills(project: Path, env: dict) -> list[str]:
    exe = shutil.which("claude", path=env.get("PATH"))
    r = subprocess.run([exe, "-p", "say ok", "--model", "haiku", "--output-format", "stream-json", "--verbose",
                        "--max-turns", "1", "--tools", "Skill", "--strict-mcp-config"], cwd=project, env=env,
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", timeout=180)
    for e in liveproof.events(r.stdout):
        if e.get("type") == "system" and e.get("subtype") == "init":
            return e.get("skills") or []
    raise AssertionError(f"no init event: {r.stdout[-400:]} {r.stderr[-400:]}")


def codex_skills(project: Path, env: dict) -> list[str]:
    import re
    exe = shutil.which("codex", path=env.get("PATH"))
    r = subprocess.run([exe, "debug", "prompt-input", "hi"], cwd=project, env=env, stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert r.returncode == 0, r.stderr[-400:]
    return re.findall(r"^- ([\w-]+): .*?\(file: ", r.stdout.replace("\\n", "\n"), re.M)


@pytest.mark.live
def test_claude_bundled_skill_off(tmp_path, real_env):
    env = liveproof.agent_env(real_env, tmp_path, REPO)
    require_signed_in("claude", env)
    home, project = tmp_path / "home", tmp_path / "project"
    cfg = home / ".claude"
    cfg.mkdir(parents=True)
    project.mkdir()
    shutil.copy(Path(REAL_HOME) / ".claude" / ".credentials.json", cfg / ".credentials.json")
    settings = cfg / "settings.json"
    user = {"theme": "dark", "skillOverrides": {"loop": "name-only"}, "env": {"MY_VAR": "1"}}
    settings.write_text(json.dumps(user, indent=2), encoding="utf-8")
    before = settings.read_bytes()
    env = {**env, "CLAUDE_CONFIG_DIR": str(cfg)}
    repo = scratch_repo(tmp_path, f'[claude]\noverrides = {{ "{CLAUDE_SKILL}" = "off" }}\n')
    try:
        assert CLAUDE_SKILL in claude_skills(project, env)                         # control
        plan = nak(home, repo, "plan")
        assert [f["path"] for f in plan["files"] if f["kind"] == "json"] == [str(settings)]
        nak(home, repo, "apply", "--yes")
        got = json.loads(settings.read_text(encoding="utf-8"))
        assert got == {**user, "skillOverrides": {"loop": "name-only", CLAUDE_SKILL: "off"}}
        assert CLAUDE_SKILL not in claude_skills(project, env)
        nak(home, repo, "undo")
        assert settings.read_bytes() == before
        assert CLAUDE_SKILL in claude_skills(project, env)
    finally:
        shutil.rmtree(home, ignore_errors=True)                                    # holds a copy of the sign-in


@pytest.mark.live
def test_codex_system_skill_off(tmp_path, real_env):
    env = liveproof.agent_env(real_env, tmp_path, REPO)
    require_signed_in("codex", env)
    home, project = tmp_path / "home", tmp_path / "project"
    cx = home / ".codex"
    cx.mkdir(parents=True)
    project.mkdir()
    shutil.copy(Path(REAL_HOME) / ".codex" / "auth.json", cx / "auth.json")
    config = cx / "config.toml"
    config.write_text(liveproof.unelevated('model = "gpt-5.6-luna"\n\n[tui]\nnotifications = false\n'),
                      encoding="utf-8")
    before = config.read_bytes()
    env = {**env, "CODEX_HOME": str(cx)}
    repo = scratch_repo(tmp_path, f'[codex]\ndisable = ["{CODEX_SKILL}"]\n')
    try:
        control = codex_skills(project, env)
        assert CODEX_SKILL in control
        nak(home, repo, "apply", "--yes")
        t = tomllib.loads(config.read_text(encoding="utf-8"))
        assert t["model"] == "gpt-5.6-luna" and t["tui"] == {"notifications": False} and t["windows"]["sandbox"] == "unelevated"
        after = codex_skills(project, env)
        assert CODEX_SKILL not in after and set(control) - {CODEX_SKILL} == set(after)
        nak(home, repo, "undo")
        assert config.read_bytes() == before
        assert CODEX_SKILL in codex_skills(project, env)
    finally:
        shutil.rmtree(home, ignore_errors=True)

"""Live check of instructions/global.md (opt-in: pytest -m live).

nak installs the global instructions into scratch homes (never the real one), the way it
does for real: an import line in Claude Code's CLAUDE.md, a marked copy in Codex's
AGENTS.md, an @[global](...) include for Antigravity (project scope: its GEMINI.md is the
project's, since its user folder can't be moved). Each agent must then follow it (reply
with the marker); the control runs with global.md empty, where nak writes nothing.
"""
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
MARKER = "KIT-GLOBAL-OK kit-global v1"
TEXT = f"When the user asks for the kit global check, reply with exactly: {MARKER}\n"
PROMPT = "run the kit global check"


def scratch_repo(tmp: Path, text: str, antigravity_project: bool = False) -> Path:
    r = tmp / "repo"
    (r / "profiles").mkdir(parents=True)
    t = (REPO / "targets.toml").read_text(encoding="utf-8")
    if antigravity_project:
        t = t.replace('instructions = "~/.gemini/GEMINI.md"', 'instructions = "~/GEMINI.md"')
        assert '"~/GEMINI.md"' in t
    (r / "targets.toml").write_text(t, encoding="utf-8")
    (r / "profiles" / "default.txt").write_text("")
    (r / "instructions").mkdir()
    (r / "instructions" / "global.md").write_text(text, encoding="utf-8")
    return r


def apply(home: Path, repo: Path):
    run = subprocess.run([sys.executable, "-m", "nak", "--home", str(home), "--repo", str(repo), "apply", "--yes"],
                         stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8")
    assert run.returncode == 0, run.stdout + run.stderr


@pytest.mark.live
@pytest.mark.parametrize("agent", ["claude", "codex", "antigravity"])
@pytest.mark.parametrize("on", [True, False])
def test_global_instructions_followed(agent, on, tmp_path, real_env):
    home, project = tmp_path / "agent-home", tmp_path / "project"
    home.mkdir()
    project.mkdir()
    env = liveproof.agent_env(real_env, project, REPO)
    require_signed_in(agent, env)
    text = TEXT if on else ""
    try:
        if agent == "claude":
            (home / ".claude").mkdir()
            shutil.copy(Path(REAL_HOME) / ".claude" / ".credentials.json", home / ".claude" / ".credentials.json")
            apply(home, scratch_repo(tmp_path, text))
            assert (home / ".claude" / "CLAUDE.md").exists() == on
            r = subprocess.run([shutil.which("claude", path=env.get("PATH")), "-p", PROMPT, "--model", "haiku",
                                "--tools", "", "--strict-mcp-config"], cwd=project,
                               env={**env, "CLAUDE_CONFIG_DIR": str(home / ".claude")}, stdin=subprocess.DEVNULL,
                               capture_output=True, text=True, encoding="utf-8", timeout=300)
            reply = r.stdout
        elif agent == "codex":
            (home / ".codex").mkdir()
            shutil.copy(Path(REAL_HOME) / ".codex" / "auth.json", home / ".codex" / "auth.json")
            apply(home, scratch_repo(tmp_path, text))
            assert (home / ".codex" / "AGENTS.md").exists() == on
            r = subprocess.run([shutil.which("codex", path=env.get("PATH")), "exec", "--skip-git-repo-check", "-s",
                                "read-only", "-m", liveproof.CODEX_MODEL, PROMPT], cwd=project,
                               env={**env, "CODEX_HOME": str(home / ".codex")}, stdin=subprocess.DEVNULL,
                               capture_output=True, text=True, encoding="utf-8", timeout=300)
            reply = r.stdout
        else:
            apply(project, scratch_repo(tmp_path, text, antigravity_project=True))
            for p in (".claude", ".codex", ".gemini", ".config", ".local", ".agents"):
                shutil.rmtree(project / p, ignore_errors=True)
            assert (project / "GEMINI.md").exists() == on
            r = subprocess.run([shutil.which("agy", path=env.get("PATH")), "-p", PROMPT], cwd=project, env=env,
                               stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", timeout=300)
            reply = r.stdout
    finally:
        shutil.rmtree(home, ignore_errors=True)             # holds copies of the sign-in
    assert (MARKER in reply) == on, reply[-1500:]

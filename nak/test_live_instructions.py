"""Live check of instructions/global.md (opt-in: pytest -m live).

nak installs the global instructions into a scratch home (never the real one), the way it
does for real: an import line in Claude Code's CLAUDE.md. Claude must then follow it (reply
with the marker); the control runs with global.md empty, where nak writes nothing.
"""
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


def scratch_repo(tmp: Path, text: str) -> Path:
    r = tmp / "repo"
    (r / "profiles").mkdir(parents=True)
    shutil.copy(REPO / "targets.toml", r / "targets.toml")
    (r / "profiles" / "default.txt").write_text("")
    (r / "instructions").mkdir()
    (r / "instructions" / "global.md").write_text(text, encoding="utf-8")
    return r


def apply(home: Path, repo: Path):
    run = subprocess.run([sys.executable, "-m", "nak", "--home", str(home), "--repo", str(repo), "apply", "--yes"],
                         stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8")
    assert run.returncode == 0, run.stdout + run.stderr


@pytest.mark.live
@pytest.mark.parametrize("on", [True, False])
def test_global_instructions_followed(on, tmp_path, real_env):
    home, project = tmp_path / "agent-home", tmp_path / "project"
    (home / ".claude").mkdir(parents=True)
    project.mkdir()
    env = liveproof.agent_env(real_env, project, REPO)
    require_signed_in("claude", env)
    try:
        shutil.copy(Path(REAL_HOME) / ".claude" / ".credentials.json", home / ".claude" / ".credentials.json")
        apply(home, scratch_repo(tmp_path, TEXT if on else ""))
        assert (home / ".claude" / "CLAUDE.md").exists() == on
        r = subprocess.run([shutil.which("claude", path=env.get("PATH")), "-p", PROMPT, "--model", "haiku",
                            "--tools", "", "--strict-mcp-config"], cwd=project,
                           env={**env, "CLAUDE_CONFIG_DIR": str(home / ".claude")}, stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, encoding="utf-8", timeout=300)
    finally:
        shutil.rmtree(home, ignore_errors=True)             # holds a copy of the sign-in
    assert (MARKER in r.stdout) == on, r.stdout[-1500:]

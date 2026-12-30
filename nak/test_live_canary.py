"""Live check that kit-canary loads in the real Claude Code (opt-in: pytest -m live).

How the evidence is read is in nak/liveproof.py. The skill is installed by nak itself
(`nak --home <temp project> apply --yes`), so this also proves Claude Code follows nak's
links (a junction on Windows without Developer Mode). With the temp project as nak's home,
targets.toml's ~/.claude/skills lands exactly on Claude Code's project-scope folder.

It also runs once with no skill installed (a control): it must not trigger or produce the
marker. The real home is never written. Claude runs with the real environment (minus any
mention of this repo) because it keeps its sign-in there.
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from nak import liveproof
from nak.core import state as statemod
from nak.core import status as statusmod

REPO = Path(__file__).resolve().parents[1]
SKILL = REPO / "core" / "kit-canary"
MARKER = "KIT-CANARY-OK kit-canary v1"

FOLDER = ".claude/skills"

_tests = yaml.safe_load((SKILL / "tests.yaml").read_text(encoding="utf-8"))
CASES = [(kind, prompt, True) for kind in ("should_trigger", "should_not_trigger") for prompt in _tests[kind]]
CASES.append(("control_no_skill", _tests["should_trigger"][0], False))


_signed_in: dict = {}


def require_signed_in(agent: str, env: dict):
    """Signing in is optional: an agent that isn't installed or signed in is skipped."""
    if agent not in _signed_in:
        agents = statemod.load_agents(REPO)
        _signed_in[agent] = statusmod.agent_status(agents[agent], env)
    s = _signed_in[agent]
    if not s.signed_in:
        pytest.skip(f"{agent}: {s.state} ({s.detail})")


def install_with_nak(project: Path, env: dict):
    run = subprocess.run([sys.executable, "-m", "nak", "--home", str(project), "--repo", str(REPO),
                          "apply", "--yes", "--json"], cwd=project, env=env, stdin=subprocess.DEVNULL,
                         capture_output=True, text=True, encoding="utf-8")
    body = json.loads(run.stdout)
    assert run.returncode == 0 and body["data"]["applied"], run.stdout + run.stderr
    liveproof.strip_to_skills(project)          # roles, hooks etc. would be project-scope config here
    assert os.path.lexists(project / FOLDER / "kit-canary")


@pytest.mark.live
@pytest.mark.parametrize("kind,prompt,installed", CASES)
def test_canary(kind, prompt, installed, tmp_path, real_env):
    project = tmp_path / "project"
    project.mkdir()
    env = liveproof.agent_env(real_env, project, REPO)
    require_signed_in("claude", env)
    if installed:
        install_with_nak(project, env)
    try:
        ev = liveproof.claude(prompt, project, env)
    except liveproof.AgentMissing as e:
        pytest.skip(str(e))
    detail = f"reply={ev.reply[:200]!r} tools={ev.tool_calls}"

    assert not any(liveproof.mentions_repo(args, REPO) for _, args in ev.tool_calls), \
        f"a tool call touched the repo, so the reply can't prove the skill loaded: {detail}"
    if ev.delivered is not None:
        assert ev.delivered == installed, f"skill listed by the agent: {ev.delivered}, installed: {installed}"
    if kind == "should_trigger":
        assert ev.triggered, f"no evidence the skill was loaded from the skill folder: {detail}"
        assert MARKER in ev.reply, detail
    else:
        assert not ev.triggered, f"skill loaded but shouldn't have: {detail}"
        assert MARKER not in ev.reply, detail

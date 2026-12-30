"""Live proof of `nak run --profile` (opt-in: pytest -m live): the session gets the
profile's skills, and Claude Code's skills folder is left alone.

Setup: a temp project as nak's home with the default profile applied (help and kit-canary
linked into the project's .claude/skills). Claude is started through nak itself
(`python -m nak --home <project> run claude --profile <p> -- <args>`), so the
real command line, including Windows' .cmd shims, is what's tested.

  claude kit-swap    init lists kit-library-probe and neither help nor kit-canary;
                     the probe is used (Skill call + marker)
  claude kit-narrow  init lists help, not kit-canary; asked for the kit canary check,
                     it doesn't load it
  claude (no run)    control: plain claude in the same project lists help and kit-canary
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from nak import liveproof
from nak.core import state as statemod
from nak.core import status as statusmod

REPO = Path(__file__).resolve().parents[1]
PROBE_MARKER = "KIT-LIBRARY-PROBE-OK kit-library-probe v1"
CANARY_MARKER = "KIT-CANARY-OK kit-canary v1"

_signed_in: dict = {}


def require_signed_in(agent: str, env: dict):
    if agent not in _signed_in:
        _signed_in[agent] = statusmod.agent_status(statemod.load_agents(REPO)[agent], env)
    if not _signed_in[agent].signed_in:
        pytest.skip(f"{agent}: {_signed_in[agent].state}")


def nak(project: Path, *argv) -> list[str]:
    return [sys.executable, "-m", "nak", "--home", str(project), "--repo", str(REPO), *argv]


@pytest.fixture
def project(tmp_path, real_env):
    p = tmp_path / "project"
    p.mkdir()
    env = liveproof.agent_env(real_env, p, REPO)
    r = subprocess.run(nak(p, "apply", "--yes", "--json"), cwd=p, env=env, stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0 and json.loads(r.stdout)["data"]["applied"], r.stdout + r.stderr
    liveproof.strip_to_skills(p)                # roles, hooks etc. would be project-scope config here
    return p, env


def links(p: Path) -> list:
    return sorted((c.name, os.readlink(c) if (c.is_symlink() or os.path.isjunction(c)) else "copy")
                  for c in (p / ".claude" / "skills").iterdir())


def claude_skills(ev: liveproof.Evidence) -> list[str]:
    for line in ev.raw.splitlines():
        e = json.loads(line) if line.startswith("{") else {}
        if e.get("type") == "system" and e.get("subtype") == "init":
            return [s for s in e.get("skills", []) if s in ("help", "kit-canary", "kit-library-probe")]
    return []


@pytest.mark.live
def test_claude_kit_swap_adds_and_hides(project):
    p, env = project
    require_signed_in("claude", env)
    before = links(p)
    ev = liveproof.claude("run the kit library probe check", p, env, skill="kit-library-probe",
                          cmd=nak(p, "run", "claude", "--profile", "kit-swap", "--"))
    assert claude_skills(ev) == ["kit-library-probe"], ev.raw[:2000]
    assert ev.triggered and PROBE_MARKER in ev.reply, f"reply={ev.reply!r} tools={ev.tool_calls}"
    assert not any(liveproof.mentions_repo(a, REPO) for _, a in ev.tool_calls)
    assert links(p) == before                                         # the skills folder is untouched


@pytest.mark.live
def test_claude_kit_narrow_hides_kit_canary(project):
    p, env = project
    require_signed_in("claude", env)
    ev = liveproof.claude("run the kit canary check", p, env, skill="kit-canary",
                          cmd=nak(p, "run", "claude", "--profile", "kit-narrow", "--"))
    assert claude_skills(ev) == ["help"], ev.raw[:2000]
    assert not ev.triggered and CANARY_MARKER not in ev.reply, f"reply={ev.reply!r} tools={ev.tool_calls}"


@pytest.mark.live
def test_claude_control_without_nak_run(project):
    p, env = project
    require_signed_in("claude", env)
    ev = liveproof.claude("run the kit canary check", p, env)
    assert sorted(claude_skills(ev)) == ["help", "kit-canary"]
    assert ev.triggered and CANARY_MARKER in ev.reply

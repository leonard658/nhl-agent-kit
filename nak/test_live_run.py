"""Live proof of `nak run --profile` (opt-in: pytest -m live): the session gets the
profile's skills, and the agent's skills folder is left alone.

Setup: a temp project as nak's home with the default profile applied (help and kit-canary
linked into the project-scope folders). Agents are started through nak itself
(`python -m nak --home <project> run <agent> --profile <p> -- <agent args>`), so the
real command line, including Windows' .cmd shims, is what's tested.

  claude kit-swap    init lists kit-library-probe and neither help nor kit-canary;
                     the probe is used (Skill call + marker)
  claude kit-narrow  init lists help, not kit-canary; asked for the kit canary check,
                     it doesn't load it
  claude (no run)    control: plain claude in the same project lists help and kit-canary
  codex kit-narrow   `codex debug prompt-input` (no model call) shows help, not kit-canary;
                     control without nak run shows both
  codex kit-swap     refused (Codex can't add a skill for one session), exit 1
  antigravity        refused for kit-narrow (no per-session setting), exit 1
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


def links(p: Path) -> dict:
    out = {}
    for f in (".claude/skills", ".agents/skills"):
        out[f] = sorted((c.name, os.readlink(c) if (c.is_symlink() or os.path.isjunction(c)) else "copy")
                        for c in (p / f).iterdir())
    return out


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
    assert links(p) == before                                         # agent folders untouched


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


@pytest.fixture
def codex_env(project, tmp_path):
    p, env = project
    require_signed_in("codex", env)
    home = liveproof.codex_home(Path(REAL_HOME) / ".codex", tmp_path / "codex-home")
    yield p, {**env, "CODEX_HOME": str(home)}
    shutil.rmtree(home, ignore_errors=True)                           # holds a copy of the sign-in


@pytest.mark.live
def test_codex_kit_narrow_hides_kit_canary(codex_env):
    p, env = codex_env
    folder = liveproof.norm(p / ".agents" / "skills")
    via_nak = nak(p, "run", "codex", "--profile", "kit-narrow", "--")
    try:
        plain_canary = liveproof.codex_listed("hi", p, env, "kit-canary")
        plain_help = liveproof.codex_listed("hi", p, env, "help")
        run_canary = liveproof.codex_listed("hi", p, env, "kit-canary", cmd=via_nak)
        run_help = liveproof.codex_listed("hi", p, env, "help", cmd=via_nak)
    except liveproof.AgentMissing as e:
        pytest.skip(str(e))
    assert [liveproof.norm(x) for x in plain_canary] == [folder]       # control: both listed without nak run
    assert [liveproof.norm(x) for x in plain_help] == [folder]
    assert run_canary == []                                           # hidden for this session
    assert [liveproof.norm(x) for x in run_help] == [folder]          # kept


@pytest.mark.live
@pytest.mark.parametrize("agent,profile,why", [("codex", "kit-swap", "can't add skills"),
                                                ("antigravity", "kit-narrow", "can't hide skills")])
def test_unsupported_sessions_are_refused(project, agent, profile, why):
    p, env = project
    r = subprocess.run(nak(p, "run", agent, "--profile", profile, "--", "--version"), cwd=p, env=env,
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert r.returncode == 1 and why in r.stderr, r.stdout + r.stderr
    assert r.stdout == ""                                             # the agent never started

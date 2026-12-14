"""Live trigger check for core/kit, the /kit command (opt-in: pytest -m live).

The default profile (help, kit, kit-canary) is installed into a temp project with nak
itself, as in test_live_canary.py, and kit's tests.yaml runs in each agent: the
should_trigger prompts must load kit from its skill folder, the should_not_trigger ones
(the canary and library-probe checks among them) must not. `nak` isn't on the agents'
PATH here, so a triggered kit can't change anything.
"""
import shutil
from pathlib import Path

import pytest
import yaml

from nak import liveproof
from nak.conftest import REAL_HOME
from nak.test_live_canary import FOLDER, install_with_nak, require_signed_in

REPO = Path(__file__).resolve().parents[1]
_tests = yaml.safe_load((REPO / "core" / "kit" / "tests.yaml").read_text(encoding="utf-8"))
CASES = [(agent, kind, prompt) for agent in FOLDER for kind in ("should_trigger", "should_not_trigger")
         for prompt in _tests[kind]]


@pytest.mark.live
@pytest.mark.parametrize("agent,kind,prompt", CASES)
def test_kit_triggers(agent, kind, prompt, tmp_path, real_env):
    project = tmp_path / "project"
    project.mkdir()
    env = liveproof.agent_env(real_env, project, REPO)
    require_signed_in(agent, env)
    install_with_nak(project, env, agent)
    skill_md = project / FOLDER[agent] / "kit" / "SKILL.md"
    assert skill_md.is_file()
    try:
        if agent == "claude":
            ev = liveproof.claude(prompt, project, env, skill="kit")
        elif agent == "antigravity":
            ev = liveproof.antigravity(prompt, project, env, skill_md)
        else:
            home = liveproof.codex_home(Path(REAL_HOME) / ".codex", tmp_path / "codex-home")
            try:
                ev = liveproof.codex(prompt, project, {**env, "CODEX_HOME": str(home)}, skill_md, project / FOLDER[agent],
                                     skill="kit")
            finally:
                shutil.rmtree(home, ignore_errors=True)
    except liveproof.AgentMissing as e:
        pytest.skip(str(e))
    detail = f"reply={ev.reply[:200]!r} tools={ev.tool_calls} error={ev.error}"
    assert not any(liveproof.mentions_repo(args, REPO) for _, args in ev.tool_calls), detail
    if agent in SLASH_AGENTS and prompt.startswith("/"):
        assert slash_followed(ev, prompt, agent), detail
    else:
        assert ev.triggered == (kind == "should_trigger"), detail


SLASH_AGENTS = ("claude", "antigravity")     # expand a typed /kit themselves (checked live)


def slash_followed(ev, prompt: str, agent: str) -> bool:
    """Claude Code and Antigravity expand a typed /kit themselves (no Skill call or file read
    in the stream). Evidence: the run does what only kit's SKILL.md says, i.e. check TMUX /
    offer the popup (no arguments) or run exactly `nak <arguments>`; for Claude also that kit
    is one of the session's slash commands. The controls run the same prompts with kit absent."""
    import json
    init = next((json.loads(l) for l in ev.raw.splitlines()
                 if '"subtype": "init"' in l or '"subtype":"init"' in l), {})
    blob = ev.reply + json.dumps(ev.tool_calls)
    args = prompt[len("/kit"):].strip()
    followed = ("TMUX" in blob or "display-popup" in blob) if not args else f"nak {args}" in blob
    return followed and (agent != "claude" or "kit" in (init.get("slash_commands") or []))


@pytest.mark.live
@pytest.mark.parametrize("prompt", [p for p in _tests["should_trigger"] if p.startswith("/")])
@pytest.mark.parametrize("agent", SLASH_AGENTS)
def test_kit_slash_control(agent, prompt, tmp_path, real_env):
    """kit absent: /kit isn't a command, and nothing follows kit's instructions."""
    project = tmp_path / "project"
    project.mkdir()
    env = liveproof.agent_env(real_env, project, REPO)
    require_signed_in(agent, env)
    if agent == "claude":
        ev = liveproof.claude(prompt, project, env, skill="kit")
    else:
        ev = liveproof.antigravity(prompt, project, env, project / ".agents" / "skills" / "kit" / "SKILL.md")
    assert not slash_followed(ev, prompt, agent), f"reply={ev.reply[:300]!r} tools={ev.tool_calls}"
    assert "display-popup" not in ev.reply

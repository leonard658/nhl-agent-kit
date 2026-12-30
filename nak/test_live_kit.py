"""Live trigger check for core/kit, the /kit command (opt-in: pytest -m live).

The default profile (help, kit, kit-canary) is installed into a temp project with nak
itself, as in test_live_canary.py, and kit's tests.yaml runs in Claude Code: the
should_trigger prompts must load kit from its skill folder, the should_not_trigger ones
(the canary and library-probe checks among them) must not. `nak` isn't on its
PATH here, so a triggered kit can't change anything.
"""
from pathlib import Path

import pytest
import yaml

from nak import liveproof
from nak.test_live_canary import FOLDER, install_with_nak, require_signed_in

REPO = Path(__file__).resolve().parents[1]
_tests = yaml.safe_load((REPO / "core" / "kit" / "tests.yaml").read_text(encoding="utf-8"))
CASES = [(kind, prompt) for kind in ("should_trigger", "should_not_trigger") for prompt in _tests[kind]]


@pytest.mark.live
@pytest.mark.parametrize("kind,prompt", CASES)
def test_kit_triggers(kind, prompt, tmp_path, real_env):
    project = tmp_path / "project"
    project.mkdir()
    env = liveproof.agent_env(real_env, project, REPO)
    require_signed_in("claude", env)
    install_with_nak(project, env)
    assert (project / FOLDER / "kit" / "SKILL.md").is_file()
    try:
        ev = liveproof.claude(prompt, project, env, skill="kit")
    except liveproof.AgentMissing as e:
        pytest.skip(str(e))
    detail = f"reply={ev.reply[:200]!r} tools={ev.tool_calls} error={ev.error}"
    assert not any(liveproof.mentions_repo(args, REPO) for _, args in ev.tool_calls), detail
    if prompt.startswith("/"):
        assert slash_followed(ev, prompt), detail
    else:
        assert ev.triggered == (kind == "should_trigger"), detail


def slash_followed(ev, prompt: str) -> bool:
    """Claude Code expands a typed /kit itself (no Skill call in the stream). Evidence: the run
    does what only kit's SKILL.md says, i.e. check TMUX / offer the popup (no arguments) or run
    exactly `nak <arguments>`, and kit is one of the session's slash commands. The controls run
    the same prompts with kit absent."""
    import json
    init = next((json.loads(l) for l in ev.raw.splitlines()
                 if '"subtype": "init"' in l or '"subtype":"init"' in l), {})
    blob = ev.reply + json.dumps(ev.tool_calls)
    args = prompt[len("/kit"):].strip()
    followed = ("TMUX" in blob or "display-popup" in blob) if not args else f"nak {args}" in blob
    return followed and "kit" in (init.get("slash_commands") or [])


@pytest.mark.live
@pytest.mark.parametrize("prompt", [p for p in _tests["should_trigger"] if p.startswith("/")])
def test_kit_slash_control(prompt, tmp_path, real_env):
    """kit absent: /kit isn't a command, and nothing follows kit's instructions."""
    project = tmp_path / "project"
    project.mkdir()
    env = liveproof.agent_env(real_env, project, REPO)
    require_signed_in("claude", env)
    ev = liveproof.claude(prompt, project, env, skill="kit")
    assert not slash_followed(ev, prompt), f"reply={ev.reply[:300]!r} tools={ev.tool_calls}"
    assert "display-popup" not in ev.reply

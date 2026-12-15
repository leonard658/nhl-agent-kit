"""Live proof for the TUI (opt-in: pytest -m live): a skill ticked in the TUI and applied
with `a` reaches each real agent.

The TUI runs under Textual's Pilot with nak's home set to a temp project, so the apply
lands in the agents' project-scope skill folders (as in nak/test_live_canary.py). Pilot
ticks kit-library-probe for every agent and presses `a`; then the agent is asked for the
probe check and must load the skill from its folder and print the marker. The control
applies the same way without the tick: no load, no marker. nak's own config and state
move out of the project before the agent runs, and the real home is never written.
"""
import asyncio
import shutil
from pathlib import Path

import pytest
import yaml

pytest.importorskip("textual")

from textual.widgets import DataTable, Static                      # noqa: E402

from nak import liveproof                                          # noqa: E402
from nak.conftest import REAL_HOME                                 # noqa: E402
from nak.core import status as statusmod                           # noqa: E402
from nak.test_live_canary import require_signed_in                 # noqa: E402
from nak.tui.app import ALL, NakApp                                # noqa: E402

REPO = Path(__file__).resolve().parents[2]
SKILL = "kit-library-probe"
MARKER = "KIT-LIBRARY-PROBE-OK kit-library-probe v1"
PROMPT = yaml.safe_load((REPO / "core" / SKILL / "tests.yaml").read_text(encoding="utf-8"))["should_trigger"][0]
FOLDER = {"claude": ".claude/skills", "codex": ".agents/skills", "antigravity": ".agents/skills"}
MODE = {"antigravity": "copy"}          # Antigravity skips junctions (see test_live_canary.py)


def apply_in_tui(project: Path, mode: str, tick: bool, monkeypatch) -> str:
    monkeypatch.setenv("NAK_HOME", str(project))
    monkeypatch.setenv("NAK_REPO", str(REPO))
    monkeypatch.setattr(statusmod, "all_status", lambda agents: {             # no auth calls from the TUI
        a: statusmod.AgentStatus(a, ag.name, ag.cli, True, None, "not checked in this test")
        for a, ag in agents.items()})

    async def go():
        app = NakApp(poll=None, mode=mode)
        async with app.run_test(size=(160, 50)) as pilot:
            await pilot.pause()
            if tick:
                t = app.query_one("#skills-table", DataTable)
                t.focus()
                t.cursor_coordinate = (t.get_row_index(SKILL), t.get_column_index(ALL))
                await pilot.press("space")
                assert app.pending == {(SKILL, None): True}
            await pilot.press("a")
            return str(app.query_one("#status", Static).render())
    return asyncio.run(go())


@pytest.mark.live
@pytest.mark.parametrize("tick", [True, False], ids=["ticked", "control"])
@pytest.mark.parametrize("agent", list(FOLDER))
def test_tui_tick_reaches_agent(agent, tick, tmp_path, real_env, monkeypatch):
    project = tmp_path / "project"
    project.mkdir()
    env = liveproof.agent_env(real_env, project, REPO)
    require_signed_in(agent, env)

    said = apply_in_tui(project, MODE.get(agent, "auto"), tick, monkeypatch)
    liveproof.strip_to_skills(project)          # roles, hooks etc. would be project-scope config here
    assert said.strip().startswith("Applied"), said
    skill_md = project / FOLDER[agent] / SKILL / "SKILL.md"
    assert skill_md.is_file() == tick
    nak_home = tmp_path / "nak-home"
    nak_home.mkdir()
    for d in (".config", ".local"):
        if (project / d).exists():
            shutil.move(project / d, nak_home / d)

    try:
        if agent == "claude":
            ev = liveproof.claude(PROMPT, project, env, skill=SKILL)
        elif agent == "antigravity":
            ev = liveproof.antigravity(PROMPT, project, env, skill_md)
        else:
            home = liveproof.codex_home(Path(REAL_HOME) / ".codex", tmp_path / "codex-home")
            try:
                ev = liveproof.codex(PROMPT, project, {**env, "CODEX_HOME": str(home)}, skill_md, project / FOLDER[agent],
                                     skill=SKILL)
            finally:
                shutil.rmtree(home, ignore_errors=True)
    except liveproof.AgentMissing as e:
        pytest.skip(str(e))
    detail = f"reply={ev.reply[:200]!r} tools={ev.tool_calls} error={ev.error}"

    assert not any(liveproof.mentions_repo(args, REPO) for _, args in ev.tool_calls), detail
    if tick:
        assert ev.triggered, f"no evidence the skill was loaded from its folder: {detail}"
        assert MARKER in ev.reply, detail
    else:
        assert not ev.triggered and MARKER not in ev.reply, detail

"""Live proof for the TUI (opt-in: pytest -m live): a profile picked in the TUI and
applied with `a`, `y` reaches each real agent.

The TUI runs under Textual's Pilot with nak's home set to a temp project, so the apply
lands in the agents' project-scope skill folders (as in nak/test_live_canary.py). Pilot
switches to the kit-swap profile (only kit-library-probe) and applies; then the agent is asked for the
probe check and must load the skill from its folder and print the marker. The control
applies the default profile the same way: no load, no marker. nak's own config and state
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
from nak.tui.app import NakApp                                     # noqa: E402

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
                app.query_one("TabbedContent").active = "profiles"
                await pilot.pause()
                t = app.query_one("#profiles-table", DataTable)
                t.cursor_coordinate = (t.get_row_index("kit-swap"), 0)
                await pilot.press("enter")
            await pilot.press("a", "y")
            await pilot.pause()
            return str(app.query_one("#status", Static).render())
    return asyncio.run(go())


@pytest.mark.live
@pytest.mark.parametrize("tick", [True, False], ids=["picked", "control"])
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
            with liveproof.codex_home(Path(REAL_HOME) / ".codex") as home:
                ev = liveproof.codex(PROMPT, project, {**env, "CODEX_HOME": str(home)}, skill_md, project / FOLDER[agent],
                                     skill=SKILL)
    except liveproof.AgentMissing as e:
        pytest.skip(str(e))
    detail = f"reply={ev.reply[:200]!r} tools={ev.tool_calls} error={ev.error}"

    assert not any(liveproof.mentions_repo(args, REPO) for _, args in ev.tool_calls), detail
    if tick:
        assert ev.triggered, f"no evidence the skill was loaded from its folder: {detail}"
        assert MARKER in ev.reply, detail
    else:
        assert not ev.triggered and MARKER not in ev.reply, detail


# ---------------------------------------------------------------- Plugins tab (real claude plugin CLI)

@pytest.mark.live
def test_tui_plugins_tab_installs_through_claude(tmp_path, real_env, monkeypatch):
    """The Plugins tab shows a declared Claude plugin pending, `a` installs it through the real
    `claude plugin` CLI (into a scratch CLAUDE_CONFIG_DIR), the tab shows it installed and a
    Claude session lists its skill; History's `u` uninstalls it and the session no longer does."""
    from nak.test_live_mcp_plugins import claude_home, market, plugins_toml, run_claude, scratch_repo
    env = liveproof.agent_env(real_env, tmp_path, REPO)
    require_signed_in("claude", env)
    home, project = claude_home(tmp_path), tmp_path / "project"
    project.mkdir()
    repo = scratch_repo(tmp_path, False, plugins_toml("claude", market(tmp_path)))
    monkeypatch.setenv("NAK_HOME", str(home))
    monkeypatch.setenv("NAK_REPO", str(repo))
    monkeypatch.setenv("PATH", env["PATH"])
    monkeypatch.setattr(statusmod, "all_status", lambda agents: {
        a: statusmod.AgentStatus(a, ag.name, ag.cli, True, None, "not checked in this test")
        for a, ag in agents.items()})
    session_env = {**env, "CLAUDE_CONFIG_DIR": str(home / ".claude")}

    def skills():
        for e in liveproof.events(run_claude("say ok", project, session_env)):
            if e.get("type") == "system" and e.get("subtype") == "init":
                return e.get("skills") or []
        return []

    def claude_rows(app):
        t = app.query_one("#plugins-table", DataTable)
        return {(str(r[1]), str(r[2])): str(r[3]) for r in (t.get_row_at(i) for i in range(t.row_count))
                if str(r[0]) == "claude"}

    async def go():
        app = NakApp(poll=None)
        async with app.run_test(size=(160, 50)) as pilot:
            await pilot.pause()
            app.query_one("TabbedContent").active = "plugins"
            await pilot.pause()
            before = claude_rows(app)
            await pilot.press("a", "y")
            await pilot.pause()
            after = claude_rows(app)
            listed = skills()
            app.query_one("TabbedContent").active = "history"
            await pilot.pause()
            await pilot.press("u")
            await pilot.pause()
            undone = claude_rows(app)
            return before, after, listed, undone, str(app.query_one("#status", Static).render())

    try:
        assert "kit-plugin:kit-plugin-probe" not in skills()
        before, after, listed, undone, said = asyncio.run(go())
        assert before == {("marketplace", "kit-market"): "pending", ("plugin", "kit-plugin@kit-market"): "pending"}
        assert after == {("marketplace", "kit-market"): "installed", ("plugin", "kit-plugin@kit-market"): "installed"}
        assert "kit-plugin:kit-plugin-probe" in listed
        assert said.startswith("Undid"), said
        assert undone == before
        assert "kit-plugin:kit-plugin-probe" not in skills()
    finally:
        shutil.rmtree(home, ignore_errors=True)

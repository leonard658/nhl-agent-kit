"""The TUI, driven by Textual's Pilot in a fake home. No real agent is started: sign-in
checks are faked, and the Launch tab starts a fake agent program that records its
arguments."""
import asyncio
import contextlib
import functools
import json
import os
import sys
from pathlib import Path

import pytest

pytest.importorskip("textual")

from textual.widgets import DataTable, Select, SelectionList, Static, TextArea   # noqa: E402

from nak.core import ops, status                                                   # noqa: E402
from nak.tui.app import ALL, AskScreen, NakApp, TextScreen                          # noqa: E402

AGENTS = ("claude", "codex", "antigravity")


def add_skill(repo, rel, body="Body.\n"):
    d = repo / rel
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(f"---\nname: {d.name}\ndescription: {d.name} fixture.\n---\n{body}")
    return d


@pytest.fixture
def world(fake_repo, fake_home, monkeypatch):
    """kit-canary linked everywhere; lib-skill in the library; cc-only for Claude.
    Profiles: default (kit-canary), other (lib-skill)."""
    add_skill(fake_repo, "core/lib-skill", "LIB-SKILL-BODY\n")
    add_skill(fake_repo, "agents/claude/cc-only")
    (fake_repo / "profiles" / "other.txt").write_text("lib-skill\n")
    ops.apply(ops.make_plan()[1])

    def fake_status(agents):
        return {a: status.AgentStatus(a, ag.name, ag.cli, a != "antigravity",
                                      True if a == "claude" else None, "fake") for a, ag in agents.items()}
    monkeypatch.setattr(status, "all_status", fake_status)
    return fake_repo


def tui(poll=None):
    """Run the decorated async test body inside app.run_test(); it gets (app, pilot)."""
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            async def go():
                app = NakApp(poll=poll)
                async with app.run_test(size=(160, 50)) as pilot:
                    await pilot.pause()
                    await fn(app, pilot, *args, **kwargs)
            asyncio.run(go())
        return wrapper
    return deco


def table(app, id_) -> DataTable:
    return app.query_one(f"#{id_}", DataTable)


def cell(app, skill, col):
    t = table(app, "skills-table")
    return str(t.get_cell(skill, col))


def plan_text(app) -> str:
    return str(app.query_one("#plan", Static).render())


def status_text(app) -> str:
    return str(app.query_one("#status", Static).render())


async def goto(app, pilot, skill, col):
    t = table(app, "skills-table")
    t.focus()
    t.cursor_coordinate = (t.get_row_index(skill), t.get_column_index(col))
    await pilot.pause()


def enabled(home):
    return home / ".config" / "nak" / "enabled"


def linked(home, agent, name):
    folder = {"claude": ".claude/skills", "codex": ".agents/skills", "antigravity": ".gemini/config/skills"}[agent]
    return os.path.lexists(home / folder / name)


# ---------------------------------------------------------------- skills tab

@tui()
async def check_start(app, pilot):
    assert cell(app, "kit-canary", "claude") == "on" and cell(app, "lib-skill", "codex") == "off"
    assert cell(app, "cc-only", "codex") == "-"
    assert "nothing to apply" in plan_text(app)


def test_starts_with_the_machine_state(world):
    check_start()


@tui()
async def toggle_all_then_apply(app, pilot, home):
    await goto(app, pilot, "lib-skill", ALL)
    await pilot.press("space")
    assert app.pending == {("lib-skill", None): True}
    assert [cell(app, "lib-skill", a) for a in AGENTS] == ["on *"] * 3
    assert "+ link   lib-skill → " in plan_text(app) and "1 pending change" in plan_text(app)
    assert not enabled(home).exists() and not linked(home, "claude", "lib-skill")      # nothing written yet
    await pilot.press("a")
    assert enabled(home).read_text(encoding="utf-8") == "lib-skill\n"
    assert all(linked(home, a, "lib-skill") for a in AGENTS)
    assert app.pending == {} and "Applied: 3 steps" in status_text(app)
    assert cell(app, "lib-skill", "claude") == "on"


def test_toggle_all_agents_then_apply(world, fake_home):
    toggle_all_then_apply(fake_home)


@tui()
async def toggle_one_then_discard(app, pilot, home):
    await goto(app, pilot, "kit-canary", "codex")
    await pilot.press("space")
    assert cell(app, "kit-canary", "codex") == "off *" and cell(app, "kit-canary", "claude") == "on"
    assert "- link   kit-canary → codex" in plan_text(app)
    await pilot.press("escape")
    assert app.pending == {} and cell(app, "kit-canary", "codex") == "on"
    assert "nothing to apply" in plan_text(app) and "discarded" in status_text(app)
    assert not enabled(home).exists() and linked(home, "codex", "kit-canary")


def test_toggle_one_agent_then_discard(world, fake_home):
    toggle_one_then_discard(fake_home)


@tui()
async def toggle_twice(app, pilot):
    await goto(app, pilot, "lib-skill", "claude")
    await pilot.press("space", "space")
    assert app.pending == {} and "0 pending changes" in plan_text(app)


def test_toggling_twice_leaves_nothing_pending(world):
    toggle_twice()


@tui()
async def all_on_then_one_off(app, pilot, home):
    await goto(app, pilot, "lib-skill", ALL)
    await pilot.press("space")
    await goto(app, pilot, "lib-skill", "claude")
    await pilot.press("space")
    assert [cell(app, "lib-skill", a) for a in AGENTS] == ["off", "on *", "on *"]
    await pilot.press("a")
    assert [linked(home, a, "lib-skill") for a in AGENTS] == [False, True, True]


def test_all_on_then_one_agent_off(world, fake_home):
    all_on_then_one_off(fake_home)


@tui()
async def agent_only_cell(app, pilot):
    await goto(app, pilot, "cc-only", "codex")
    await pilot.press("space")
    assert app.pending == {} and "only for claude" in status_text(app)
    await goto(app, pilot, "cc-only", ALL)
    await pilot.press("space")
    assert app.pending == {("cc-only", None): True}
    assert cell(app, "cc-only", "claude") == "on *" and cell(app, "cc-only", "codex") == "-"


def test_agent_only_skill_cells(world):
    agent_only_cell()


@tui()
async def show_skill(app, pilot):
    await goto(app, pilot, "lib-skill", "skill")
    await pilot.press("enter")
    assert isinstance(app.screen, TextScreen)
    assert "LIB-SKILL-BODY" in app.screen.query_one(TextArea).text
    await pilot.press("escape")
    assert not isinstance(app.screen, TextScreen)


def test_enter_shows_skill_md(world):
    show_skill()


@tui()
async def search(app, pilot):
    await goto(app, pilot, "kit-canary", "codex")
    await pilot.press("space")
    await pilot.press("slash", "l", "i", "b")
    t = table(app, "skills-table")
    assert [r.value for r in t.rows] == ["lib-skill"]
    await pilot.press("escape")                                   # leaves the search box, keeps pending
    assert app.focused is t and app.pending == {("kit-canary", "codex"): False}


def test_search_filters_and_escape_keeps_pending(world):
    search()


# ---------------------------------------------------------------- refresh and conflicts

@tui(poll=0.05)
async def refresh(app, pilot):
    ops.set_enabled("lib-skill", True)                            # another terminal changes things
    await pilot.pause(0.5)
    assert cell(app, "lib-skill", "claude") == "on"
    assert "+ link   lib-skill" in plan_text(app) and "0 pending changes" in plan_text(app)


def test_refreshes_when_something_changes_outside(world):
    refresh()


@tui()
async def stale(app, pilot, home):
    await goto(app, pilot, "lib-skill", ALL)
    await pilot.press("space")
    ops.set_enabled("kit-canary", False, "claude")                # changed after the preview
    await pilot.press("a")
    assert "stale_changes" in status_text(app)
    assert not linked(home, "claude", "lib-skill")
    assert enabled(home).read_text(encoding="utf-8") == "-kit-canary claude\n"
    assert app.pending == {("lib-skill", None): True}             # kept, so it can be applied again
    await pilot.press("a")
    assert linked(home, "claude", "lib-skill") and not linked(home, "claude", "kit-canary")


def test_apply_after_an_outside_change_refuses_then_works(world, fake_home):
    stale(fake_home)


# ---------------------------------------------------------------- agents, profiles, history

@tui()
async def agents_tab(app, pilot):
    await app.workers.wait_for_complete()
    await pilot.pause()
    t = table(app, "agents-table")
    assert [str(t.get_cell("claude", c)) for c in t.columns][:3] == ["Claude Code", "signed in", "1 / 1"]
    assert str(t.get_row("antigravity")[1]) == "not installed"
    assert str(t.get_row("codex")[1]) == "unknown"


def test_agents_tab(world):
    agents_tab()


@tui()
async def profiles(app, pilot, home, repo):
    t = table(app, "profiles-table")
    assert [str(t.get_row(k)[0]) for k in ("default", "other")] == ["*", ""]
    app.query_one("TabbedContent").active = "profiles"
    t.focus()
    t.cursor_coordinate = (t.get_row_index("other"), 0)
    await pilot.press("enter")
    assert (home / ".config" / "nak" / "profile").read_text() == "other\n"
    assert "Profile is now other (was default)" in status_text(app)
    assert "+ link   lib-skill" in plan_text(app) and "- link   kit-canary" in plan_text(app)
    await pilot.press("a")
    assert linked(home, "claude", "lib-skill") and not linked(home, "claude", "kit-canary")
    await pilot.press("s")
    assert isinstance(app.screen, AskScreen)
    await pilot.press(*"mine", "enter")
    assert (repo / "profiles" / "mine.txt").read_text().splitlines()[1:] == ["lib-skill"]
    assert "Saved profiles/mine.txt (1 skills)" in status_text(app)
    assert "mine" in [r.value for r in t.rows]
    await pilot.press("s")
    await pilot.press(*"mine", "enter")
    assert "profile_exists" in status_text(app)
    await pilot.press("s", "escape")
    assert not isinstance(app.screen, AskScreen)


def test_profiles_tab_switch_apply_save(world, fake_home, fake_repo):
    profiles(fake_home, fake_repo)


@tui()
async def history(app, pilot, home):
    await goto(app, pilot, "lib-skill", "claude")
    await pilot.press("space", "a")
    t = table(app, "history-table")
    assert t.row_count == 2 and str(t.get_row_at(0)[4]) == "undo next"
    assert "lib-skill" in str(t.get_row_at(0)[2])
    app.query_one("TabbedContent").active = "history"
    t.focus()
    await pilot.press("u")
    assert not linked(home, "claude", "lib-skill") and "Undid" in status_text(app)
    assert str(t.get_row_at(0)[1]) == "undone"
    await pilot.press("u", "u")
    assert "nothing_to_undo" in status_text(app)


def test_history_tab_and_undo(world, fake_home):
    history(fake_home)


# ---------------------------------------------------------------- launch

@pytest.fixture
def fake_agents(tmp_path, monkeypatch):
    """claude / codex / agy programs on PATH that record their arguments and exit 5."""
    bindir = tmp_path / "fakebin"
    bindir.mkdir()
    record = tmp_path / "launched.json"
    script = bindir / "fake_agent.py"
    script.write_text("import json, os, sys\n"
                      "with open(os.environ['NAK_FAKE_RECORD'], 'a') as f:\n"
                      "    f.write(json.dumps(sys.argv[1:]) + '\\n')\n"
                      "sys.exit(5)\n")
    for name in ("claude", "codex", "agy"):
        if sys.platform == "win32":
            (bindir / f"{name}.cmd").write_text(f'@"{sys.executable}" "{script}" %*\r\n')
        else:
            f = bindir / name
            f.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
            f.chmod(0o755)
    monkeypatch.setenv("PATH", str(bindir) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("NAK_FAKE_RECORD", str(record))
    return record


def launch_info(app):
    return str(app.query_one("#launch-info", Static).render())


async def choose(app, pilot, agent, profile):
    app.query_one("TabbedContent").active = "launch"
    app.query_one("#launch-agent", Select).value = agent
    await pilot.pause()
    app.query_one("#launch-profile", Select).value = profile
    await pilot.pause()


@tui()
async def launch_choices(app, pilot):
    await choose(app, pilot, "claude", "other")
    sl = app.query_one("#launch-skills", SelectionList)
    assert sorted(sl.selected) == ["lib-skill"]
    names = lambda: [sl.get_option_at_index(i).value for i in range(sl.option_count)]
    assert names() == ["cc-only", "kit-canary", "lib-skill"]
    assert "claude with other: +lib-skill -kit-canary" in launch_info(app)
    assert not app.query_one("#launch-start").disabled
    sl.select("kit-canary")
    await pilot.pause()
    assert "claude with custom set: +lib-skill" in launch_info(app) and "-kit-canary" not in launch_info(app)
    await choose(app, pilot, "codex", "other")
    assert names() == ["kit-canary", "lib-skill"]                 # Claude-only skills aren't offered
    assert app.query_one("#launch-start").disabled
    assert "Can't start: Codex can't add skills" in launch_info(app)
    await choose(app, pilot, "codex", "default")
    sl.deselect("kit-canary")
    await pilot.pause()
    assert not app.query_one("#launch-start").disabled and "codex with custom set: -kit-canary" in launch_info(app)
    await choose(app, pilot, "antigravity", "other")
    assert app.query_one("#launch-start").disabled and "Can't start" in launch_info(app)


def test_launch_tab_greys_out_what_an_agent_cant_do(world):
    launch_choices()


@tui()
async def launch_run(app, pilot, record, home):
    handed = []

    @contextlib.contextmanager
    def hand_over():
        handed.append("in")
        yield
        handed.append("out")
    app.hand_over = hand_over
    await choose(app, pilot, "claude", "other")
    expected = app.check_launch()
    await pilot.click("#launch-start")
    await pilot.pause()
    assert handed == ["in", "out"]
    argv = json.loads(record.read_text().splitlines()[0])
    assert argv == expected["flags"]
    folder = Path(expected["session_dir"])
    assert (folder / ".claude" / "skills" / "lib-skill").exists()
    assert json.loads((folder / "settings.json").read_text()) == {"skillOverrides": {"kit-canary": "off"}}
    assert "claude exited with code 5" in status_text(app)
    assert linked(home, "claude", "kit-canary") and not linked(home, "claude", "lib-skill")   # global set untouched


def test_launch_starts_the_agent_with_the_session_flags(world, fake_agents, fake_home):
    launch_run(fake_agents, fake_home)


@tui()
async def launch_refused(app, pilot, record):
    handed = []
    app.hand_over = lambda: handed.append(1) or contextlib.nullcontext()
    await choose(app, pilot, "codex", "other")
    await app.run_action("launch")
    assert not record.exists() and handed == []                   # the terminal is never handed over


def test_launch_never_starts_a_refused_session(world, fake_agents):
    launch_refused(fake_agents)


# ---------------------------------------------------------------- bare nak

def test_bare_nak_json_is_a_usage_error(nak):
    code, out, _ = nak("--json")
    body = json.loads(out)
    assert code == 2 and body["command"] == "tui" and body["error"]["code"] == "tui_json"


def test_bare_nak_without_a_terminal(nak, monkeypatch):
    opened = []
    import nak.tui.app as appmod
    monkeypatch.setattr(appmod, "main", lambda: opened.append(1) or 0)   # a broken guard fails, not hangs
    code, out, err = nak()
    assert code == 1 and "needs a terminal" in err and opened == []


def test_bare_nak_without_textual(nak, monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True, raising=False)
    monkeypatch.setitem(sys.modules, "nak.tui.app", None)          # import fails
    code, out, err = nak()
    assert code == 1 and "pip install -e '.[tui]'" in err


def test_bare_nak_opens_the_tui(nak, monkeypatch):
    opened = []
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True, raising=False)
    import nak.tui.app as appmod
    monkeypatch.setattr(appmod, "main", lambda: opened.append(1) or 0)
    code, out, err = nak()
    assert code == 0 and opened == [1]


@tui()
async def partly_on(app, pilot, home):
    await goto(app, pilot, "lib-skill", "codex")
    await pilot.press("space", "a")
    await goto(app, pilot, "lib-skill", ALL)
    await pilot.press("space")                                   # on for one agent: all-agents turns it on
    assert [cell(app, "lib-skill", a) for a in AGENTS] == ["on *", "on", "on *"]
    await pilot.press("space")                                   # on for all: all-agents turns it off
    assert [cell(app, "lib-skill", a) for a in AGENTS] == ["off", "off *", "off"]


def test_all_agents_toggle_on_a_partly_on_skill(world, fake_home):
    partly_on(fake_home)


@tui()
async def focus_and_mode(app, pilot, home):
    assert app.focused is table(app, "skills-table")             # space works straight away in a terminal
    app.mode = "copy"
    await goto(app, pilot, "lib-skill", "claude")
    await pilot.press("space", "a")
    assert (home / ".claude" / "skills" / "lib-skill" / ".nak-copy").is_file()


def test_starts_focused_on_skills_and_applies_in_its_mode(world, fake_home):
    focus_and_mode(fake_home)


# ---------------------------------------------------------------- context

@tui()
async def context(app, pilot):
    app.query_one("TabbedContent").active = "context"
    await pilot.pause()
    t = table(app, "context-table")
    rows = [tuple(str(c) for c in t.get_row_at(i)) for i in range(t.row_count)]
    assert ("claude", "skill", "kit-canary", "kit") in rows
    assert ("codex", "mcp", "gh", "kit") in rows
    assert ("claude", "role", "kit-reader", "kit") in rows
    assert app.focused is t                                   # its keys work as soon as it opens


def test_context_tab(world, fake_repo):
    (fake_repo / "mcp.yaml").write_text("gh:\n  url: https://example.com/mcp\n  agents: [codex]\n")
    (fake_repo / "roles").mkdir()
    (fake_repo / "roles" / "kit-reader.md").write_text("---\nname: kit-reader\ndescription: x\n---\nbody\n")
    context()


@tui()
async def groups_column(app, pilot):
    assert cell(app, "kit-grouped", "group") == "kit-cat" and cell(app, "lib-skill", "group") == ""
    await pilot.press("slash", "k", "i", "t", "-", "c", "a", "t")
    assert [r.value for r in table(app, "skills-table").rows] == ["kit-grouped"]


def test_skills_tab_shows_groups_and_search_matches_them(world):
    add_skill(world, "core/kit-cat/kit-grouped")
    groups_column()

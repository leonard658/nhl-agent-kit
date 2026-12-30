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

from textual.widgets import DataTable, Select, Static, TextArea                  # noqa: E402

from nak.core import ops, status                                                   # noqa: E402
from nak.tui.app import AskScreen, ConfirmScreen, NakApp, TextScreen, plan_lines   # noqa: E402


def add_skill(repo, rel, body="Body.\n"):
    d = repo / rel
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(f"---\nname: {d.name}\ndescription: {d.name} fixture.\n---\n{body}")
    return d


@pytest.fixture
def world(fake_repo, fake_home, monkeypatch):
    """kit-canary linked; lib-skill and cc-only in the library.
    Profiles: default (kit-canary), other (lib-skill)."""
    add_skill(fake_repo, "core/lib-skill", "LIB-SKILL-BODY\n")
    add_skill(fake_repo, "agents/claude/cc-only")
    (fake_repo / "profiles" / "other.txt").write_text("lib-skill\n")
    ops.apply(ops.make_plan()[1])

    def fake_status(agents):
        return {a: status.AgentStatus(a, ag.name, ag.cli, True, True, "fake") for a, ag in agents.items()}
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
    """The plan `a` would show, plus the one line on screen."""
    line = str(app.query_one("#plan", Static).render())
    return "\n".join([line, *(plan_lines(app.plan) if app.plan else [])])


async def apply(app, pilot):
    """a, read the plan, y."""
    await pilot.press("a")
    assert isinstance(app.screen, ConfirmScreen)
    await pilot.press("y")
    await pilot.pause()


def status_text(app) -> str:
    return str(app.query_one("#status", Static).render())


async def goto(app, pilot, skill, col="on"):
    app.query_one("TabbedContent").active = "skills"
    await pilot.pause()
    t = table(app, "skills-table")
    t.focus()
    t.cursor_coordinate = (t.get_row_index(skill), t.get_column_index(col))
    await pilot.pause()


def default(repo):
    return repo / "profiles" / "default.txt"


def linked(home, name):
    return os.path.lexists(home / ".claude" / "skills" / name)


# ---------------------------------------------------------------- skills tab

@tui()
async def check_start(app, pilot):
    assert app.query_one("TabbedContent").active == "launch" and app.focused.id == "launch-start"
    assert cell(app, "kit-canary", "on") == "on" and cell(app, "lib-skill", "on") == "off"
    assert [str(c.label) for c in table(app, "skills-table").ordered_columns] == \
        ["skill", "group", "in default", "description"]
    tabs = [p.id for p in app.query("TabPane")]
    assert "agents" not in tabs and tabs[0] == "launch"
    assert plan_text(app) == "Everything is applied"
    await pilot.press("a")
    assert status_text(app) == "Nothing to apply."


def test_starts_on_launch_with_the_machine_state(world):
    check_start()


@tui()
async def toggle_then_apply(app, pilot, home, repo):
    await goto(app, pilot, "lib-skill")
    await pilot.press("space")
    assert default(repo).read_text() == "kit-canary\nlib-skill\n"
    assert cell(app, "lib-skill", "on") == "on" and "in profiles/default.txt" in status_text(app)
    assert plan_text(app).startswith("1 change not applied to Claude Code: a reviews") and "+ link   lib-skill" in plan_text(app)
    assert not linked(home, "lib-skill")                # the profile changed, Claude Code's folder didn't
    await pilot.press("a")
    assert isinstance(app.screen, ConfirmScreen)
    assert "+ link   lib-skill" in app.screen.query_one(TextArea).text
    await pilot.press("n")
    assert not linked(home, "lib-skill") and "Cancelled" in status_text(app)
    await apply(app, pilot)
    assert linked(home, "lib-skill")
    assert "Applied: 1 step " in status_text(app) and plan_text(app) == "Everything is applied"


def test_space_edits_the_profile_and_a_applies_after_a_confirm(world, fake_home, fake_repo):
    toggle_then_apply(fake_home, fake_repo)


@tui()
async def toggle_twice(app, pilot, repo):
    await goto(app, pilot, "lib-skill")
    await pilot.press("space", "space")
    assert default(repo).read_text() == "kit-canary\n" and plan_text(app) == "Everything is applied"


def test_space_again_reverts(world, fake_repo):
    toggle_twice(fake_repo)


@tui()
async def from_group(app, pilot, repo):
    await goto(app, pilot, "kit-grouped")
    assert cell(app, "kit-grouped", "on") == "on"
    await pilot.press("space")
    assert "in_group" in status_text(app) and default(repo).read_text() == "kit-cat/\n"


def test_a_skill_from_a_group_line_is_not_dropped(world, fake_repo):
    add_skill(world, "core/kit-cat/kit-grouped")
    default(fake_repo).write_text("kit-cat/\n")
    from_group(fake_repo)


@tui()
async def broken(app, pilot, home):
    assert "Can't apply" in plan_text(app) and "missing" in plan_text(app)
    await pilot.press("a")
    assert isinstance(app.screen, TextScreen) and "missing" in app.screen.query_one(TextArea).text


def test_a_broken_profile_cannot_be_applied(world, fake_home):
    default(world).write_text("missing\n")
    broken(fake_home)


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
    await pilot.press("slash", "l", "i", "b")
    t = table(app, "skills-table")
    assert [r.value for r in t.rows] == ["lib-skill"]
    await pilot.press("escape")                                   # leaves the search box
    assert app.focused is t


def test_search_filters_and_escape_leaves_it(world):
    search()


# ---------------------------------------------------------------- refresh and conflicts

@tui(poll=0.05)
async def refresh(app, pilot):
    ops.set_in_profile("lib-skill", True)                         # another terminal changes things
    await pilot.pause(0.5)
    assert cell(app, "lib-skill", "on") == "on" and "+ link   lib-skill" in plan_text(app)


def test_refreshes_when_something_changes_outside(world):
    refresh()


@tui()
async def stale(app, pilot, home):
    await goto(app, pilot, "lib-skill")
    await pilot.press("space", "a")
    ops.set_in_profile("kit-canary", False)                       # changed while the plan is on screen
    await pilot.press("y")
    await pilot.pause()
    assert "stale_plan" in status_text(app) and not linked(home, "lib-skill")
    assert "- link   kit-canary" in plan_text(app)
    await apply(app, pilot)
    assert linked(home, "lib-skill") and not linked(home, "kit-canary")


def test_apply_after_an_outside_change_refuses_then_works(world, fake_home):
    stale(fake_home)


# ---------------------------------------------------------------- profiles, history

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
    await apply(app, pilot)
    assert linked(home, "lib-skill") and not linked(home, "kit-canary")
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
    await goto(app, pilot, "lib-skill")
    await pilot.press("space")
    await apply(app, pilot)
    t = table(app, "history-table")
    assert t.row_count == 2 and str(t.get_row_at(0)[4]) == "undo next"
    assert "lib-skill" in str(t.get_row_at(0)[2])
    app.query_one("TabbedContent").active = "history"
    t.focus()
    await pilot.press("u")
    assert not linked(home, "lib-skill") and "Undid" in status_text(app)
    assert str(t.get_row_at(0)[1]) == "undone"
    await pilot.press("u", "u")
    assert "nothing_to_undo" in status_text(app)


def test_history_tab_and_undo(world, fake_home):
    history(fake_home)


# ---------------------------------------------------------------- launch

@pytest.fixture
def fake_claude(tmp_path, monkeypatch):
    """A claude program on PATH that records its arguments and exits 5."""
    bindir = tmp_path / "fakebin"
    bindir.mkdir()
    record = tmp_path / "launched.json"
    script = bindir / "fake_agent.py"
    script.write_text("import json, os, sys\n"
                      "with open(os.environ['NAK_FAKE_RECORD'], 'a') as f:\n"
                      "    f.write(json.dumps(sys.argv[1:]) + '\\n')\n"
                      "sys.exit(5)\n")
    if sys.platform == "win32":
        (bindir / "claude.cmd").write_text(f'@"{sys.executable}" "{script}" %*\r\n')
    else:
        f = bindir / "claude"
        f.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
        f.chmod(0o755)
    monkeypatch.setenv("PATH", str(bindir) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("NAK_FAKE_RECORD", str(record))
    return record


def launch_info(app):
    return str(app.query_one("#launch-info", Static).render())


async def choose(app, pilot, profile):
    app.query_one("TabbedContent").active = "launch"
    app.query_one("#launch-profile", Select).value = profile
    await pilot.pause()


def set_state(monkeypatch, installed, signed_in):
    monkeypatch.setattr(status, "all_status", lambda agents: {
        a: status.AgentStatus(a, ag.name, ag.cli, installed, signed_in, "fake") for a, ag in agents.items()})


async def settle(app, pilot):
    await app.workers.wait_for_complete()
    await pilot.pause()


@tui()
async def launch_choices(app, pilot, home):
    await settle(app, pilot)
    assert not app.query("#launch-agent")                         # one agent: nothing asks which
    start = app.query_one("#launch-start")
    for profile, skills in (("other", "lib-skill"), ("default", "kit-canary"), ("limited", "lib-skill")):
        await choose(app, pilot, profile)
        assert not start.disabled and str(start.label) == "Start"
        assert launch_info(app) == f"Skills from {profile}: {skills}"
    assert ops.load().profile == "default" and not linked(home, "lib-skill")   # nothing switched or applied


def test_any_profile_can_start_without_applying_it(world, fake_home):
    (world / "profiles" / "limited.toml").write_text('skills = ["lib-skill"]\ntools = ["read"]\n')
    launch_choices(fake_home)


@tui()
async def not_installed(app, pilot, record, monkeypatch):
    await settle(app, pilot)
    start = app.query_one("#launch-start")
    assert start.disabled and contents_shown(app) == ""
    assert launch_info(app).startswith("Can't start: Claude Code isn't installed, or `claude` isn't on PATH.")
    await app.run_action("launch")
    assert not record.exists()
    set_state(monkeypatch, True, True)                            # installed meanwhile
    await pilot.press("r")
    await settle(app, pilot)
    assert not start.disabled and launch_info(app) == "Skills from default: kit-canary"


def test_launch_says_claude_code_is_not_installed(world, fake_claude, monkeypatch):
    set_state(monkeypatch, False, None)
    not_installed(fake_claude, monkeypatch)


@tui()
async def signed_out(app, pilot):
    await settle(app, pilot)
    assert "Claude Code is signed out; it asks you to sign in when it starts." in launch_info(app)
    assert not app.query_one("#launch-start").disabled


def test_launch_says_claude_code_is_signed_out(world, monkeypatch):
    set_state(monkeypatch, True, False)
    signed_out()


@tui()
async def launch_defaults(app, pilot, profile):
    assert app.query_one("#launch-profile", Select).value == profile


def test_launch_starts_from_the_last_session(world, fake_claude):
    launch_defaults("default")
    ops.run("claude", "other")
    launch_defaults("other")


@tui()
async def launch_run(app, pilot, record, home):
    handed = []

    @contextlib.contextmanager
    def hand_over():
        handed.append("in")
        yield
        handed.append("out")
    app.hand_over = hand_over
    await choose(app, pilot, "other")
    expected = app.check_launch()
    await pilot.click("#launch-start")
    await pilot.pause()
    assert handed == ["in", "out"]
    argv = json.loads(record.read_text().splitlines()[0])
    assert argv == expected["flags"]
    folder = Path(expected["session_dir"])
    assert (folder / ".claude" / "skills" / "lib-skill").exists()
    assert json.loads((folder / "settings.json").read_text()) == {"skillOverrides": {"kit-canary": "off"}}
    assert "Claude Code exited with code 5" in status_text(app)
    assert ops.last_launch() == {"agent": "claude", "profile": "other"}
    assert linked(home, "kit-canary") and not linked(home, "lib-skill")   # global set untouched


def test_launch_starts_the_agent_with_the_session_flags(world, fake_claude, fake_home):
    launch_run(fake_claude, fake_home)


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
async def focus_and_mode(app, pilot, home):
    app.mode = "copy"
    await goto(app, pilot, "lib-skill")
    assert app.focused is table(app, "skills-table")             # space works as soon as the tab opens
    await pilot.press("space")
    await apply(app, pilot)
    assert (home / ".claude" / "skills" / "lib-skill" / ".nak-copy").is_file()


def test_applies_in_its_link_mode(world, fake_home):
    focus_and_mode(fake_home)


# ---------------------------------------------------------------- context

@tui()
async def context(app, pilot):
    app.query_one("TabbedContent").active = "context"
    await pilot.pause()
    t = table(app, "context-table")
    rows = [tuple(str(c) for c in t.get_row_at(i)) for i in range(t.row_count)]
    assert ("skill", "kit-canary", "kit") in rows
    assert ("mcp", "gh", "kit") in rows
    assert ("role", "kit-reader", "kit") in rows
    assert app.focused is t                                   # its keys work as soon as it opens


def test_context_tab(world, fake_repo):
    (fake_repo / "mcp.yaml").write_text("gh:\n  url: https://example.com/mcp\n")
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


# ---------------------------------------------------------------- what the session would have

def contents_shown(app) -> str:
    return app.query_one("#launch-contents", TextArea).text


@tui()
async def launch_contents(app, pilot, asked):
    await app.workers.wait_for_complete()
    await pilot.pause()
    assert contents_shown(app).startswith("Tools of claude with default (1)\n  Read")
    await choose(app, pilot, "other")
    await app.workers.wait_for_complete()
    await pilot.pause()
    assert "Tools of claude with other" in contents_shown(app)
    n = len(asked)
    app.check_launch()
    assert len(asked) == n                                        # the same choice isn't asked again
    app._show_contents(("default", app.fp), "late answer")
    assert "late answer" not in contents_shown(app)               # an answer for an earlier choice is dropped


def test_launch_lists_what_the_session_would_have(world, no_real_contents):
    launch_contents(no_real_contents)


@tui()
async def always_visible(app, pilot):
    app.query_one("#launch-contents", TextArea).text = "line\n" * 200
    for tab in ("launch", "skills", "context"):
        app.query_one("TabbedContent").active = tab
        await pilot.pause()
        for w in ("#plan", "#status"):
            assert app.screen.region.contains_region(app.query_one(w).region), (tab, w)


def test_the_plan_line_stays_on_screen(world):
    always_visible()

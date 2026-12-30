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


def linked(home, agent, name):
    folder = {"claude": ".claude/skills", "codex": ".agents/skills", "antigravity": ".gemini/config/skills"}[agent]
    return os.path.lexists(home / folder / name)


# ---------------------------------------------------------------- skills tab

@tui()
async def check_start(app, pilot):
    assert app.query_one("TabbedContent").active == "launch" and app.focused.id == "launch-start"
    assert cell(app, "kit-canary", "on") == "on" and cell(app, "lib-skill", "on") == "off"
    assert cell(app, "cc-only", "agents") == "claude" and cell(app, "lib-skill", "agents") == "all"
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
    assert plan_text(app).startswith("3 changes not applied") and "+ link   lib-skill → " in plan_text(app)
    assert not linked(home, "claude", "lib-skill")                # the profile changed, the agents didn't
    await pilot.press("a")
    assert isinstance(app.screen, ConfirmScreen)
    assert "+ link   lib-skill → " in app.screen.query_one(TextArea).text
    await pilot.press("n")
    assert not linked(home, "claude", "lib-skill") and "Cancelled" in status_text(app)
    await apply(app, pilot)
    assert all(linked(home, a, "lib-skill") for a in AGENTS)
    assert "Applied: 3 steps" in status_text(app) and plan_text(app) == "Everything is applied"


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
    assert "stale_plan" in status_text(app) and not linked(home, "claude", "lib-skill")
    assert "- link   kit-canary" in plan_text(app)
    await apply(app, pilot)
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
    await apply(app, pilot)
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
    await goto(app, pilot, "lib-skill")
    await pilot.press("space")
    await apply(app, pilot)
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
    assert launch_info(app) == "Skills from other: lib-skill"
    assert not app.query_one("#launch-start").disabled
    await choose(app, pilot, "codex", "default")
    assert not app.query_one("#launch-start").disabled and launch_info(app) == "Skills from default: kit-canary"
    await choose(app, pilot, "codex", "limited")                  # nothing nak applies would fix this
    assert app.query_one("#launch-start").disabled
    assert "Can't start: Codex can't limit a session's tools" in launch_info(app)


def test_launch_tab_greys_out_what_an_agent_cant_do(world):
    (world / "profiles" / "limited.toml").write_text('skills = ["lib-skill"]\ntools = ["read"]\n')
    launch_choices()


@tui()
async def set_up_codex(app, pilot, home):
    await app.workers.wait_for_complete()
    await choose(app, pilot, "codex", "other")
    start = app.query_one("#launch-start")
    shown = lambda: app.query_one("#launch-contents", TextArea).text
    assert str(start.label) == "Set up" and not start.disabled
    assert "[ ] 1. codex is installed and signed in (now: unknown)" in shown()
    assert "[ ] 2. Make other this machine's profile (now default)" in shown() and "[ ] 3. Apply it" in shown()
    start.focus()
    await pilot.press("enter")
    assert isinstance(app.screen, ConfirmScreen) and "every agent" in app.screen.query_one(TextArea).text
    await pilot.press("n")                                        # says no: nothing happens
    assert ops.load().profile == "default" and "Cancelled" in status_text(app)
    await pilot.press("enter", "y")
    await pilot.pause()
    assert ops.load().profile == "other"
    assert isinstance(app.screen, ConfirmScreen) and "+ link   lib-skill" in app.screen.query_one(TextArea).text
    await pilot.press("n")                                        # stops half way: step 2 stays done
    assert not linked(home, "codex", "lib-skill") and "[x] 2. Make other this machine's profile" in shown()
    await pilot.press("enter", "y")                               # goes on from the plan
    await pilot.pause()
    assert linked(home, "codex", "lib-skill") and not linked(home, "codex", "kit-canary")
    assert str(start.label) == "Start" and "codex is ready: Start." in status_text(app)
    await app.workers.wait_for_complete()
    await pilot.pause()
    assert "Tools of codex with other" in shown()


def test_launch_walks_through_what_codex_needs(world, fake_home):
    set_up_codex(fake_home)


@tui()
async def launch_defaults(app, pilot, agent, profile):
    assert (app.query_one("#launch-agent", Select).value, app.query_one("#launch-profile", Select).value) == (agent, profile)


def test_launch_starts_from_the_last_session(world, fake_agents):
    launch_defaults("claude", "default")
    ops.run("claude", "other")
    launch_defaults("claude", "other")
    ops.run("codex", "default")
    launch_defaults("codex", "default")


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
    assert ops.last_launch() == {"agent": "claude", "profile": "other"}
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


# ---------------------------------------------------------------- what the session would have

def contents_shown(app) -> str:
    return app.query_one("#launch-contents", TextArea).text


@tui()
async def launch_contents(app, pilot, asked):
    await app.workers.wait_for_complete()
    await pilot.pause()
    assert contents_shown(app).startswith("Tools of claude with default (1)\n  Read")
    await choose(app, pilot, "claude", "other")
    await app.workers.wait_for_complete()
    await pilot.pause()
    assert "Tools of claude with other" in contents_shown(app)
    n = len(asked)
    app.check_launch()
    assert len(asked) == n                                        # the same choice isn't asked again
    app._show_contents(("claude", "default", app.fp), "late answer")
    assert "late answer" not in contents_shown(app)               # an answer for an earlier choice is dropped
    await choose(app, pilot, "codex", "other")                    # not ready: a checklist, codex isn't asked
    assert "What codex needs" in contents_shown(app) and ("codex", "other") not in asked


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

"""The TUI's authoring parts: Hooks and MCP tabs, the n form, and p / P / f on a
downloaded skill. Same harness as test_tui.py (Pilot in a fake home, no real agent)."""
import contextlib
import json

import pytest

pytest.importorskip("textual")

from textual.widgets import Input, Select                                           # noqa: E402

from nak.core import lock, ops                                                      # noqa: E402
from nak.core.test_vendor import add, git_identity, repo, up                        # noqa: E402,F401 (fixtures)
from nak.tui.app import ChoiceScreen, ConfirmScreen, NewScreen, TextScreen           # noqa: E402
from nak.tui.test_tui import goto, plan_text, status_text, table, tui, world          # noqa: E402,F401


# ---------------------------------------------------------------- hooks and MCP tabs

@tui()
async def hooks_tab(app, pilot, repo):
    app.query_one("TabbedContent").active = "hooks"
    await pilot.pause()
    t = table(app, "hooks-table")
    assert t.row_count == 1 and [str(c) for c in t.get_row("guard")[:4]] == ["guard", "off", "off", "off"]
    assert "guard" not in plan_text(app)
    await pilot.press("space")
    await pilot.pause()
    assert [str(c) for c in t.get_row("guard")[1:4]] == ["on", "on", "on"]
    assert "enabled: false" not in (repo / "hooks" / "hooks.yaml").read_text()
    assert "hook guard is now on" in status_text(app)
    assert "hooks.json" in plan_text(app) or "settings.json" in plan_text(app)
    await pilot.press("enter")
    await pilot.pause()
    assert isinstance(app.screen, TextScreen)
    await pilot.press("escape")
    await pilot.press("space")
    await pilot.pause()
    assert "enabled: false" in (repo / "hooks" / "hooks.yaml").read_text()


def test_hooks_tab_toggles_and_shows(world):
    ops.new_hook("guard", "before-shell")
    hooks_tab(world)


@tui()
async def mcp_tab(app, pilot):
    app.query_one("TabbedContent").active = "mcp"
    await pilot.pause()
    t = table(app, "mcp-table")
    row = [str(c) for c in t.get_row("ctx")]
    assert row[:4] == ["ctx", "on", "on", "-"]                        # Antigravity can't take env var names
    assert row[4].startswith("npx -y")
    await pilot.press("space")
    await pilot.pause()
    assert [str(c) for c in t.get_row("ctx")[1:4]] == ["off", "off", "-"]


def test_mcp_tab(world):
    ops.new_mcp("ctx", command="npx", args=["-y", "ctx-mcp"], env_vars=["CTX_KEY"])
    mcp_tab()


# ---------------------------------------------------------------- n: new

async def fill_new(app, pilot, kind, name, about="", server="", event=None):
    await pilot.press("n")
    await pilot.pause()
    assert isinstance(app.screen, NewScreen)
    s = app.screen
    s.query_one("#new-kind", Select).value = kind
    s.query_one("#new-name", Input).value = name
    s.query_one("#new-about", Input).value = about
    s.query_one("#new-server", Input).value = server
    if event:
        s.query_one("#new-event", Select).value = event
    await pilot.pause()


@tui()
async def new_scaffolds(app, pilot, repo):
    await fill_new(app, pilot, "skill", "deploy-check", "Checks a deploy.")
    await pilot.click("#new-scaffold")
    await pilot.pause()
    assert (repo / "core" / "deploy-check" / "tests.yaml").is_file()
    assert "Created core/deploy-check/" in status_text(app)
    assert str(table(app, "skills-table").get_row("deploy-check")[0]) == "deploy-check"
    await fill_new(app, pilot, "hook", "guard", "Blocks things", event="stop")
    await pilot.click("#new-scaffold")
    await pilot.pause()
    assert (repo / "hooks" / "guard.py").is_file() and table(app, "hooks-table").row_count == 1
    await fill_new(app, pilot, "mcp", "remote", server="https://example.com/mcp")
    await pilot.click("#new-scaffold")
    await pilot.pause()
    assert "remote" in (repo / "mcp.yaml").read_text() and "Added remote" in status_text(app)
    await fill_new(app, pilot, "skill", "kit-canary")
    await pilot.click("#new-scaffold")
    await pilot.pause()
    assert "[name_taken]" in status_text(app)


def test_new_form_scaffolds(world):
    new_scaffolds(world)


@tui()
async def new_drafts(app, pilot, launched):
    handed = []

    @contextlib.contextmanager
    def hand_over():
        handed.append(1)
        yield
    app.hand_over = hand_over
    await fill_new(app, pilot, "hook", "guard", "block force pushes")
    await pilot.click("#new-draft")
    await pilot.pause()
    assert handed == [1]
    (cmd, cwd), = launched
    assert cmd[-1].startswith("Use the nak-author skill to add a new hook to the kit, named guard.")
    assert "block force pushes" in cmd[-1]


def test_new_form_drafts_with_an_agent(world, monkeypatch):
    import subprocess
    from nak.core import session
    launched = []
    monkeypatch.setattr(ops.subprocess, "run",
                        lambda cmd, *a, **k: launched.append((cmd, k.get("cwd"))) or subprocess.CompletedProcess(cmd, 0))
    monkeypatch.setattr(session.shutil, "which", lambda name: f"/bin/{name}")
    new_drafts(launched)


# ---------------------------------------------------------------- p / P / f on a vendor skill

@pytest.fixture
def vendored(repo, up, nak, fake_home):
    assert add(nak, up)[0] == 0
    return repo


@tui()
async def patch_and_fork(app, pilot, repo):
    await goto(app, pilot, "kit-canary", "skill")
    await pilot.press("p")
    assert "your own skill" in status_text(app)
    await goto(app, pilot, "fx", "skill")
    await pilot.press("p")
    await pilot.pause()
    assert isinstance(app.screen, ChoiceScreen)
    await pilot.click("#choice-self")
    await pilot.pause()
    assert "Edit fx in" in status_text(app)
    from nak.core import vendor
    md = next(vendor.patch_dir().rglob("SKILL.md"))
    md.write_text(md.read_text(encoding="utf-8").replace("Say FX-OK.", "Say FX-OK, my way."), encoding="utf-8")
    await pilot.press("P")
    await pilot.pause()
    assert isinstance(app.screen, ConfirmScreen)
    await pilot.press("y")
    await pilot.pause()
    assert lock.read(repo)["fx"].patch == "patches/fx.patch"
    assert "my way" in (repo / "vendor" / "acme-skills" / "fx" / "SKILL.md").read_text()
    await goto(app, pilot, "fx", "skill")
    await pilot.press("f")
    await pilot.pause()
    assert isinstance(app.screen, ConfirmScreen)
    await pilot.press("n")
    await pilot.pause()
    assert "Cancelled" in status_text(app) and "fx" in lock.read(repo)
    await pilot.press("f")
    await pilot.pause()
    await pilot.press("y")
    await pilot.pause()
    assert "fx" not in lock.read(repo) and (repo / "core" / "fx" / "SKILL.md").is_file()
    assert "is yours now" in status_text(app)


def test_patch_save_and_fork_keys(vendored):
    patch_and_fork(vendored)

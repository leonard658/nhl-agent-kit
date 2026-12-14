"""Pending on/off changes (ops.preview / ops.apply_changes), used by the TUI: the plan is
shown before anything is written, and the plan applied is the plan shown."""
import pytest

from nak.core import ops
from nak.core import plan as planmod
from nak.core import state as statemod
from nak.core.errors import CoreError
from nak.core.ops import Change


def add_skill(repo, rel):
    d = repo / rel
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(f"---\nname: {d.name}\ndescription: {d.name} fixture.\n---\nBody.\n")
    return d


@pytest.fixture
def world(fake_repo, fake_home):
    """kit-canary linked everywhere (default profile); lib-skill in the library; cc-only for Claude."""
    add_skill(fake_repo, "core/lib-skill")
    add_skill(fake_repo, "agents/claude/cc-only")
    ops.apply(ops.make_plan()[1])
    return fake_repo


def enabled(home):
    return home / ".config" / "nak" / "enabled"


def snapshot(home):
    """Every path under the fake home, with link targets: what preview must not change."""
    out = {}
    for p in sorted(home.rglob("*")):
        out[str(p)] = str(planmod._readlink(p)) if p.is_symlink() or planmod.os.path.isjunction(p) else p.is_dir()
    return out


def changes(pv):
    return sorted((s.action, s.name, s.agents) for s in pv["plan"].changes)


AGENTS = ("claude", "codex", "antigravity")


# ---------------------------------------------------------------- preview

def test_preview_writes_nothing(world, fake_home):
    before = snapshot(fake_home)
    pv = ops.preview([Change("lib-skill", True), Change("kit-canary", False, "codex")])
    assert pv["plan"].changes
    assert snapshot(fake_home) == before
    assert not enabled(fake_home).exists()


def test_preview_turning_a_skill_on(world):
    pv = ops.preview([Change("lib-skill", True)])
    assert pv["base"] == "" and pv["enabled"] == "lib-skill\n"
    assert changes(pv) == [("create", "lib-skill", (a,)) for a in sorted(AGENTS)]
    assert pv["changes"][0]["changed"] is True
    assert pv["changes"][0]["active"] == {a: True for a in AGENTS}


def test_preview_off_for_one_agent(world):
    pv = ops.preview([Change("kit-canary", False, "codex")])
    assert pv["enabled"] == "-kit-canary codex\n"
    assert changes(pv) == [("remove", "kit-canary", ("codex",))]


def test_preview_agent_only_skill(world):
    pv = ops.preview([Change("cc-only", True)])
    assert changes(pv) == [("create", "cc-only", ("claude",))]


def test_later_change_wins_and_cancels(world):
    pv = ops.preview([Change("lib-skill", True), Change("lib-skill", False)])
    assert pv["enabled"] == "" and pv["plan"].changes == []
    assert [c["changed"] for c in pv["changes"]] == [True, True]    # each against the one before


def test_preview_builds_on_the_enabled_file(world, fake_home):
    ops.set_enabled("lib-skill", True)
    pv = ops.preview([Change("kit-canary", False)])
    assert pv["base"] == "lib-skill\n" and pv["enabled"] == "lib-skill\n-kit-canary\n"


def test_preview_matches_set_enabled(world, fake_home):
    seq = [("lib-skill", True, None), ("kit-canary", False, "codex"), ("kit-canary", True, None)]
    pv = ops.preview([Change(*c) for c in seq])
    for c in seq:
        ops.set_enabled(*c)
    assert enabled(fake_home).read_text(encoding="utf-8") == pv["enabled"]


def test_no_changes_is_the_current_plan(world):
    pv = ops.preview([])
    assert pv["enabled"] == pv["base"] == "" and pv["plan"].changes == []


@pytest.mark.parametrize("change,code", [
    (Change("nope", True), "unknown_skill"),
    (Change("lib-skill", True, "nobody"), "unknown_agent"),
    (Change("cc-only", True, "codex"), "wrong_agent"),
])
def test_preview_refuses_bad_changes(world, fake_home, change, code):
    with pytest.raises(CoreError) as e:
        ops.preview([Change("lib-skill", True), change])
    assert e.value.code == code
    assert not enabled(fake_home).exists()


def test_state_load_uses_given_enabled_text(world, fake_home):
    ops.set_enabled("lib-skill", True)
    st = statemod.load(enabled="")
    assert [s.name for s in st.active["claude"]] == ["kit-canary"]
    st = statemod.load(enabled="-kit-canary claude\n")
    assert st.active["claude"] == [] and [s.name for s in st.active["codex"]] == ["kit-canary"]


# ---------------------------------------------------------------- apply_changes

def test_apply_changes_writes_and_links(world, fake_home):
    pv = ops.preview([Change("lib-skill", True), Change("kit-canary", False, "codex")])
    out = ops.apply_changes(pv)
    assert out["enabled_written"] and out["record"]["status"] == "applied"
    assert enabled(fake_home).read_text(encoding="utf-8") == "lib-skill\n-kit-canary codex\n"
    assert (fake_home / ".claude" / "skills" / "lib-skill").exists()
    assert not (fake_home / ".agents" / "skills" / "kit-canary").exists()
    assert ops.make_plan()[1].changes == []                       # the machine is where the plan said
    assert planmod.history()[0]["id"] == out["record"]["id"]


def test_apply_no_changes_writes_nothing(world, fake_home):
    out = ops.apply_changes(ops.preview([]))
    assert out["record"]["status"] == "nothing" and not out["enabled_written"]
    assert not enabled(fake_home).exists()


def test_apply_refuses_if_enabled_file_changed(world, fake_home):
    pv = ops.preview([Change("lib-skill", True)])
    ops.set_enabled("kit-canary", False, "claude")              # someone else changed it
    before = snapshot(fake_home)
    with pytest.raises(CoreError) as e:
        ops.apply_changes(pv)
    assert e.value.code == "stale_changes"
    assert snapshot(fake_home) == before
    assert enabled(fake_home).read_text(encoding="utf-8") == "-kit-canary claude\n"


def test_apply_refuses_if_folders_changed(world, fake_home):
    pv = ops.preview([Change("lib-skill", True)])
    planmod._remove_link(fake_home / ".claude" / "skills" / "kit-canary")   # the plan shown is now wrong
    with pytest.raises(CoreError) as e:
        ops.apply_changes(pv)
    assert e.value.code == "stale_plan"
    assert not enabled(fake_home).exists()
    assert not (fake_home / ".claude" / "skills" / "lib-skill").exists()


def test_apply_refuses_state_errors_without_touching_the_file(world, fake_home, fake_repo):
    ops.set_enabled("kit-canary", False, "antigravity")
    stamp = enabled(fake_home).stat().st_mtime_ns
    pv = ops.preview([Change("lib-skill", True)])
    (fake_repo / "profiles" / "default.txt").write_text("kit-canary\nmissing\n")
    with pytest.raises(CoreError) as e:
        ops.apply_changes(pv)
    assert e.value.code == "state_errors"
    assert enabled(fake_home).stat().st_mtime_ns == stamp          # never written, not written back


def test_set_enabled_writes_nothing_when_nothing_changes(world, fake_home):
    ops.set_enabled("lib-skill", False)                             # already off
    assert not enabled(fake_home).exists()
    ops.set_enabled("lib-skill", True)
    stamp = enabled(fake_home).stat().st_mtime_ns
    ops.set_enabled("lib-skill", True)
    assert enabled(fake_home).stat().st_mtime_ns == stamp


def test_change_that_cannot_take_effect_is_refused(world, fake_home, monkeypatch):
    # unreachable with valid input today; the guard keeps a wrong line from being written
    monkeypatch.setattr(ops, "_active", lambda st, name, agents: {a: False for a in agents})
    with pytest.raises(CoreError) as e:
        ops.preview([Change("lib-skill", True)])
    assert e.value.code == "not_applied"
    with pytest.raises(CoreError):
        ops.set_enabled("lib-skill", True)
    assert not enabled(fake_home).exists()


def test_apply_refuses_while_locked(world, fake_home):
    pv = ops.preview([Change("lib-skill", True)])
    with planmod.lock():
        with pytest.raises(CoreError) as e:
            ops.apply_changes(pv)
    assert e.value.code == "locked"
    assert not enabled(fake_home).exists()


@pytest.mark.parametrize("had_file", [False, True])
def test_failed_apply_puts_enabled_file_back(world, fake_home, monkeypatch, had_file):
    if had_file:
        ops.set_enabled("kit-canary", False, "antigravity")
        ops.apply(ops.make_plan()[1])
    base = enabled(fake_home).read_text(encoding="utf-8") if had_file else None
    pv = ops.preview([Change("lib-skill", True)])
    calls = []

    def boom(s, p, rec):
        calls.append(s.name)
        if len(calls) == 2:
            raise OSError("disk full")
        real(s, p, rec)
    real = planmod._apply_step
    monkeypatch.setattr(planmod, "_apply_step", boom)
    with pytest.raises(CoreError) as e:
        ops.apply_changes(pv)
    assert e.value.code == "apply_failed"
    if had_file:
        assert enabled(fake_home).read_text(encoding="utf-8") == base
    else:
        assert not enabled(fake_home).exists()
    monkeypatch.setattr(planmod, "_apply_step", real)
    ops.undo()                                                   # the step that ran is in the journal
    assert ops.make_plan()[1].changes == []


def test_apply_then_undo_reverts_links(world, fake_home):
    ops.apply_changes(ops.preview([Change("lib-skill", True)]))
    ops.undo()
    assert not (fake_home / ".claude" / "skills" / "lib-skill").exists()

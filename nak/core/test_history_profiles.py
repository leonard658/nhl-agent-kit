"""ops.history, ops.save_profile and ops.fingerprint (used by the TUI)."""
import os
import time

import pytest

from nak.core import ops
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
    add_skill(fake_repo, "core/lib-skill")
    add_skill(fake_repo, "agents/claude/cc-only")
    return fake_repo


# ---------------------------------------------------------------- history

def test_history_empty(world):
    assert ops.history() == {"entries": []}


def test_history_lists_applies_newest_first(world, fake_home):
    first = ops.apply(ops.make_plan()[1])
    second = ops.apply_changes(ops.preview([Change("lib-skill", True, "claude")]))["record"]
    rows = ops.history()["entries"]
    assert [r["id"] for r in rows] == [second["id"], first["id"]]
    assert rows[0]["linked"] == [f"lib-skill → {(fake_home / '.claude' / 'skills').as_posix()}"]
    assert rows[0]["removed"] == [] and rows[0]["status"] == "applied"
    assert len(rows[1]["linked"]) == 3                            # kit-canary into each agent
    assert [r["undo_next"] for r in rows] == [True, False]
    assert rows[0]["when"][:4].isdigit() and "T" not in rows[0]["when"]


def test_history_shows_removals_and_undo(world, fake_home):
    ops.apply(ops.make_plan()[1])
    ops.apply_changes(ops.preview([Change("kit-canary", False, "codex")]))
    rows = ops.history()["entries"]
    assert rows[0]["removed"] == [f"kit-canary → {(fake_home / '.agents' / 'skills').as_posix()}"]
    ops.undo()
    rows = ops.history()["entries"]
    assert rows[0]["status"] == "undone" and not rows[0]["undo_next"] and rows[1]["undo_next"]


def test_history_nothing_applies_are_not_journaled(world):
    ops.apply(ops.make_plan()[1])
    ops.apply(ops.make_plan()[1])                                  # nothing to do
    assert len(ops.history()["entries"]) == 1


# ---------------------------------------------------------------- save_profile

def test_save_profile_writes_the_active_set(world, fake_home):
    ops.set_enabled("lib-skill", True)
    ops.set_enabled("cc-only", True)
    d = ops.save_profile("mine")
    f = world / "profiles" / "mine.txt"
    assert d["file"] == str(f) and d["skills"] == ["cc-only", "kit-canary", "lib-skill"]
    assert d["differs"] == [] and d["from"] == "default"
    assert [l for _, l in statemod._read_list(f)] == ["cc-only", "kit-canary", "lib-skill"]
    st = statemod.load(profile="mine", enabled="")
    assert {a: [s.name for s in v] for a, v in st.active.items()} == \
        {a: [s.name for s in v] for a, v in statemod.load().active.items()}


def test_save_profile_reports_per_agent_differences(world):
    ops.set_enabled("lib-skill", True, "claude")
    d = ops.save_profile("mine")
    assert d["skills"] == ["kit-canary", "lib-skill"] and d["differs"] == ["lib-skill"]


def test_skill_on_for_one_later_agent_is_saved(world):
    ops.set_enabled("lib-skill", True, "antigravity")
    assert ops.save_profile("mine")["skills"] == ["kit-canary", "lib-skill"]


def test_agent_only_skill_does_not_count_as_a_difference(world):
    ops.set_enabled("cc-only", True, "claude")
    assert ops.save_profile("mine")["differs"] == []


def test_save_profile_never_overwrites(world):
    before = (world / "profiles" / "default.txt").read_text()
    with pytest.raises(CoreError) as e:
        ops.save_profile("default")
    assert e.value.code == "profile_exists"
    assert (world / "profiles" / "default.txt").read_text() == before


@pytest.mark.parametrize("name", ["", "-x", "a b", "x.txt", "../up", "a/b"])
def test_save_profile_bad_names(world, name):
    with pytest.raises(CoreError) as e:
        ops.save_profile(name)
    assert e.value.code == "bad_profile_name"
    assert sorted(p.name for p in (world / "profiles").iterdir()) == ["default.txt"]


def test_save_profile_refuses_state_errors(world):
    (world / "profiles" / "default.txt").write_text("kit-canary\nmissing\n")
    with pytest.raises(CoreError) as e:
        ops.save_profile("mine")
    assert e.value.code == "state_errors" and not (world / "profiles" / "mine.txt").exists()


def test_saved_profile_is_listed_and_selectable(world):
    ops.save_profile("mine")
    assert "mine" in [p["name"] for p in ops.profiles()["profiles"]]
    assert ops.set_profile("mine")["changed"]


# ---------------------------------------------------------------- fingerprint

def bump(p):
    """Move a file's time forward so the change shows even on coarse clocks."""
    t = time.time() + 5
    os.utime(p, (t, t))


def test_fingerprint_is_stable(world):
    assert ops.fingerprint() == ops.fingerprint()


@pytest.mark.parametrize("what", ["skill_md", "new_skill", "profile", "new_profile", "targets",
                                  "enabled", "machine_profile", "agent_folder", "journal", "deprecated",
                                  "vendor_skill_md"])
def test_fingerprint_changes(world, fake_home, what):
    vendored = add_skill(world, "vendor/someone/deep")
    ops.apply(ops.make_plan()[1])
    before = ops.fingerprint()
    if what == "skill_md":
        f = world / "core" / "lib-skill" / "SKILL.md"
        f.write_text(f.read_text() + "more\n")
        bump(f)
    elif what == "new_skill":
        add_skill(world, "vendor/someone/new-one")
    elif what == "profile":
        f = world / "profiles" / "default.txt"
        f.write_text("kit-canary\nlib-skill\n")
        bump(f)
    elif what == "new_profile":
        (world / "profiles" / "other.txt").write_text("kit-canary\n")
    elif what == "targets":
        bump(world / "targets.toml")
    elif what == "enabled":
        ops.set_enabled("lib-skill", True)
    elif what == "machine_profile":
        (world / "profiles" / "other.txt").write_text("kit-canary\n")
        before = ops.fingerprint()
        ops.set_profile("other")
    elif what == "agent_folder":
        (fake_home / ".claude" / "skills" / "by-hand").mkdir()
    elif what == "journal":
        from nak.core import plan as planmod
        (planmod.journal_dir() / "20991231T000000000000Z.json").write_text("{}")   # journal only
    elif what == "vendor_skill_md":
        f = vendored / "SKILL.md"
        f.write_text(f.read_text() + "more\n")
        bump(f)
    elif what == "deprecated":
        add_skill(world, "deprecated/agents/claude/old")
    assert ops.fingerprint() != before


def test_fingerprint_survives_broken_targets(world):
    (world / "targets.toml").write_text("not [valid")
    a = ops.fingerprint()
    assert isinstance(a, str) and a == ops.fingerprint()

"""Skills in category folders (core/<group>/.../<skill>/) and group references (`group/`)."""
import json
import os
import time

import pytest

from nak.core import ops, retire
from nak.core import state as statemod
from nak.core.errors import CoreError
from nak.core.test_state import add_skill, codes, names, write_enabled, write_profile


@pytest.fixture
def cats(fake_repo):
    """kit-x in kit-cat/, kit-y in kit-cat/kit-sub/, cc-kit-z in agents/claude/kit-cat/."""
    add_skill(fake_repo, "core/kit-cat/kit-x")
    add_skill(fake_repo, "core/kit-cat/kit-sub/kit-y")
    add_skill(fake_repo, "agents/claude/kit-cat/cc-kit-z")
    return fake_repo


def linked(home, agent, name):
    folder = {"claude": ".claude/skills", "codex": ".agents/skills", "antigravity": ".gemini/config/skills"}[agent]
    return os.path.lexists(home / folder / name)


# ---------------------------------------------------------------- finding skills

def test_skills_in_category_folders_are_found_with_their_group(cats):
    st = statemod.load()
    assert st.skills["kit-x"].group == "kit-cat"
    assert st.skills["kit-y"].group == "kit-cat/kit-sub"
    assert st.skills["cc-kit-z"].group == "kit-cat" and st.skills["cc-kit-z"].agent == "claude"
    assert st.skills["kit-canary"].group is None
    assert not st.errors and "no_skill_md" not in codes(st)
    assert statemod.groups(st.skills) == {"kit-cat", "kit-cat/kit-sub"}


def test_a_skills_own_folders_are_not_categories(fake_repo):
    d = add_skill(fake_repo, "core/kit-x")
    add_skill(fake_repo, "core/kit-x/scripts/kit-inner")     # inside a skill: never looked at
    st = statemod.load()
    assert "kit-inner" not in st.skills and st.skills["kit-x"].path == d and not st.problems


def test_empty_category_warns(fake_repo):
    (fake_repo / "core" / "kit-empty" / "kit-deeper").mkdir(parents=True)
    st = statemod.load()
    msgs = [p.message for p in st.problems if p.code == "no_skill_md"]
    assert msgs == ["core/kit-empty/kit-deeper/ has no SKILL.md and no skills inside; ignored"]


def test_duplicate_names_across_categories_are_an_error(cats):
    add_skill(cats, "core/kit-other/kit-x")
    st = statemod.load()
    assert "duplicate_skill" in codes(st, "error") and "kit-x" not in st.skills


def test_deprecated_skill_in_a_category_is_found(fake_repo):
    add_skill(fake_repo, "deprecated/core/kit-cat/kit-old")
    st = statemod.load()
    assert st.deprecated["kit-old"].group == "kit-cat" and "kit-old" not in st.skills


def test_nested_skill_links_flat_by_name(cats, fake_home):
    write_profile(cats, "default", "kit-canary", "kit-y")
    ops.apply(ops.make_plan()[1])
    assert linked(fake_home, "claude", "kit-y") and linked(fake_home, "codex", "kit-y")


# ---------------------------------------------------------------- group references

def test_profile_group_line_turns_on_the_group_and_below(cats):
    write_profile(cats, "default", "kit-canary", "kit-cat/")
    st = statemod.load()
    assert names(st.active["claude"]) == ["cc-kit-z", "kit-canary", "kit-x", "kit-y"]
    assert names(st.active["codex"]) == ["kit-canary", "kit-x", "kit-y"]     # cc-kit-z is Claude's
    write_profile(cats, "default", "kit-cat/kit-sub/")
    assert names(statemod.load().active["codex"]) == ["kit-y"]


def test_group_line_picks_up_skills_added_later(cats):
    write_profile(cats, "default", "kit-cat/")
    add_skill(cats, "core/kit-cat/kit-new")
    assert "kit-new" in names(statemod.load().active["codex"])


def test_unknown_group_is_an_error(cats):
    write_profile(cats, "default", "kit-nope/")
    st = statemod.load()
    assert [p.message for p in st.errors] == ["profiles/default.txt:1: no group named 'kit-nope/'"]


def test_group_with_only_deprecated_skills_is_fine(fake_repo):
    add_skill(fake_repo, "deprecated/core/kit-cat/kit-old")
    write_profile(fake_repo, "default", "kit-cat/")
    st = statemod.load()
    assert not st.errors and names(st.active["codex"]) == []


def test_enabled_lines_with_groups_and_later_lines_win(cats, fake_home):
    write_enabled(fake_home, "kit-cat/", "-kit-x")
    assert names(statemod.load().active["codex"]) == ["kit-canary", "kit-y"]
    write_enabled(fake_home, "kit-cat/ codex")
    st = statemod.load()
    assert "kit-x" in names(st.active["codex"]) and "kit-x" not in names(st.active["claude"])


def test_enable_and_disable_a_group(cats, nak, fake_home):
    code, out, err = nak("enable", "kit-cat/")
    assert code == 0, out + err
    assert "kit-cat/ is now on" in out
    assert (fake_home / ".config" / "nak" / "enabled").read_text() == "kit-cat/\n"
    st = statemod.load()
    assert {"kit-x", "kit-y", "cc-kit-z"} <= set(names(st.active["claude"]))
    assert "was already on" in nak("enable", "kit-cat/")[1]
    assert nak("disable", "kit-cat/")[0] == 0
    assert (fake_home / ".config" / "nak" / "enabled").read_text() == ""
    assert names(statemod.load().active["claude"]) == ["kit-canary"]


def test_enabling_a_group_replaces_lines_about_its_skills(cats, fake_home):
    write_enabled(fake_home, "-kit-x", "kit-y codex")
    d = ops.set_enabled("kit-cat/", True)
    assert d["changed"] and d["skills"] == ["cc-kit-z", "kit-x", "kit-y"]
    assert (fake_home / ".config" / "nak" / "enabled").read_text() == "kit-cat/\n"
    write_enabled(fake_home, "-kit-x claude", "kit-y codex")
    ops.set_enabled("kit-cat/", True, "claude")                     # one agent: only its lines go
    assert (fake_home / ".config" / "nak" / "enabled").read_text() == "kit-y codex\nkit-cat/ claude\n"


def test_disabling_a_group_in_the_profile_adds_a_minus_line(cats, fake_home):
    write_profile(cats, "default", "kit-canary", "kit-cat/")
    ops.set_enabled("kit-cat/kit-sub/", False, "codex")
    assert (fake_home / ".config" / "nak" / "enabled").read_text() == "-kit-cat/kit-sub/ codex\n"
    st = statemod.load()
    assert "kit-y" not in names(st.active["codex"]) and "kit-y" in names(st.active["claude"])


def test_enable_unknown_group(cats, nak):
    out = json.loads(nak("enable", "kit-nope/", "--json")[1])
    assert out["error"]["code"] == "unknown_group" and "kit-cat/" in out["error"]["message"]


def test_tui_style_preview_with_a_group(cats):
    p = ops.preview([ops.Change("kit-cat/", True)])
    assert p["enabled"] == "kit-cat/\n" and not p["plan"].errors


# ---------------------------------------------------------------- list and show

def test_list_shows_groups_and_filters(cats, nak):
    out = nak("list")[1]
    assert "GROUP" in out and "kit-cat/kit-sub" in out
    rows = json.loads(nak("list", "--group", "kit-cat/kit-sub", "--json")[1])["data"]["skills"]
    assert [r["name"] for r in rows] == ["kit-y"]
    rows = json.loads(nak("list", "--group", "kit-cat", "--json")[1])["data"]["skills"]
    assert [r["name"] for r in rows] == ["cc-kit-z", "kit-x", "kit-y"]
    assert json.loads(nak("list", "--group", "kit-nope", "--json")[1])["error"]["code"] == "unknown_group"


def test_library_lines_carry_the_group(cats, nak):
    lines = nak("list", "--library")[1].splitlines()
    assert "kit-x [kit-cat]: Does a thing." in lines
    assert "kit-y [kit-cat/kit-sub]: Does a thing." in lines
    assert "cc-kit-z [kit-cat] (claude only): Does a thing." in lines
    assert nak("list", "--library", "--group", "kit-cat/kit-sub")[1].splitlines() == ["kit-y [kit-cat/kit-sub]: Does a thing."]


def test_show_reports_the_group(cats):
    assert ops.show("kit-y")["group"] == "kit-cat/kit-sub"
    assert ops.show("kit-y")["path"] == "core/kit-cat/kit-sub/kit-y"


def test_flat_repo_list_has_no_group_column(fake_repo, nak):
    assert "GROUP" not in nak("list")[1]


# ---------------------------------------------------------------- nak new skill --group

def test_new_skill_in_a_group(cats, nak):
    code, out, err = nak("new", "skill", "kit-made", "--group", "kit-cat/kit-fresh", "--description", "Makes x.")
    assert code == 0, out + err
    assert (cats / "core" / "kit-cat" / "kit-fresh" / "kit-made" / "SKILL.md").is_file()
    assert statemod.load().skills["kit-made"].group == "kit-cat/kit-fresh"


def test_new_agent_skill_in_a_group(cats):
    d = ops.new_skill("cc-kit-made", agent="claude", group="kit-cat")
    assert d["path"] == "agents/claude/kit-cat/cc-kit-made"


@pytest.mark.parametrize("group,why", [("Kit-Bad", "isn't a valid group"), ("kit-cat/kit-x", "is a skill's name"),
                                       ("kit-a//kit-b", "isn't a valid group")])
def test_new_skill_bad_group(cats, group, why):
    with pytest.raises(CoreError) as e:
        ops.new_skill("kit-made", group=group)
    assert e.value.code == "bad_group" and why in e.value.message


def test_new_skill_cannot_go_inside_a_skill(cats):
    add_skill(cats, "core/kit-cat/kit-holder")
    with pytest.raises(CoreError) as e:
        ops.new_skill("kit-made", group="kit-cat/kit-holder")
    assert e.value.code == "bad_group"


# ---------------------------------------------------------------- retire and restore

def test_deprecate_and_restore_keep_the_category(cats):
    d = retire.deprecate(statemod.load(), "kit-y", reason="old")
    assert d["to"] == "deprecated/core/kit-cat/kit-sub/kit-y"
    assert not (cats / "core" / "kit-cat" / "kit-sub").exists()     # left empty: removed
    assert (cats / "core" / "kit-cat" / "kit-x").is_dir()           # the rest stays
    r = retire.restore(statemod.load(), "kit-y")
    assert r["to"] == "core/kit-cat/kit-sub/kit-y"
    assert (cats / "core" / "kit-cat" / "kit-sub" / "kit-y" / "SKILL.md").is_file()
    assert not (cats / "deprecated" / "core" / "kit-cat").exists()
    assert statemod.load().skills["kit-y"].group == "kit-cat/kit-sub"


def test_deprecate_keeps_a_category_with_other_files(cats):
    (cats / "core" / "kit-cat" / "kit-sub" / "notes.md").write_text("mine\n")
    retire.deprecate(statemod.load(), "kit-y", reason="old")
    assert (cats / "core" / "kit-cat" / "kit-sub" / "notes.md").is_file()


# ---------------------------------------------------------------- fingerprint

def bump(p):
    t = time.time() + 5
    os.utime(p, (t, t))


@pytest.mark.parametrize("rel", ["core/kit-cat/kit-sub/kit-y/SKILL.md", "agents/claude/kit-cat/cc-kit-z/SKILL.md"])
def test_fingerprint_sees_nested_skills(cats, rel):
    before = ops.fingerprint()
    f = cats / rel
    f.write_text(f.read_text() + "more\n")
    bump(f)
    assert ops.fingerprint() != before


def test_fingerprint_sees_a_new_nested_skill(cats):
    before = ops.fingerprint()
    add_skill(cats, "core/kit-cat/kit-sub/kit-new")
    assert ops.fingerprint() != before

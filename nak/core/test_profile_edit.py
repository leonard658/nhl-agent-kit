"""Profiles decide which skills are on: ops.set_in_profile edits one skill's line, and
ops.apply_shown applies exactly the plan that was shown."""
import pytest

from nak.core import lock, ops
from nak.core import plan as planmod
from nak.core import state as statemod
from nak.core.errors import CoreError
from nak.core.test_lock import add_vendor, entry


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


def default(repo):
    return repo / "profiles" / "default.txt"


def active(agent="claude"):
    return [s.name for s in statemod.load().active[agent]]


# ---------------------------------------------------------------- the profile is all there is

def test_an_old_enabled_file_is_ignored(world, fake_home):
    d = fake_home / ".config" / "nak"
    d.mkdir(parents=True, exist_ok=True)
    (d / "enabled").write_text("lib-skill\n-kit-canary\n")
    assert active() == ["kit-canary"]


# ---------------------------------------------------------------- set_in_profile

def test_add_and_drop_keep_the_rest_of_the_file(world):
    default(world).write_bytes(b"# mine\nkit-canary   # why\n")
    d = ops.set_in_profile("lib-skill", True)
    assert d == {"skill": "lib-skill", "on": True, "profile": "default", "file": "profiles/default.txt", "changed": True}
    assert default(world).read_bytes() == b"# mine\nkit-canary   # why\nlib-skill\n"
    ops.set_in_profile("kit-canary", False)
    assert default(world).read_bytes() == b"# mine\nlib-skill\n"
    assert active() == ["lib-skill"]


def test_line_endings_and_a_missing_last_newline(world):
    default(world).write_bytes(b"# x\r\nkit-canary")
    ops.set_in_profile("lib-skill", True)
    assert default(world).read_bytes() == b"# x\r\nkit-canary\r\nlib-skill\r\n"


def test_nothing_to_change_writes_nothing(world):
    stamp = default(world).stat().st_mtime_ns
    assert not ops.set_in_profile("kit-canary", True)["changed"]
    assert not ops.set_in_profile("lib-skill", False)["changed"]
    assert default(world).stat().st_mtime_ns == stamp


def test_another_profile_and_this_machines(world):
    (world / "profiles" / "web.txt").write_text("kit-canary\n")
    ops.set_in_profile("lib-skill", True, "web")
    assert "lib-skill" in (world / "profiles" / "web.txt").read_text() and "lib-skill" not in default(world).read_text()
    ops.set_profile("web")
    ops.set_in_profile("lib-skill", False)
    assert (world / "profiles" / "web.txt").read_text() == "kit-canary\n"


def test_toml_profile(world):
    f = world / "profiles" / "lean.toml"
    f.write_text('skills = ["kit-canary"]   # keep\ntools = ["read"]\n')
    ops.set_in_profile("lib-skill", True, "lean")
    assert f.read_text() == 'skills = ["kit-canary", "lib-skill"]   # keep\ntools = ["read"]\n'
    ops.set_in_profile("kit-canary", False, "lean")
    assert [s.name for s in statemod.load(profile="lean").active["claude"]] == ["lib-skill"]


def test_a_skill_from_a_group_line(world):
    add_skill(world, "core/kit-cat/kit-x")
    default(world).write_text("kit-cat/\n")
    assert not ops.set_in_profile("kit-x", True)["changed"]
    with pytest.raises(CoreError) as e:
        ops.set_in_profile("kit-x", False)
    assert e.value.code == "in_group" and "kit-cat/" in e.value.message
    assert default(world).read_text() == "kit-cat/\n"


@pytest.mark.parametrize("name,on,profile,code", [
    ("nope", True, None, "unknown_skill"), ("nope", False, None, "unknown_skill"),
    ("old-skill", True, None, "deprecated_skill"), ("lib-skill", True, "nope", "unknown_profile")])
def test_refusals(world, name, on, profile, code):
    add_skill(world, "deprecated/core/old-skill")
    before = default(world).read_bytes()
    with pytest.raises(CoreError) as e:
        ops.set_in_profile(name, on, profile)
    assert e.value.code == code and default(world).read_bytes() == before


def test_a_skill_scoped_to_one_agent_reaches_only_it(two_agents, fake_repo):
    add_vendor(fake_repo, "acme", "scoped")
    lock.write(fake_repo, {"scoped": entry("scoped", agents=["claude"])})
    ops.set_in_profile("scoped", True)
    assert "scoped" in active("claude") and "scoped" not in active("other")


# ---------------------------------------------------------------- apply_shown

def test_apply_shown_applies_the_plan(world, fake_home):
    ops.set_in_profile("lib-skill", True)
    rec = ops.apply_shown(ops.make_plan()[1])
    assert rec["status"] == "applied" and (fake_home / ".claude" / "skills" / "lib-skill").exists()
    assert ops.make_plan()[1].changes == []
    ops.undo()
    assert not (fake_home / ".claude" / "skills" / "lib-skill").exists()


def test_apply_shown_refuses_a_plan_that_changed(world, fake_home):
    ops.set_in_profile("lib-skill", True)
    p = ops.make_plan()[1]
    ops.set_in_profile("kit-canary", False)
    with pytest.raises(CoreError) as e:
        ops.apply_shown(p)
    assert e.value.code == "stale_plan"
    assert not (fake_home / ".claude" / "skills" / "lib-skill").exists()
    assert (fake_home / ".claude" / "skills" / "kit-canary").exists()


def test_apply_shown_refuses_errors_and_a_held_lock(world):
    ops.set_in_profile("lib-skill", True)
    p = ops.make_plan()[1]
    with planmod.lock():
        with pytest.raises(CoreError) as e:
            ops.apply_shown(p)
    assert e.value.code == "locked"
    default(world).write_text("missing\n")
    with pytest.raises(CoreError) as e:
        ops.apply_shown(p)
    assert e.value.code == "state_errors"


# ---------------------------------------------------------------- CLI

@pytest.mark.parametrize("cmd", ["enable", "disable"])
def test_enable_and_disable_send_skills_to_profiles(world, nak, cmd):
    before = default(world).read_bytes()
    code, _, err = nak(cmd, "lib-skill")
    assert code == 2 and "profiles/<name>.txt" in err and default(world).read_bytes() == before

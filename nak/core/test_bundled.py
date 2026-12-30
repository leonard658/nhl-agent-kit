import json
import shutil

import pytest

from nak.core import bundled, ops
from nak.core import state as statemod
from nak.core.errors import CoreError


def test_skill_scout_ships_with_nak():
    found = bundled.bundled_skills()
    assert "skill-scout" in found
    s = found["skill-scout"]
    assert s.source == "nak" and (s.path / "tests.yaml").is_file()


def test_library_and_show_include_bundled(fake_repo, nak):
    code, out, _ = nak("list", "--library")
    assert code == 0 and "skill-scout:" in out
    code, out, _ = nak("show", "skill-scout", "--json")
    d = json.loads(out)["data"]
    assert d["source"] == "nak" and "name: skill-scout" in d["text"]


def test_bundled_skills_are_never_linked_or_in_a_profile(fake_repo, nak):
    st = statemod.load()
    assert "skill-scout" not in st.skills
    code, out, _ = nak("plan", "--json")
    assert "skill-scout" not in out
    with pytest.raises(CoreError) as e:
        ops.set_in_profile("skill-scout", True)
    assert e.value.code == "unknown_skill"


def test_repo_skill_with_a_bundled_name_is_an_error(fake_repo):
    shutil.copytree(fake_repo / "core" / "kit-canary", fake_repo / "core" / "skill-scout")
    md = fake_repo / "core" / "skill-scout" / "SKILL.md"
    md.write_text(md.read_text().replace("name: kit-canary", "name: skill-scout"))
    st = statemod.load()
    assert "skill-scout" not in st.skills
    assert any(p.code == "reserved_name" for p in st.errors)


def test_role_with_a_bundled_name_is_an_error(fake_repo):
    (fake_repo / "roles").mkdir()
    (fake_repo / "roles" / "skill-scout.md").write_text("---\nname: skill-scout\ndescription: x\n---\nbody\n")
    from nak.core import roles
    st = statemod.load()
    problems = []
    roles.load_roles(st, problems)
    assert any(p.code == "bad_role" and "also a skill" in p.message for p in problems)


def test_guide(fake_repo, nak):
    code, out, _ = nak("guide")
    assert code == 0 and "skill-scout:" in out
    code, out, _ = nak("guide", "skill-scout")
    assert out.startswith("---\nname: skill-scout")
    code, out, _ = nak("guide", "nope", "--json")
    assert code == 1 and json.loads(out)["error"]["code"] == "unknown_guide"
    code, out, _ = nak("guide", "skill-scout", "nope", "--json")
    assert code == 1 and json.loads(out)["error"]["code"] == "unknown_topic"


def test_audit_and_test_find_bundled(fake_repo):
    r = ops.audit("skill-scout")
    assert r["reports"][0]["skill"] == "skill-scout" and not r["blocked"]

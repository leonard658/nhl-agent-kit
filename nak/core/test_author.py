import json
import shutil

import pytest

from nak.core import state as statemod
from nak.core.state import parse_frontmatter


def j(nak, *argv):
    code, out, _ = nak(*argv, "--json")
    return code, json.loads(out)


# ---------------------------------------------------------------- nak new skill

def test_new_core_skill_loads_and_commits_nothing(fake_repo, nak):
    code, d = j(nak, "new", "skill", "deploy-check", "--description", "Checks a deploy: health, logs, rollback.")
    assert code == 0, d
    assert d["data"]["path"] == "core/deploy-check"
    folder = fake_repo / "core" / "deploy-check"
    fm = parse_frontmatter((folder / "SKILL.md").read_text())
    assert fm == {"name": "deploy-check", "description": "Checks a deploy: health, logs, rollback."}
    assert "should_trigger" in (folder / "tests.yaml").read_text()
    st = statemod.load()
    assert "deploy-check" in st.skills and not st.errors
    assert all(st.skills["deploy-check"] not in v for v in st.active.values())   # library until enabled


def test_new_skill_without_description_is_a_todo(fake_repo, nak):
    code, d = j(nak, "new", "skill", "later")
    assert code == 0 and d["data"]["todo"]
    assert statemod.load().skills["later"].description.startswith("TODO")


def test_new_skill_text_lists_next_steps(fake_repo, nak):
    code, out, _ = nak("new", "skill", "thing")
    assert code == 0 and "created core/thing/" in out and "nak test thing" in out


def test_new_agent_skill_needs_the_prefix(fake_repo, nak):
    code, d = j(nak, "new", "skill", "thing", "--agent", "claude")
    assert code == 1 and d["error"]["code"] == "bad_name" and "cc-thing" in d["error"]["message"]
    code, d = j(nak, "new", "skill", "cc-thing", "--agent", "claude")
    assert code == 0 and d["data"]["path"] == "agents/claude/cc-thing"
    s = statemod.load().skills["cc-thing"]
    assert s.agent == "claude"
    code, d = j(nak, "new", "skill", "cc-x", "--agent", "nobody")
    assert d["error"]["code"] == "unknown_agent"


@pytest.mark.parametrize("name", ["Bad", "two--hyphens", "trail-", "has space", "x_y"])
def test_new_skill_bad_names(fake_repo, nak, name):
    code, d = j(nak, "new", "skill", name)
    assert code == 1 and d["error"]["code"] == "bad_name"


def test_new_skill_names_are_unique(fake_repo, nak):
    taken = ["kit-canary", "skill-scout"]                           # a repo skill, one nak ships
    (fake_repo / "roles").mkdir()
    (fake_repo / "roles" / "a-role.md").write_text("---\nname: a-role\ndescription: x\n---\n")
    (fake_repo / "skills.lock").write_text(
        '[from-lock]\nsource = "github.com/o/r"\npath = "p"\nref = "' + "a" * 40 + '"\nhash = "sha256:x"\nowner = "o"\n')
    shutil.copytree(fake_repo / "core" / "kit-canary", fake_repo / "deprecated" / "core" / "old-one")
    md = fake_repo / "deprecated" / "core" / "old-one" / "SKILL.md"
    md.write_text(md.read_text().replace("name: kit-canary", "name: old-one"))
    for name in taken + ["a-role", "from-lock", "old-one"]:
        code, d = j(nak, "new", "skill", name)
        assert code == 1 and d["error"]["code"] == "name_taken", name
    assert not (fake_repo / "core" / "a-role").exists()


def test_new_skill_multiline_description_refused(fake_repo):
    from nak.core import ops
    from nak.core.errors import CoreError
    with pytest.raises(CoreError) as e:
        ops.new_skill("x-y", description="one\ntwo")
    assert e.value.code == "bad_description"
    assert not (fake_repo / "core" / "x-y").exists()


def test_new_skill_quotes_awkward_descriptions(fake_repo, nak):
    desc = '"Quoted" start: and a # hash'
    code, d = j(nak, "new", "skill", "awkward", "--description", desc)
    assert code == 0
    assert statemod.load().skills["awkward"].description == desc

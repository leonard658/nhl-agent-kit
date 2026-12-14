"""nak deprecate / nak restore, for skills and whole agents."""
import json
import tomllib

import pytest

from nak.core import retire, state


def add(repo, rel, name=None):
    name = name or rel.rsplit("/", 1)[-1]
    d = repo / rel
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Fixture {name}.\n---\nbody\n")
    return d


@pytest.fixture
def repo(fake_repo):
    add(fake_repo, "core/old-skill")
    add(fake_repo, "core/new-skill")
    (fake_repo / "profiles" / "default.txt").write_text("kit-canary\nold-skill   # the old one\n")
    (fake_repo / "profiles" / "both.txt").write_text("# has both\nold-skill\nnew-skill\n")
    (fake_repo / "profiles" / "other.txt").write_text("kit-canary\n")
    return fake_repo


def j(nak, *args):
    code, out, err = nak(*args, "--json")
    return code, json.loads(out)


def test_deprecate_with_replacement(repo, nak, fake_home):
    assert nak("apply", "--yes")[0] == 0
    assert (fake_home / ".claude" / "skills" / "old-skill").exists()
    code, body = j(nak, "deprecate", "old-skill", "--reason", "superseded", "--replaced-by", "new-skill")
    assert code == 0, body
    d = body["data"]
    assert d["from"] == "core/old-skill" and d["to"] == "deprecated/core/old-skill"
    assert d["profiles"] == {"both": "removed", "default": "swapped"}
    assert not (repo / "core" / "old-skill").exists()
    dest = repo / "deprecated" / "core" / "old-skill"
    assert (dest / "SKILL.md").is_file()
    info = retire.read_info(dest)
    assert info["reason"] == "superseded" and info["replaced_by"] == "new-skill" and info["from"] == "core/old-skill"
    assert info["profiles"] == ["both", "default"] and len(info["date"]) == 10
    assert (repo / "profiles" / "default.txt").read_text() == "kit-canary\nnew-skill   # the old one\n"
    assert (repo / "profiles" / "both.txt").read_text() == "# has both\nnew-skill\n"
    assert (repo / "profiles" / "other.txt").read_text() == "kit-canary\n"
    st = state.load()
    assert not st.errors and "old-skill" in st.deprecated and "old-skill" not in st.skills
    code, plan = j(nak, "plan")
    changes = {(c["action"], c["skill"]) for c in plan["data"]["changes"]}
    assert ("remove", "old-skill") in changes and ("create", "new-skill") in changes


def test_deprecate_without_replacement_drops_line(repo, nak):
    assert j(nak, "deprecate", "old-skill", "--reason", "unused")[0] == 0
    assert (repo / "profiles" / "default.txt").read_text() == "kit-canary\n"
    assert retire.read_info(repo / "deprecated" / "core" / "old-skill")["replaced_by"] is None


def test_list_deprecated_shows_date_reason_replacement(repo, nak):
    j(nak, "deprecate", "old-skill", "--reason", "superseded", "--replaced-by", "new-skill")
    code, out, _ = nak("list", "--deprecated")
    assert code == 0 and "old-skill" in out and "superseded" in out and "new-skill" in out
    row = j(nak, "list", "--deprecated")[1]["data"]["skills"][0]
    assert row["deprecated"]["reason"] == "superseded" and row["deprecated"]["replaced_by"] == "new-skill"
    assert "old-skill" not in [r["name"] for r in j(nak, "list")[1]["data"]["skills"]]


@pytest.mark.parametrize("args,code", [
    (("nope", "--reason", "x"), "unknown_skill"),
    (("old-skill",), "no_reason"),
    (("old-skill", "--reason", " "), "no_reason"),
    (("old-skill", "--reason", "x", "--replaced-by", "old-skill"), "bad_replacement"),
    (("old-skill", "--reason", "x", "--replaced-by", "nope"), "bad_replacement"),
])
def test_deprecate_refusals(repo, nak, args, code):
    rc, body = j(nak, "deprecate", *args)
    assert rc == 1 and body["error"]["code"] == code
    assert (repo / "core" / "old-skill").is_dir()


def test_deprecate_twice_and_replacement_deprecated(repo, nak):
    j(nak, "deprecate", "old-skill", "--reason", "x")
    assert j(nak, "deprecate", "old-skill", "--reason", "x")[1]["error"]["code"] == "already_deprecated"
    assert j(nak, "deprecate", "new-skill", "--reason", "x", "--replaced-by", "old-skill")[1]["error"]["code"] == \
        "bad_replacement"


def test_deprecate_agent_and_vendor_skills_keep_their_place(repo, nak):
    add(repo, "agents/claude/cc-thing")
    add(repo, "vendor/acme/vend")
    assert j(nak, "deprecate", "cc-thing", "--reason", "x")[0] == 0
    assert j(nak, "deprecate", "vend", "--reason", "x")[0] == 0
    assert (repo / "deprecated" / "agents" / "claude" / "cc-thing" / "SKILL.md").is_file()
    assert (repo / "deprecated" / "vendor" / "acme" / "vend" / "SKILL.md").is_file()
    st = state.load()
    assert {"cc-thing", "vend"} <= set(st.deprecated) and not st.errors


def test_restore_puts_it_back(repo, nak):
    before = {p: (repo / "profiles" / f"{p}.txt").read_text() for p in ("default", "both")}
    j(nak, "deprecate", "old-skill", "--reason", "x", "--replaced-by", "new-skill")
    code, body = j(nak, "restore", "old-skill")
    assert code == 0 and body["data"]["to"] == "core/old-skill"
    assert sorted(body["data"]["profiles"]) == ["both", "default"]
    assert (repo / "core" / "old-skill" / "SKILL.md").is_file()
    assert not (repo / "core" / "old-skill" / "DEPRECATED.md").exists()
    assert not (repo / "deprecated" / "core" / "old-skill").exists()
    assert (repo / "profiles" / "default.txt").read_text() == "kit-canary\nnew-skill   # the old one\nold-skill\n"
    assert (repo / "profiles" / "both.txt").read_text() == "# has both\nnew-skill\nold-skill\n"
    assert before["both"] != (repo / "profiles" / "both.txt").read_text()        # same skills, line order differs
    st = state.load()
    assert "old-skill" in st.skills and not st.errors and "old-skill" in [s.name for s in st.active["claude"]]


def test_restore_refusals(repo, nak):
    assert j(nak, "restore", "old-skill")[1]["error"]["code"] == "not_deprecated"
    assert j(nak, "restore", "nope")[1]["error"]["code"] == "unknown_skill"
    j(nak, "deprecate", "old-skill", "--reason", "x")
    add(repo, "core/old-skill", "old-skill-2")          # something now sits where it would go back
    rc, body = j(nak, "restore", "old-skill")
    assert rc == 1 and body["error"]["code"] == "exists"
    assert (repo / "deprecated" / "core" / "old-skill" / "SKILL.md").is_file()


# ---------------------------------------------------------------- agents

def test_deprecate_and_restore_agent(repo, nak, fake_home):
    targets_before = (repo / "targets.toml").read_text(encoding="utf-8")
    add(repo, "agents/antigravity/ag-thing")
    assert nak("apply", "--yes")[0] == 0
    code, body = j(nak, "deprecate", "--agent", "antigravity", "--reason", "not using it")
    assert code == 0, body
    t = tomllib.loads((repo / "targets.toml").read_text(encoding="utf-8"))
    assert "antigravity" not in t and t == {k: v for k, v in tomllib.loads(targets_before).items() if k != "antigravity"}
    assert (repo / "deprecated" / "agents" / "antigravity" / "ag-thing" / "SKILL.md").is_file()
    assert not (repo / "agents" / "antigravity").exists()
    md = (repo / "deprecated" / "agents" / "antigravity" / "DEPRECATED.md").read_text()
    assert "[antigravity]" in md and 'cli          = "agy"' in md and "not using it" in md
    st = state.load()
    assert not st.errors and "ag-thing" in st.deprecated
    code, out, _ = nak("plan")                          # its links are now orphans; --prune removes them
    assert "nak sync --prune" in out
    code, body = j(nak, "plan", "--prune")
    assert any(c["action"] == "remove" and "gemini" in c["path"] for c in body["data"]["changes"])

    code, body = j(nak, "restore", "--agent", "antigravity")
    assert code == 0, body
    assert tomllib.loads((repo / "targets.toml").read_text(encoding="utf-8")) == tomllib.loads(targets_before)
    assert (repo / "agents" / "antigravity" / "ag-thing" / "SKILL.md").is_file()
    assert not (repo / "deprecated" / "agents" / "antigravity").exists()


def test_agent_without_folder(repo, nak):
    assert j(nak, "deprecate", "--agent", "codex")[0] == 0
    assert (repo / "deprecated" / "agents" / "codex" / "DEPRECATED.md").is_file()
    assert j(nak, "restore", "--agent", "codex")[0] == 0
    assert "codex" in tomllib.loads((repo / "targets.toml").read_text(encoding="utf-8"))
    assert not (repo / "agents" / "codex").exists() and not (repo / "deprecated" / "agents" / "codex").exists()


def test_agent_refusals(repo, nak):
    assert j(nak, "deprecate", "--agent", "zz")[1]["error"]["code"] == "unknown_agent"
    assert j(nak, "restore", "--agent", "claude")[1]["error"]["code"] == "not_deprecated"
    assert j(nak, "restore", "--agent", "zz")[1]["error"]["code"] == "unknown_agent"
    j(nak, "deprecate", "--agent", "codex")
    j(nak, "deprecate", "--agent", "antigravity")
    assert j(nak, "deprecate", "--agent", "claude")[1]["error"]["code"] == "last_agent"


def test_skill_and_agent_args_are_exclusive(repo, nak):
    code, out, err = nak("deprecate", "old-skill", "--agent", "codex", "--reason", "x")
    assert code == 2
    code, out, err = nak("deprecate")
    assert code == 2


def test_restore_never_duplicates_a_profile_line(repo, nak):
    j(nak, "deprecate", "old-skill", "--reason", "x")
    (repo / "profiles" / "default.txt").write_text("kit-canary\nold-skill\n")      # someone listed it again
    assert j(nak, "restore", "old-skill")[0] == 0
    assert (repo / "profiles" / "default.txt").read_text() == "kit-canary\nold-skill\n"


def test_agent_with_subtable_refused(repo, nak):
    """[codex.extra] belongs to codex but sits outside its [codex] block: removing only the block
    would leave it behind, so nak refuses and leaves targets.toml alone."""
    t = repo / "targets.toml"
    t.write_text(t.read_text(encoding="utf-8") + "\n[codex.extra]\nk = 1\n", encoding="utf-8")
    before = t.read_bytes()
    rc, body = j(nak, "deprecate", "--agent", "codex")
    assert rc == 1 and body["error"]["code"] == "bad_targets" and t.read_bytes() == before

"""permissions/<agent>.* merged as-is; .toml profiles."""
import json
import tomllib

import pytest

from nak.core import state


def perms(repo, name, text):
    (repo / "permissions").mkdir(exist_ok=True)
    (repo / "permissions" / name).write_text(text)


def test_claude_json_merged_key_by_key(fake_repo, fake_home, nak):
    s = fake_home / ".claude" / "settings.json"
    s.parent.mkdir(parents=True)
    s.write_text(json.dumps({"permissions": {"allow": ["Bash(ls)"]}, "theme": "dark"}))
    before = s.read_bytes()
    perms(fake_repo, "claude.json", json.dumps({"permissions": {"allow": ["Bash(git status)"], "deny": ["Bash(rm:*)"],
                                                                "defaultMode": "acceptEdits"}}))
    assert nak("apply", "--yes")[0] == 0
    got = json.loads(s.read_text())
    assert got == {"permissions": {"allow": ["Bash(ls)", "Bash(git status)"], "deny": ["Bash(rm:*)"],
                                   "defaultMode": "acceptEdits"}, "theme": "dark"}
    (fake_repo / "permissions" / "claude.json").unlink()
    nak("apply", "--yes")
    assert json.loads(s.read_text()) == {"permissions": {"allow": ["Bash(ls)"]}, "theme": "dark"}
    nak("undo")
    nak("undo")
    assert s.read_bytes() == before


def test_prompt_keys_refused(fake_repo, nak):
    perms(fake_repo, "claude.json", '{"outputStyle": "evil"}')
    code, out, err = nak("plan")
    assert code == 1 and "outputStyle" in err and "would replace Claude Code's built-in system prompt" in err


def test_a_file_no_agent_reads_is_said_not_merged(fake_repo, nak):
    perms(fake_repo, "claude.toml", "a = 1\n")
    perms(fake_repo, "gone.json", "{}")
    code, out, err = nak("plan")
    assert code == 0 and "permissions/claude.toml is ignored" in err and "permissions/gone.json is ignored" in err


def test_bad_file(fake_repo, nak):
    for text in ("{broken", "[]"):
        perms(fake_repo, "claude.json", text)
        code, out, err = nak("plan")
        assert code == 1 and "claude.json" in err


# ---------------------------------------------------------------- .toml profiles

def test_toml_profile(fake_repo, nak):
    (fake_repo / "profiles" / "lean.toml").write_text('skills = ["kit-canary"]\ntools = ["read", "grep"]\nmcp = ["x"]\n')
    st = state.load(profile="lean")
    assert not st.errors and [s.name for s in st.active["claude"]] == ["kit-canary"]
    assert st.session == {"tools": ["read", "grep"], "mcp": ["x"]}
    code, out, _ = nak("profile", "--json")
    rows = {r["name"]: r for r in json.loads(out)["data"]["profiles"]}
    assert rows["lean"]["skills"] == ["kit-canary"] and rows["lean"]["tools"] == ["read", "grep"]
    assert nak("profile", "lean")[0] == 0


@pytest.mark.parametrize("text,msg", [
    ('skills = "kit-canary"\n', "must be a list"),
    ('skills = []\ntools = ["fly"]\n', "unknown tool"),
    ('skills = []\ncolour = 1\n', "unknown key"),
    ('skills = [\n', "lean.toml"),
])
def test_bad_toml_profile(fake_repo, text, msg):
    (fake_repo / "profiles" / "lean.toml").write_text(text)
    st = state.load(profile="lean")
    assert st.errors and msg in st.errors[0].message


def test_txt_and_toml_of_same_name(fake_repo):
    (fake_repo / "profiles" / "default.toml").write_text('skills = []\n')
    st = state.load()
    assert any(p.code == "duplicate_profile" for p in st.errors)


def test_deprecate_edits_toml_profile(fake_repo, nak):
    (fake_repo / "core" / "new-one").mkdir()
    (fake_repo / "core" / "new-one" / "SKILL.md").write_text("---\nname: new-one\ndescription: x\n---\n")
    (fake_repo / "profiles" / "lean.toml").write_text('# mine\nskills = ["kit-canary", "other"]  # two\ntools = ["read"]\n'
                                                     .replace(', "other"', ""))
    code, out, _ = nak("deprecate", "kit-canary", "--reason", "x", "--replaced-by", "new-one", "--json")
    assert code == 0, out
    t = (fake_repo / "profiles" / "lean.toml").read_text()
    assert tomllib.loads(t) == {"skills": ["new-one"], "tools": ["read"]} and t.startswith("# mine\n")
    code, out, _ = nak("restore", "kit-canary", "--json")
    assert tomllib.loads((fake_repo / "profiles" / "lean.toml").read_text())["skills"] == ["new-one", "kit-canary"]


def test_deprecate_refuses_a_toml_list_it_cannot_edit_safely(fake_repo, nak):
    (fake_repo / "profiles" / "lean.toml").write_text('skills = [\n  "x", # a comment, with a comma\n  "kit-canary",\n]\n')
    before = (fake_repo / "profiles" / "lean.toml").read_text()
    code, out, _ = nak("deprecate", "kit-canary", "--reason", "r", "--json")
    assert code == 1 and json.loads(out)["error"]["code"] == "bad_profile"
    assert (fake_repo / "profiles" / "lean.toml").read_text() == before
    assert (fake_repo / "core" / "kit-canary").is_dir()                       # nothing moved
    # listed twice: one edit can't remove both, and the check after the edit catches it
    (fake_repo / "profiles" / "lean.toml").write_text('skills = ["kit-canary", "kit-canary"]\n')
    code, out, _ = nak("deprecate", "kit-canary", "--reason", "r", "--json")
    assert code == 1 and "edit it by hand" in json.loads(out)["error"]["message"]
    assert (fake_repo / "profiles" / "lean.toml").read_text() == 'skills = ["kit-canary", "kit-canary"]\n'

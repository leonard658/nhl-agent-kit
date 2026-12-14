"""builtins.toml through nak plan / apply / undo: only nak's keys change, undo restores bytes."""
import json
import tomllib

import pytest

USER_SETTINGS = {"theme": "dark", "permissions": {"allow": ["Bash(ls)"]}, "skillOverrides": {"mine": "name-only"}}
USER_CODEX = 'model = "gpt-6-astra"\n\n[[skills.config]]\nname = "mine"\nenabled = false\n'


@pytest.fixture
def homefiles(fake_home):
    s = fake_home / ".claude" / "settings.json"
    s.parent.mkdir(parents=True)
    s.write_text(json.dumps(USER_SETTINGS, indent=2))
    c = fake_home / ".codex" / "config.toml"
    c.parent.mkdir(parents=True)
    c.write_text(USER_CODEX)
    return s, c


def policy(repo, text):
    (repo / "builtins.toml").write_text(text)


POLICY = '''[claude]
disable_bundled = false
overrides = { "code-review" = "off", "loop" = "user-invocable-only" }

[codex]
bundled = true
disable = ["imagegen"]
'''


def j(nak, *a):
    code, out, err = nak(*a, "--json")
    return code, json.loads(out)


def test_plan_shows_file_steps(fake_repo, homefiles, nak):
    policy(fake_repo, POLICY)
    code, body = j(nak, "plan")
    assert code == 0
    files = {f["path"]: f for f in body["data"]["files"]}
    s, c = homefiles
    assert files[str(s)]["summary"] == ['+ skillOverrides.code-review = "off"',
                                        '+ skillOverrides.loop = "user-invocable-only"']
    assert files[str(c)]["kind"] == "block" and files[str(c)]["restart"] is True
    code, out, _ = nak("plan")
    assert "settings.json" in out and "skillOverrides.code-review" in out and "new sessions" in out


def test_apply_writes_only_nak_keys_and_undo_restores(fake_repo, homefiles, nak):
    s, c = homefiles
    before = s.read_bytes(), c.read_bytes()
    policy(fake_repo, POLICY)
    code, out, err = nak("apply", "--yes")
    assert code == 0, out + err
    got = json.loads(s.read_text())
    assert got == {**USER_SETTINGS, "skillOverrides": {"mine": "name-only", "code-review": "off",
                                                       "loop": "user-invocable-only"}}
    t = tomllib.loads(c.read_text())
    assert t["model"] == "gpt-6-astra"
    assert t["skills"]["config"] == [{"name": "mine", "enabled": False}, {"name": "imagegen", "enabled": False}]
    assert "bundled" not in t["skills"]
    code, body = j(nak, "plan")
    assert body["data"]["files"] == []                                       # applied: nothing left to do
    assert nak("undo")[0] == 0
    assert (s.read_bytes(), c.read_bytes()) == before


def test_removing_a_policy_line_removes_only_that_key(fake_repo, homefiles, nak):
    s, _ = homefiles
    policy(fake_repo, POLICY)
    nak("apply", "--yes")
    policy(fake_repo, POLICY.replace(', "loop" = "user-invocable-only"', ""))
    assert nak("apply", "--yes")[0] == 0
    assert json.loads(s.read_text())["skillOverrides"] == {"mine": "name-only", "code-review": "off"}
    (fake_repo / "builtins.toml").unlink()
    assert nak("apply", "--yes")[0] == 0
    assert json.loads(s.read_text()) == USER_SETTINGS
    assert "nak" not in homefiles[1].read_text()


def test_disable_all_bundled(fake_repo, homefiles, nak):
    s, c = homefiles
    policy(fake_repo, "[claude]\ndisable_bundled = true\n[codex]\nbundled = false\n")
    assert nak("apply", "--yes")[0] == 0
    assert json.loads(s.read_text())["disableBundledSkills"] is True
    assert tomllib.loads(c.read_text())["skills"]["bundled"] == {"enabled": False}


def test_users_own_value_is_a_conflict_not_overwritten(fake_repo, homefiles, nak):
    s, _ = homefiles
    policy(fake_repo, '[claude]\noverrides = { "mine" = "off", "code-review" = "off" }\n')
    code, body = j(nak, "plan")
    assert any("skillOverrides.mine is already set" in f["message"] for f in body["data"]["file_conflicts"])
    assert nak("apply", "--yes")[0] == 0
    got = json.loads(s.read_text())["skillOverrides"]
    assert got == {"mine": "name-only", "code-review": "off"}
    assert "conflict" in nak("plan")[1].lower()


def test_codex_clash_is_a_conflict(fake_repo, homefiles, nak):
    _, c = homefiles
    c.write_text("[skills.bundled]\nenabled = true\n")
    policy(fake_repo, "[codex]\nbundled = false\n")
    code, body = j(nak, "plan")
    assert body["data"]["files"] == [] and "clash" in body["data"]["file_conflicts"][0]["message"]


def test_antigravity_and_unknown_sections_warn(fake_repo, homefiles, nak):
    policy(fake_repo, '[antigravity]\ndisable = ["x"]\n[nope]\nbundled = false\n')
    code, out, err = nak("plan")
    assert code == 0 and "no setting for its built-in skills" in err and "no such agent" in err


@pytest.mark.parametrize("text,msg", [
    ('[claude]\noverrides = { "x" = "maybe" }\n', "overrides values"),
    ('[claude]\nbundled = false\n', "unknown key"),
    ('[codex]\ndisable = "imagegen"\n', "disable must be a list"),
    ('[codex]\nbundled = "no"\n', "true or false"),
    ('[claude\n', "builtins.toml"),
])
def test_bad_policy_stops_the_plan(fake_repo, homefiles, nak, text, msg):
    s, c = homefiles
    before = s.read_bytes(), c.read_bytes()
    policy(fake_repo, text)
    code, out, err = nak("apply", "--yes")
    assert code == 1 and msg in err
    assert (s.read_bytes(), c.read_bytes()) == before


def test_files_created_when_missing_and_removed_by_undo(fake_repo, fake_home, nak):
    policy(fake_repo, POLICY)
    assert nak("apply", "--yes")[0] == 0
    assert (fake_home / ".claude" / "settings.json").is_file() and (fake_home / ".codex" / "config.toml").is_file()
    assert nak("undo")[0] == 0
    assert not (fake_home / ".claude" / "settings.json").exists()
    assert not (fake_home / ".codex" / "config.toml").exists()


def test_undo_refuses_after_hand_edit(fake_repo, homefiles, nak):
    s, _ = homefiles
    policy(fake_repo, POLICY)
    nak("apply", "--yes")
    s.write_text(s.read_text().replace("dark", "light"))
    code, out, err = nak("undo")
    assert code == 1 and "changed after that apply" in err


def test_list_builtin(fake_repo, homefiles, nak):
    policy(fake_repo, POLICY)
    code, out, _ = nak("list", "--builtin")
    assert code == 0 and "code-review" in out and "off" in out and "pending" in out and "imagegen" in out
    nak("apply", "--yes")
    code, body = j(nak, "list", "--builtin")
    rows = {(r["agent"], r["skill"]): r for r in body["data"]["builtins"]}
    assert rows[("claude", "code-review")]["status"] == "applied"
    assert rows[("codex", "imagegen")]["setting"] == "off" and rows[("codex", "imagegen")]["status"] == "applied"
    assert body["data"]["unsupported"] == ["antigravity"]


def test_apply_refuses_a_settings_file_changed_after_the_plan(fake_repo, homefiles):
    from nak.core import ops
    s, _ = homefiles
    policy(fake_repo, POLICY)
    st, p = ops.make_plan()
    s.write_text(s.read_text().replace("dark", "light"))
    with pytest.raises(Exception) as e:
        ops.apply(p)
    assert e.value.code == "stale_plan" and "dark" not in s.read_text()


def test_broken_policy_shows_no_file_steps(fake_repo, homefiles, nak):
    """With builtins.toml broken, the plan must not show nak's keys being removed."""
    policy(fake_repo, POLICY)
    nak("apply", "--yes")
    policy(fake_repo, "[claude]\noverrides = { x = 1 }\n")
    code, out, _ = nak("plan", "--json")
    body = json.loads(out)
    assert code == 1 and body["ok"] is False
    from nak.core import ops
    st, p = ops.make_plan()
    assert p.errors and p.files == []

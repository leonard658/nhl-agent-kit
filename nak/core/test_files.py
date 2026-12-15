"""files.py: the four ways nak writes into agents' own files, and only its own parts."""
import json
import tomllib

import pytest

from nak.core import files
from nak.core.files import BlockWant, FileWant, JsonWant, LineWant


def apply_all(steps, tmp_path):
    rec = {"id": "t", "steps": []}
    for s in steps:
        assert files.matches(s)
        files.apply_step(s, rec, tmp_path / "backups", lambda r, op: r["steps"].append(op))
    return rec


def undo_all(rec):
    for op in reversed(rec["steps"]):
        assert files.undo_ready(op)
        files.undo_op(op)


def plan_apply(tmp_path, **wants):
    steps, conflicts = files.build(**wants)
    return steps, conflicts, apply_all(steps, tmp_path)


# ---------------------------------------------------------------- JSON

def test_json_merge_keeps_everything_else(tmp_path, fake_home):
    f = fake_home / ".claude" / "settings.json"
    f.parent.mkdir()
    user = {"theme": "dark", "permissions": {"allow": ["Bash(ls)"]}, "skillOverrides": {"mine": "off"}}
    f.write_text(json.dumps(user, indent=4))
    want = JsonWant(f, "claude", keys={("skillOverrides", "code-review"): "off", ("disableBundledSkills",): True})
    steps, conflicts, rec = plan_apply(tmp_path, json_wants=[want])
    assert conflicts == [] and [s.kind for s in steps] == ["json", "nak"]
    got = json.loads(f.read_text())
    assert got == {**user, "skillOverrides": {"mine": "off", "code-review": "off"}, "disableBundledSkills": True}
    assert steps[0].summary == ['+ skillOverrides.code-review = "off"', "+ disableBundledSkills = true"]
    # unchanged wants: no step at all
    assert files.build(json_wants=[want]) == ([], [])
    # drop one want: only that key leaves
    steps, _, _ = plan_apply(tmp_path, json_wants=[JsonWant(f, "claude", keys={("disableBundledSkills",): True})])
    assert json.loads(f.read_text()) == {**user, "disableBundledSkills": True}
    # nothing wanted: nak's last key leaves, the user's file is otherwise as it was
    plan_apply(tmp_path)
    assert json.loads(f.read_text()) == user
    assert files.read_owned() == {}


def test_json_never_overrides_users_value(tmp_path, fake_home):
    f = fake_home / "s.json"
    f.write_text('{"skillOverrides": {"code-review": "on"}}')
    steps, conflicts = files.build(json_wants=[JsonWant(f, "claude", keys={("skillOverrides", "code-review"): "off"})])
    assert steps == [] and len(conflicts) == 1 and "already set" in conflicts[0].message


def test_json_same_value_by_user_is_not_claimed(tmp_path, fake_home):
    f = fake_home / "s.json"
    f.write_text('{"x": 1}')
    want = JsonWant(f, "claude", keys={("x",): 1})
    assert files.build(json_wants=[want]) == ([], [])
    plan_apply(tmp_path)                                                   # nothing wanted
    assert json.loads(f.read_text()) == {"x": 1}                           # the user's key stays


def test_json_hand_edited_value_is_left_and_released(tmp_path, fake_home):
    f = fake_home / "s.json"
    f.write_text("{}")
    plan_apply(tmp_path, json_wants=[JsonWant(f, "claude", keys={("a", "b"): "off"})])
    f.write_text('{"a": {"b": "on"}}')                                     # the user changed it
    steps, conflicts, _ = plan_apply(tmp_path)
    assert json.loads(f.read_text()) == {"a": {"b": "on"}}
    assert files.read_owned() == {}


def test_json_created_parents_removed_when_empty(tmp_path, fake_home):
    f = fake_home / "s.json"
    f.write_text('{"keep": 1}')
    plan_apply(tmp_path, json_wants=[JsonWant(f, "claude", keys={("a", "b", "c"): 1})])
    assert json.loads(f.read_text()) == {"keep": 1, "a": {"b": {"c": 1}}}
    plan_apply(tmp_path)
    assert json.loads(f.read_text()) == {"keep": 1}


def test_json_list_items(tmp_path, fake_home):
    f = fake_home / "s.json"
    f.write_text('{"hooks": {"PreToolUse": [{"mine": true}]}}')
    item = {"matcher": "Bash", "hooks": [{"type": "command", "command": "nak hook x"}]}
    plan_apply(tmp_path, json_wants=[JsonWant(f, "claude", items=[(("hooks", "PreToolUse"), item)])])
    assert json.loads(f.read_text())["hooks"]["PreToolUse"] == [{"mine": True}, item]
    plan_apply(tmp_path)
    assert json.loads(f.read_text()) == {"hooks": {"PreToolUse": [{"mine": True}]}}


def test_json_file_created_and_removed(tmp_path, fake_home):
    f = fake_home / "deep" / "dir" / "s.json"
    _, _, rec = plan_apply(tmp_path, json_wants=[JsonWant(f, "claude", keys={("k",): "v"})])
    assert json.loads(f.read_text()) == {"k": "v"}
    plan_apply(tmp_path)
    assert not f.exists()


def test_json_invalid_file_is_a_conflict(tmp_path, fake_home):
    f = fake_home / "s.json"
    f.write_text("{not json")
    steps, conflicts = files.build(json_wants=[JsonWant(f, "claude", keys={("k",): 1})])
    assert steps == [] and "isn't valid JSON" in conflicts[0].message and f.read_text() == "{not json"


def test_json_keeps_crlf(tmp_path, fake_home):
    f = fake_home / "s.json"
    f.write_bytes(b'{\r\n  "a": 1\r\n}\r\n')
    plan_apply(tmp_path, json_wants=[JsonWant(f, "claude", keys={("b",): 2})])
    assert b"\r\n" in f.read_bytes() and b"\n\n" not in f.read_bytes().replace(b"\r\n", b"")


# ---------------------------------------------------------------- TOML block

def test_block_added_replaced_removed(tmp_path, fake_home):
    f = fake_home / ".codex" / "config.toml"
    f.parent.mkdir()
    user = 'model = "x"\n\n[mcp_servers.mine]\ncommand = "a"\n'
    f.write_text(user)
    part = ("built-in skills", '[[skills.config]]\nname = "imagegen"\nenabled = false\n')
    plan_apply(tmp_path, block_wants=[BlockWant(f, "codex", [part])])
    text = f.read_text()
    assert text.startswith(user) and files.BLOCK_BEGIN in text and files.BLOCK_END in text
    assert tomllib.loads(text)["skills"]["config"] == [{"name": "imagegen", "enabled": False}]
    assert files.build(block_wants=[BlockWant(f, "codex", [part])]) == ([], [])
    part2 = ("built-in skills", "[skills.bundled]\nenabled = false\n")
    plan_apply(tmp_path, block_wants=[BlockWant(f, "codex", [part2])])
    assert text.count(files.BLOCK_BEGIN) == 1 and "imagegen" not in f.read_text()
    plan_apply(tmp_path)
    assert f.read_text() == user


def test_block_clash_is_conflict(tmp_path, fake_home):
    f = fake_home / "config.toml"
    f.write_text("[skills.bundled]\nenabled = true\n")
    steps, conflicts = files.build(block_wants=[BlockWant(f, "codex", [("b", "[skills.bundled]\nenabled = false\n")])])
    assert steps == [] and "clash" in conflicts[0].message


def test_block_created_file_removed_after(tmp_path, fake_home):
    f = fake_home / ".codex" / "config.toml"
    plan_apply(tmp_path, block_wants=[BlockWant(f, "codex", [("b", "[x]\ny = 1\n")])])
    assert f.is_file()
    plan_apply(tmp_path)
    assert not f.exists()


def test_block_user_text_after_block_survives(tmp_path, fake_home):
    f = fake_home / "config.toml"
    f.write_text("a = 1\n")
    plan_apply(tmp_path, block_wants=[BlockWant(f, "codex", [("b", "[x]\ny = 1\n")])])
    f.write_text(f.read_text() + "\n[later]\nz = 2\n")
    plan_apply(tmp_path)
    t = tomllib.loads(f.read_text())
    assert t == {"a": 1, "later": {"z": 2}}


# ---------------------------------------------------------------- generated files

def test_generated_files(tmp_path, fake_home):
    d = fake_home / ".claude" / "agents"
    m = "<!-- generated by nak -->"
    w = FileWant(d / "kit-reader.md", "claude", f"{m}\nbody\n", m, "role kit-reader")
    steps, conflicts, _ = plan_apply(tmp_path, file_wants=[w], managed_dirs={d: ("claude", m)})
    assert (d / "kit-reader.md").read_text() == f"{m}\nbody\n" and steps[0].summary == ["+ role kit-reader"]
    (d / "mine.md").write_text("my own agent\n")
    steps, _, _ = plan_apply(tmp_path, file_wants=[], managed_dirs={d: ("claude", m)})
    assert not (d / "kit-reader.md").exists() and (d / "mine.md").is_file()


def test_generated_file_never_overwrites_users(tmp_path, fake_home):
    d = fake_home / "agents"
    d.mkdir()
    (d / "kit-reader.md").write_text("hand written\n")
    w = FileWant(d / "kit-reader.md", "claude", "<!-- generated by nak -->\nx\n", "<!-- generated by nak -->", "role")
    steps, conflicts = files.build(file_wants=[w])
    assert steps == [] and "wasn't made by nak" in conflicts[0].message


# ---------------------------------------------------------------- lines

def test_line_added_and_removed(tmp_path, fake_home):
    f = fake_home / ".claude" / "CLAUDE.md"
    f.parent.mkdir()
    f.write_text("# my notes\nbe brief\n")
    line = "@~/kit/instructions/global.md"
    plan_apply(tmp_path, line_wants=[LineWant(f, "claude", line)])
    assert f.read_text() == f"# my notes\nbe brief\n{line}\n"
    plan_apply(tmp_path)
    assert f.read_text() == "# my notes\nbe brief\n"


def test_line_file_created_then_deleted(tmp_path, fake_home):
    f = fake_home / ".gemini" / "GEMINI.md"
    plan_apply(tmp_path, line_wants=[LineWant(f, "antigravity", "@[global](x)")])
    assert f.read_text() == "@[global](x)\n"
    plan_apply(tmp_path)
    assert not f.exists()


def test_line_already_there_by_user_kept(tmp_path, fake_home):
    f = fake_home / "CLAUDE.md"
    f.write_text("@x\n")
    plan_apply(tmp_path, line_wants=[LineWant(f, "claude", "@x")])
    assert f.read_text() == "@x\n"


# ---------------------------------------------------------------- apply / undo

def test_undo_restores_bytes_and_ownership(tmp_path, fake_home):
    f = fake_home / "s.json"
    f.write_bytes(b'{"theme":"dark"}')
    _, _, rec = plan_apply(tmp_path, json_wants=[JsonWant(f, "claude", keys={("k",): 1})])
    assert files.read_owned()
    undo_all(rec)
    assert f.read_bytes() == b'{"theme":"dark"}' and files.read_owned() == {}
    assert not files.owned_file().exists()


def test_undo_removes_created_file_and_dirs(tmp_path, fake_home):
    f = fake_home / "new" / "dir" / "s.json"
    _, _, rec = plan_apply(tmp_path, json_wants=[JsonWant(f, "claude", keys={("k",): 1})])
    undo_all(rec)
    assert not (fake_home / "new").exists()


def test_stale_and_undo_blocked(tmp_path, fake_home):
    f = fake_home / "s.json"
    f.write_text("{}")
    steps, _ = files.build(json_wants=[JsonWant(f, "claude", keys={("k",): 1})])
    f.write_text('{"other": 2}')
    assert not files.matches(steps[0])
    steps, _ = files.build(json_wants=[JsonWant(f, "claude", keys={("k",): 1})])
    rec = apply_all(steps, tmp_path)
    f.write_text('{"k": 1, "edited": true}')
    assert not files.undo_ready(rec["steps"][0])



def test_block_refused_if_it_would_change_what_users_keys_mean(tmp_path, fake_home, monkeypatch):
    """Safety net: if nak ever put a top-level key after the user's last table, the key
    would silently move into that table. The parsed result must equal user + nak."""
    f = fake_home / "config.toml"
    f.write_text("[windows]\nsandbox = \"elevated\"\n")
    monkeypatch.setattr(files, "_split_top", lambda body: ("", body))         # a broken splitter
    steps, conflicts = files.build(block_wants=[BlockWant(f, "codex", [("p", 'approval_policy = "never"\n')])])
    assert steps == [] and "without changing what your own keys mean" in conflicts[0].message

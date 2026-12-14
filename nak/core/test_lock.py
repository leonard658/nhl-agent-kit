"""skills.lock: read/write round trip, validation, content hash, and the `agents` scope."""
import json
import os

import pytest

from nak.core import lock, state


def entry(name="frontend", **kw):
    d = dict(source="github.com/acme/skills", path=f"skills/{name}", ref="a" * 40, hash="sha256:" + "0" * 64,
             owner="acme")
    d.update(kw)
    return lock.Entry(name, **d)


def test_round_trip(tmp_path):
    entries = {"b-skill": entry("b-skill", agents=["claude", "codex"], patch="patches/b-skill.patch"),
               "a-skill": entry("a-skill", track="main", source='weird "quoted" \\ path')}
    lock.write(tmp_path, entries)
    text = (tmp_path / "skills.lock").read_text(encoding="utf-8")
    assert text.index("[a-skill]") < text.index("[b-skill]")          # sorted
    assert "\r\n" not in (tmp_path / "skills.lock").read_bytes().decode()
    back = lock.read(tmp_path)
    assert {n: e.to_dict() for n, e in back.items()} == {n: e.to_dict() for n, e in entries.items()}


def test_unknown_keys_survive(tmp_path):
    (tmp_path / "skills.lock").write_text('[x]\nsource="s"\npath="p"\nref="r"\nhash="h"\nowner="o"\nnote="keep me"\n')
    e = lock.read(tmp_path)["x"]
    assert e.extra == {"note": "keep me"}
    lock.write(tmp_path, {"x": e})
    assert lock.read(tmp_path)["x"].extra == {"note": "keep me"}


def test_missing_file_is_empty(tmp_path):
    assert lock.read(tmp_path) == {}


@pytest.mark.parametrize("body,code", [
    ("[x]\nsource='s'\n", "missing"),
    ("not toml [", "bad_lock"),
    ("x = 1\n", "section"),
    ("[x]\nsource='s'\npath='p'\nref='r'\nhash='h'\nowner='o'\nagents='claude'\n", "list of agent ids"),
])
def test_bad_lock(tmp_path, body, code):
    (tmp_path / "skills.lock").write_text(body)
    with pytest.raises(lock.LockError) as e:
        lock.read(tmp_path)
    assert code in e.value.message or code == e.value.code


def make(folder, files: dict):
    for rel, data in files.items():
        p = folder / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)


def test_hash_ignores_line_endings_but_not_content(tmp_path):
    make(tmp_path / "a", {"SKILL.md": b"one\ntwo\n", "s/run.sh": b"echo hi\n", "img.bin": b"\0\r\n"})
    make(tmp_path / "b", {"SKILL.md": b"one\r\ntwo\r\n", "s/run.sh": b"echo hi\r\n", "img.bin": b"\0\r\n"})
    make(tmp_path / "c", {"SKILL.md": b"one\ntwo!\n", "s/run.sh": b"echo hi\n", "img.bin": b"\0\r\n"})
    make(tmp_path / "d", {"SKILL.md": b"one\ntwo\n", "s/run.sh": b"echo hi\n", "img.bin": b"\0\n"})   # binary kept as is
    make(tmp_path / "e", {"SKILL.md": b"one\ntwo\n", "t/run.sh": b"echo hi\n", "img.bin": b"\0\r\n"})  # renamed
    h = {k: lock.content_hash(tmp_path / k) for k in "abcde"}
    assert h["a"].startswith("sha256:") and h["a"] == h["b"]
    assert len({h["a"], h["c"], h["d"], h["e"]}) == 4


def test_hash_extra_file_changes_it(tmp_path):
    make(tmp_path / "a", {"SKILL.md": b"x"})
    before = lock.content_hash(tmp_path / "a")
    make(tmp_path / "a", {"notes/extra.txt": b""})
    assert lock.content_hash(tmp_path / "a") != before


# ---------------------------------------------------------------- scope in state

def add_vendor(repo, owner, name):
    d = repo / "vendor" / owner / name
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Vendor skill {name}.\n---\nbody\n")
    return d


def test_lock_agents_scope_limits_linking(fake_repo):
    add_vendor(fake_repo, "acme", "scoped")
    add_vendor(fake_repo, "acme", "everywhere")
    lock.write(fake_repo, {"scoped": entry("scoped", agents=["claude"]), "everywhere": entry("everywhere")})
    (fake_repo / "profiles" / "default.txt").write_text("kit-canary\nscoped\neverywhere\n")
    st = state.load()
    names = {a: [s.name for s in st.active[a]] for a in st.agents}
    assert names["claude"] == ["everywhere", "kit-canary", "scoped"]
    assert names["codex"] == names["antigravity"] == ["everywhere", "kit-canary"]
    assert st.skills["scoped"].scope == "claude" and st.skills["everywhere"].scope is None
    assert not st.errors


def test_lock_scope_naming_unknown_agent_warns(fake_repo):
    add_vendor(fake_repo, "acme", "scoped")
    lock.write(fake_repo, {"scoped": entry("scoped", agents=["claude", "nope"])})
    st = state.load()
    assert any(p.code == "unknown_agent" and "nope" in p.message for p in st.warnings)


def test_broken_lock_stops_plans(fake_repo):
    (fake_repo / "skills.lock").write_text("[x\n")
    st = state.load()
    assert [p.code for p in st.errors] == ["bad_lock"]


def test_scope_applies_only_to_vendor_skills(fake_repo):
    lock.write(fake_repo, {"kit-canary": entry("kit-canary", agents=["claude"])})   # a core skill of the same name
    st = state.load()
    assert all("kit-canary" in [s.name for s in st.active[a]] for a in st.agents)


def test_enable_for_out_of_scope_agent_refused(fake_repo, nak):
    add_vendor(fake_repo, "acme", "scoped")
    lock.write(fake_repo, {"scoped": entry("scoped", agents=["claude"])})
    code, out, _ = nak("enable", "scoped", "--agent", "codex", "--json")
    assert code == 1 and json.loads(out)["error"]["message"] == "'scoped' is only for claude"
    code, out, _ = nak("list", "--library")
    assert "scoped (claude only): Vendor skill scoped." in out.splitlines()


def test_run_with_out_of_scope_skill_refused(fake_repo, nak):
    add_vendor(fake_repo, "acme", "scoped")
    lock.write(fake_repo, {"scoped": entry("scoped", agents=["claude"])})
    code, out, _ = nak("run", "codex", "--with", "scoped", "--dry-run", "--json")
    assert code == 1 and json.loads(out)["error"]["code"] == "wrong_agent"

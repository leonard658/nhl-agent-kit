"""nak patch and nak fork, against a local git repo playing the upstream (fixtures from test_vendor)."""
import json
import subprocess

import pytest

from nak.core import lock, ops, vendor
from nak.core.test_vendor import SKILL_MD, add, git, git_identity, repo, tests_pass, up  # noqa: F401 (fixtures)

FX = ("vendor", "acme-skills", "fx")


def vdir(repo):
    return repo.joinpath(*FX)


def start(nak):
    code, out, err = nak("patch", "fx", "--json")
    assert code == 0, out + err
    return __import__("pathlib").Path(json.loads(out)["data"]["path"])


def edit(copy, old="Say FX-OK.", new="Say FX-OK, my way."):
    f = copy / "SKILL.md"
    f.write_text(f.read_text(encoding="utf-8").replace(old, new), encoding="utf-8", newline="")


def last_commit(repo):
    return git(repo, "log", "-1", "--format=%s"), git(repo, "show", "--no-renames", "--name-only", "--format=", "HEAD").splitlines()


# ---------------------------------------------------------------- patch

def test_patch_edit_save_writes_patch_lock_vendor_and_commits(repo, up, nak):
    assert add(nak, up)[0] == 0
    copy = start(nak)
    assert copy.is_dir() and (copy / "SKILL.md").is_file()
    edit(copy)
    (copy / "notes.md").write_text("my notes\n", newline="")
    (copy / "tests.yaml").unlink()
    code, out, err = nak("patch", "fx", "--save", "--yes")
    assert code == 0, out + err
    assert "+Say FX-OK, my way." in out and "--- audit" in out
    v = vdir(repo)
    assert "Say FX-OK, my way." in (v / "SKILL.md").read_text()
    assert (v / "notes.md").is_file() and not (v / "tests.yaml").exists()
    e = lock.read(repo)["fx"]
    assert e.patch == "patches/fx.patch" and e.hash == lock.content_hash(v) and e.ref == up.sha
    assert (repo / "patches" / "fx.patch").is_file()
    msg, files = last_commit(repo)
    assert msg == "patches: update fx.patch"
    assert sorted(files) == ["patches/fx.patch", "skills.lock", "vendor/acme-skills/fx/SKILL.md",
                             "vendor/acme-skills/fx/notes.md", "vendor/acme-skills/fx/tests.yaml"]
    assert not copy.exists()                                                     # the copy is done with
    assert nak("audit", "--vendor")[0] == 0                                     # vendor matches its lock


def test_patch_is_against_upstream_and_survives_update(repo, up, nak, tests_pass):
    assert add(nak, up)[0] == 0
    edit(start(nak))
    assert nak("patch", "fx", "--save", "--yes")[0] == 0
    copy = start(nak)                                                            # a second round adds to it
    assert "my way" in (copy / "SKILL.md").read_text()
    (copy / "extra.md").write_text("second edit\n", newline="")
    assert nak("patch", "fx", "--save", "--yes")[0] == 0
    text = (repo / "patches" / "fx.patch").read_text()
    assert "-Say FX-OK." in text and "+Say FX-OK, my way." in text and "second edit" in text   # whole change
    up.write("skills/fx/upstream-new.md", "new upstream file\n").commit("upstream moved")
    code, out, err = nak("update", "fx", "--yes")
    assert code == 0, out + err
    v = vdir(repo)
    assert "my way" in (v / "SKILL.md").read_text() and (v / "extra.md").is_file()
    assert (v / "upstream-new.md").is_file()


def test_patch_remove_goes_back_to_upstream(repo, up, nak):
    assert add(nak, up)[0] == 0
    edit(start(nak))
    assert nak("patch", "fx", "--save", "--yes")[0] == 0
    code, out, err = nak("patch", "fx", "--remove", "--yes")
    assert code == 0, out + err
    assert (vdir(repo) / "SKILL.md").read_text() == SKILL_MD.format(name="fx", body="Say FX-OK.\n")
    assert lock.read(repo)["fx"].patch is None and not (repo / "patches" / "fx.patch").exists()
    assert last_commit(repo)[0] == "patches: remove fx.patch"
    assert nak("audit", "--vendor")[0] == 0


def test_patch_no_changes_commits_nothing(repo, up, nak):
    assert add(nak, up)[0] == 0
    start(nak)
    head = git(repo, "rev-parse", "HEAD")
    code, out, _ = nak("patch", "fx", "--save", "--yes")
    assert code == 0 and "No changes" in out and git(repo, "rev-parse", "HEAD") == head
    assert nak("patch", "fx", "--remove", "--yes")[1].startswith("No changes")


def test_patch_discard(repo, up, nak):
    assert add(nak, up)[0] == 0
    copy = start(nak)
    edit(copy)
    assert nak("patch", "fx", "--discard")[0] == 0 and not copy.exists()
    assert json.loads(nak("patch", "fx", "--save", "--yes", "--json")[1])["error"]["code"] == "not_editing"


def test_patch_start_twice_refused(repo, up, nak):
    assert add(nak, up)[0] == 0
    start(nak)
    assert json.loads(nak("patch", "fx", "--json")[1])["error"]["code"] == "editing"


def test_patch_stale_after_update(repo, up, nak, tests_pass):
    assert add(nak, up)[0] == 0
    edit(start(nak))
    up.skill(body="Say FX-OK.\nv2 line\n").commit("v2")
    assert nak("update", "fx", "--yes")[0] == 0
    code, out, _ = nak("patch", "fx", "--save", "--yes", "--json")
    assert json.loads(out)["error"]["code"] == "stale"


def test_patch_hidden_unicode_blocked(repo, up, nak):
    assert add(nak, up)[0] == 0
    edit(start(nak), new="Say FX-OK.\u200b")
    head = git(repo, "rev-parse", "HEAD")
    code, out, _ = nak("patch", "fx", "--save", "--yes", "--json")
    assert json.loads(out)["error"]["code"] == "audit_blocked" and git(repo, "rev-parse", "HEAD") == head


def test_patch_cannot_rename(repo, up, nak):
    assert add(nak, up)[0] == 0
    edit(start(nak), old="name: fx", new="name: fy")
    assert json.loads(nak("patch", "fx", "--save", "--yes", "--json")[1])["error"]["code"] == "renamed"


def test_patch_needs_yes(repo, up, nak):
    assert add(nak, up)[0] == 0
    edit(start(nak))
    code, out, err = nak("patch", "fx", "--save")
    assert code == 1 and "--yes" in err and not (repo / "patches" / "fx.patch").exists()


def test_patch_turns_hand_edits_into_a_patch(repo, up, nak):
    assert add(nak, up)[0] == 0
    edit(vdir(repo))                                                             # the old way: edited in vendor/
    assert nak("audit", "--vendor")[0] == 1
    code, out, _ = nak("patch", "fx")
    assert "edited by hand" in out
    assert nak("patch", "fx", "--save", "--yes")[0] == 0
    assert nak("audit", "--vendor")[0] == 0 and lock.read(repo)["fx"].patch == "patches/fx.patch"


def test_patch_works_offline_from_the_cached_mirror(repo, up, nak, monkeypatch):
    assert add(nak, up)[0] == 0
    edit(start(nak))

    def no_network(src):
        raise AssertionError("fetched although the mirror has the commit")
    monkeypatch.setattr(vendor, "fetch", no_network)
    assert nak("patch", "fx", "--save", "--yes")[0] == 0


def test_patch_refuses_own_skills(repo, nak):
    assert json.loads(nak("patch", "kit-canary", "--json")[1])["error"]["code"] == "not_vendor"


def test_patch_file_applies_with_git(repo, up, nak, tmp_path):
    assert add(nak, up)[0] == 0
    copy = start(nak)
    edit(copy)
    (copy / "bin.dat").write_bytes(b"\0\1\2binary")
    assert nak("patch", "fx", "--save", "--yes")[0] == 0
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    (fresh / "SKILL.md").write_text(SKILL_MD.format(name="fx", body="Say FX-OK.\n"), newline="")
    (fresh / "tests.yaml").write_text("should_trigger: [\"do the fx check\"]\n", newline="")
    r = subprocess.run(["git", "apply", "-p1", str(repo / "patches" / "fx.patch")], cwd=fresh, capture_output=True,
                       text=True)
    assert r.returncode == 0, r.stderr
    assert lock.content_hash(fresh) == lock.content_hash(vdir(repo))


# ---------------------------------------------------------------- fork

def test_fork_moves_to_core_and_drops_lock_and_patch(repo, up, nak):
    assert add(nak, up)[0] == 0
    edit(start(nak))
    assert nak("patch", "fx", "--save", "--yes")[0] == 0
    ops.set_in_profile("fx", True)
    code, out, err = nak("fork", "fx", "--yes")
    assert code == 0, out + err
    assert "patch is already in the files" in out
    assert "my way" in (repo / "core" / "fx" / "SKILL.md").read_text()
    assert not vdir(repo).exists() and not (repo / "vendor" / "acme-skills").exists()
    assert "fx" not in lock.read(repo) and not (repo / "patches" / "fx.patch").exists()
    msg, files = last_commit(repo)
    assert msg == f"core: fork fx from {up.dir.as_posix()} at {up.sha[:12]} (was vendor/acme-skills/fx)"
    assert "core/fx/SKILL.md" in files and "vendor/acme-skills/fx/SKILL.md" in files and "skills.lock" in files
    row = next(r for r in json.loads(nak("list", "--json")[1])["data"]["skills"] if r["name"] == "fx")
    assert row["source"] == "core" and row["status"] != "library"                # still enabled under its name
    assert json.loads(nak("update", "fx", "--json")[1])["error"]["code"] == "not_vendor"


def test_fork_single_agent_scope_goes_to_agents_folder(repo, up, nak):
    assert add(nak, up, "--agents", "claude")[0] == 0
    assert nak("fork", "fx", "--yes")[0] == 0
    assert (repo / "agents" / "claude" / "fx" / "SKILL.md").is_file()


def test_fork_refusals(two_agents, repo, up, nak):
    assert json.loads(nak("fork", "kit-canary", "--json")[1])["error"]["code"] == "not_vendor"
    assert add(nak, up, "--agents", "claude,other")[0] == 0
    assert json.loads(nak("fork", "fx", "--yes", "--json")[1])["error"]["code"] == "fork_scoped"


def test_fork_needs_yes_and_notes_missing_tests(repo, up, nak):
    git(up.dir, "rm", "-q", "skills/fx/tests.yaml")
    up.commit("no tests")
    assert add(nak, up)[0] == 0
    code, out, err = nak("fork", "fx")
    assert code == 1 and "--yes" in err and "no tests.yaml" in out and vdir(repo).is_dir()


def test_fork_refuses_if_changed_since_check(repo, up, nak):
    assert add(nak, up)[0] == 0
    check = ops.fork_check("fx")
    edit(vdir(repo))
    with pytest.raises(vendor.VendorError) as e:
        ops.fork(check)
    assert e.value.code == "stale" and vdir(repo).is_dir() and not (repo / "core" / "fx").exists()


def test_fork_into_a_group(repo, up, nak):
    assert add(nak, up)[0] == 0
    code, out, err = nak("fork", "fx", "--group", "kit-cat", "--yes")
    assert code == 0, out + err
    assert (repo / "core" / "kit-cat" / "fx" / "SKILL.md").is_file()
    assert json.loads(nak("show", "fx", "--json")[1])["data"]["group"] == "kit-cat"

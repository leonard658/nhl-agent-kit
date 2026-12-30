import json
import os
import shutil
import sys
import time

import pytest

from nak.core import plan, state
from nak.core.plan import PlanError, read_entry, tree_hash

AVAILABLE = ["copy"] + [k for k in plan.LINK_KINDS if plan._probe(k)]


@pytest.fixture(params=AVAILABLE)
def mode(request):
    return request.param


@pytest.fixture
def link_kind():
    kinds = [k for k in AVAILABLE if k != "copy"]
    if not kinds:
        pytest.skip("no link kind works on this machine")
    return kinds[0]


def load():
    return state.load()


def build(mode="copy"):
    return plan.build(load(), mode)


def snapshot(*roots):
    """Everything under roots: path -> (kind, link target or content hash)."""
    out = {}
    for root in roots:
        for dirpath, dirs, files in os.walk(root):
            for n in dirs + files:
                p = os.path.join(dirpath, n)
                if os.path.islink(p) or os.path.isjunction(p):
                    out[p] = ("link", os.readlink(p))
                elif os.path.isfile(p):
                    out[p] = ("file", open(p, "rb").read())
                else:
                    out[p] = ("dir", None)
            dirs[:] = [d for d in dirs if not (os.path.islink(os.path.join(dirpath, d))
                                               or os.path.isjunction(os.path.join(dirpath, d)))]
    return out


def agent_side(home):
    """snapshot of the home without nak's own records (~/.local/state/nak and its parents)."""
    ours = str(home / ".local")
    return {k: v for k, v in snapshot(home).items() if not k.startswith(ours)}


AGENTS = ("claude", "codex", "antigravity")
NO_JUNCTIONS = {"antigravity"}          # targets.toml junctions = false


def expected_kind(agent, mode):
    return "copy" if mode == "junction" and agent in NO_JUNCTIONS else mode


def skill_dirs(home):
    return {"claude": home / ".claude" / "skills", "codex": home / ".agents" / "skills",
            "antigravity": home / ".gemini" / "config" / "skills"}


def add_skill(repo, rel, desc="Does a thing."):
    d = repo / rel
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(f"---\nname: {d.name}\ndescription: {desc}\n---\nBody.\n")
    return d


def write_default(repo, *lines):
    (repo / "profiles" / "default.txt").write_text("".join(l + "\n" for l in lines))


def make_foreign_link(kind, target, link):
    link.parent.mkdir(parents=True, exist_ok=True)
    plan._make_link(kind, target, link)


# ---------------------------------------------------------------- building

def test_build_on_an_empty_home_creates_one_entry_per_agent_folder(fake_repo, fake_home, mode):
    p = build(mode)
    assert p.mode == mode
    assert [(s.action, s.name, s.path) for s in p.steps] == sorted(
        [("create", "kit-canary", d / "kit-canary") for d in skill_dirs(fake_home.resolve()).values()],
        key=lambda t: str(t[2].parent))
    assert p.conflicts == [] and p.unchanged == [] and p.errors == []


def test_build_writes_nothing(fake_repo, fake_home, mode):
    before = snapshot(fake_repo, fake_home)
    build(mode)
    assert snapshot(fake_repo, fake_home) == before
    assert not plan.state_dir().exists()


def test_plan_is_json_serialisable(fake_repo, fake_home):
    json.dumps(build().to_dict())


def test_bad_mode():
    with pytest.raises(PlanError) as e:
        plan.resolve_mode("hardlink")
    assert e.value.code == "bad_mode"


def test_auto_mode_picks_a_working_kind():
    assert plan.resolve_mode("auto") in AVAILABLE


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX only")
def test_junction_unavailable_off_windows():
    with pytest.raises(PlanError):
        plan.resolve_mode("junction")


# ---------------------------------------------------------------- apply / undo round trip

def test_apply_then_plan_is_clean_then_undo_restores_the_home(fake_repo, fake_home, mode):
    before = agent_side(fake_home)
    rec = plan.apply(build(mode))
    assert rec["status"] == "applied"

    src = fake_repo.resolve() / "core" / "kit-canary"
    for agent, d in skill_dirs(fake_home.resolve()).items():
        e = read_entry(d / "kit-canary", fake_repo)
        assert e.kind == expected_kind(agent, mode) and e.owned
        assert plan._same(e.target, src)
        assert (d / "kit-canary" / "SKILL.md").read_text() == (src / "SKILL.md").read_text()

    again = build(mode)
    assert again.steps == []
    assert len(again.unchanged) == 3

    plan.undo()
    assert agent_side(fake_home) == before
    assert plan.history()[0]["status"] == "undone"


def test_undo_with_nothing_applied(fake_repo, fake_home):
    with pytest.raises(PlanError) as e:
        plan.undo()
    assert e.value.code == "nothing_to_undo"


def test_undo_is_a_stack(fake_repo, fake_home, mode):
    plan.apply(build(mode))                                   # 1: canary everywhere
    write_default(fake_repo)
    plan.apply(build(mode))                                   # 2: removed everywhere
    codex = skill_dirs(fake_home)["codex"] / "kit-canary"
    assert not os.path.lexists(codex)
    plan.undo()                                               # undo 2
    assert read_entry(codex, fake_repo).owned
    plan.undo()                                               # undo 1
    assert all(not os.path.lexists(d / "kit-canary") for d in skill_dirs(fake_home).values())
    with pytest.raises(PlanError):
        plan.undo()


def test_nothing_to_do_writes_no_journal(fake_repo, fake_home):
    plan.apply(build())
    rec = plan.apply(build())
    assert rec["status"] == "nothing"
    assert len(plan.history()) == 1


def test_removing_a_link_never_touches_the_repo(fake_repo, fake_home, mode):
    src = fake_repo / "core" / "kit-canary"
    before = tree_hash(src), sorted(os.listdir(src))
    plan.apply(build(mode))
    write_default(fake_repo)
    p = build(mode)
    assert [s.action for s in p.steps] == ["remove"] * 3
    plan.apply(p)
    plan.undo()
    plan.undo()
    assert (tree_hash(src), sorted(os.listdir(src))) == before


def test_agent_only_skill_lands_only_in_its_folder(fake_repo, fake_home, mode):
    add_skill(fake_repo, "agents/claude/cc-only")
    (fake_repo / "profiles" / "default.txt").write_text("kit-canary\ncc-only\n")
    plan.apply(build(mode))
    dirs = skill_dirs(fake_home)
    assert os.path.lexists(dirs["claude"] / "cc-only")
    assert not os.path.lexists(dirs["codex"] / "cc-only")
    assert not os.path.lexists(dirs["antigravity"] / "cc-only")


# ---------------------------------------------------------------- never touching what isn't ours

def test_foreign_folder_is_a_conflict_and_left_alone(fake_repo, fake_home, mode):
    theirs = skill_dirs(fake_home)["claude"] / "kit-canary"
    theirs.mkdir(parents=True)
    (theirs / "SKILL.md").write_text("their own skill")
    p = build(mode)
    assert [(s.action, s.path) for s in p.conflicts] == [("conflict", theirs)]
    assert len(p.changes) == 2
    rec = plan.apply(p)
    assert len(rec["skipped"]) == 1
    assert (theirs / "SKILL.md").read_text() == "their own skill"


def test_unrelated_entries_are_never_removed(fake_repo, fake_home, mode, tmp_path):
    claude = skill_dirs(fake_home)["claude"]
    (claude / "synced" / "account-skill").mkdir(parents=True)          # Claude Code's own sync
    (claude / "synced" / "account-skill" / "SKILL.md").write_text("x")
    (claude / "my-own").mkdir()
    (claude / "my-own" / "SKILL.md").write_text("y")
    elsewhere = tmp_path / "elsewhere" / "skill"
    elsewhere.mkdir(parents=True)
    kinds = [k for k in AVAILABLE if k != "copy"]
    if kinds:
        make_foreign_link(kinds[0], elsewhere, claude / "linked-elsewhere")
    fake_copy = claude / "fake-copy"                                   # marker, but source outside the repo
    fake_copy.mkdir()
    (fake_copy / plan.MARKER).write_text(json.dumps({"source": str(elsewhere), "hash": "x"}))
    before = snapshot(claude)

    plan.apply(build(mode))
    write_default(fake_repo)
    p = build(mode)
    assert {s.name for s in p.steps} == {"kit-canary"}
    plan.apply(p)
    assert snapshot(claude) == before


def test_link_into_another_folder_is_a_conflict(fake_repo, fake_home, link_kind, tmp_path):
    other = tmp_path / "other-repo" / "kit-canary"
    other.mkdir(parents=True)
    make_foreign_link(link_kind, other, skill_dirs(fake_home)["codex"] / "kit-canary")
    p = build(link_kind)
    assert [s.agents for s in p.conflicts] == [("codex",)]
    assert "outside this repo" in p.conflicts[0].reason


def test_remove_link_refuses_real_folders(tmp_path):
    (tmp_path / "real").mkdir()
    with pytest.raises(PlanError):
        plan._remove_link(tmp_path / "real")
    assert (tmp_path / "real").is_dir()


# ---------------------------------------------------------------- updates

def test_copy_is_refreshed_when_the_skill_changes_and_undo_brings_back_the_old_copy(fake_repo, fake_home):
    plan.apply(build("copy"))
    md = fake_repo / "core" / "kit-canary" / "SKILL.md"
    old = md.read_text()
    md.write_text(old + "\nedited\n")
    p = build("copy")
    assert [(s.action, s.reason) for s in p.steps] == [("update", "the skill changed since it was copied")] * 3
    plan.apply(p)
    installed = skill_dirs(fake_home)["claude"] / "kit-canary" / "SKILL.md"
    assert installed.read_text().endswith("edited\n")
    assert build("copy").steps == []
    plan.undo()
    assert installed.read_text() == old


def test_switching_from_copy_to_link(fake_repo, fake_home, link_kind):
    plan.apply(build("copy"))
    p = build(link_kind)
    assert [s.action for s in p.steps] == ["update"] * sum(expected_kind(a, link_kind) != "copy" for a in AGENTS)
    plan.apply(p)
    assert read_entry(skill_dirs(fake_home)["claude"] / "kit-canary", fake_repo).kind == link_kind
    plan.undo()
    assert read_entry(skill_dirs(fake_home)["claude"] / "kit-canary", fake_repo).kind == "copy"


def test_link_to_an_old_location_is_updated(fake_repo, fake_home, link_kind):
    plan.apply(build(link_kind))
    shutil.move(fake_repo / "core" / "kit-canary", fake_repo / "vendor" / "someone" / "kit-canary")
    p = build(link_kind)
    assert [s.action for s in p.steps] == ["update"] * 3
    plan.apply(p)
    e = read_entry(skill_dirs(fake_home)["claude"] / "kit-canary", fake_repo)
    assert plan._same(e.target, fake_repo / "vendor" / "someone" / "kit-canary")


def test_dangling_owned_link_is_removed(fake_repo, fake_home, link_kind):
    add_skill(fake_repo, "core/gone")
    (fake_repo / "profiles" / "default.txt").write_text("kit-canary\ngone\n")
    plan.apply(build(link_kind))
    shutil.rmtree(fake_repo / "core" / "gone")
    (fake_repo / "profiles" / "default.txt").write_text("kit-canary\n")
    p = build(link_kind)
    assert [(s.action, s.name) for s in p.steps] == [("remove", "gone")] * 3
    plan.apply(p)
    assert not os.path.lexists(skill_dirs(fake_home)["claude"] / "gone")


# ---------------------------------------------------------------- per-agent junction opt-out

@pytest.mark.skipif(sys.platform != "win32", reason="junctions exist only on Windows")
def test_agent_that_skips_junctions_gets_a_copy(fake_repo, fake_home):
    p = build("junction")
    kinds = {s.agents: s.kind for s in p.steps}
    assert kinds == {("claude",): "junction", ("codex",): "junction", ("antigravity",): "copy"}
    assert all(s.source in p.hashes for s in p.steps if s.kind == "copy")
    plan.apply(p)
    assert build("junction").steps == []                      # stable: no flip-flopping


@pytest.mark.parametrize("mode_", ["copy", "symlink"])
def test_junction_opt_out_only_affects_junction_mode(fake_repo, fake_home, mode_):
    st = load()
    assert plan.folder_mode(st, ("antigravity",), mode_) == mode_
    assert plan.folder_mode(st, ("claude", "antigravity"), "junction") == "copy"   # shared folder: strictest wins
    assert plan.folder_mode(st, ("claude",), "junction") == "junction"


@pytest.mark.skipif(sys.platform != "win32", reason="junctions exist only on Windows")
def test_junctions_default_to_allowed(fake_repo, fake_home):
    t = (fake_repo / "targets.toml").read_text()
    (fake_repo / "targets.toml").write_text(t.replace("junctions    = false", "junctions    = true"))
    assert {s.kind for s in build("junction").steps} == {"junction"}
    kept = [l for l in t.splitlines() if not l.startswith("junctions")]
    (fake_repo / "targets.toml").write_text(chr(10).join(kept))
    assert {s.kind for s in build("junction").steps} == {"junction"}


# ---------------------------------------------------------------- shared folders

@pytest.mark.parametrize("only", ["codex", "antigravity"])
def test_agents_sharing_a_folder_get_one_entry(fake_repo, fake_home, mode, only):
    from nak.core import lock
    from nak.core.test_lock import add_vendor, entry
    t = (fake_repo / "targets.toml").read_text()
    t = t.replace('skills       = "~/.gemini/config/skills"', 'skills       = "~/.agents/skills"')
    (fake_repo / "targets.toml").write_text(t)
    add_vendor(fake_repo, "acme", "scoped")
    lock.write(fake_repo, {"scoped": entry("scoped", agents=[only])})     # only one of the two wants it
    write_default(fake_repo, "scoped")
    p = build(mode)
    shared = [s for s in p.steps if s.folder == skill_dirs(fake_home.resolve())["codex"]]
    assert [(s.action, s.agents) for s in shared] == [("create", ("codex", "antigravity"))]


# ---------------------------------------------------------------- dropped agents (--prune)

def drop_agent(repo, agent):
    import tomllib
    t = (repo / "targets.toml").read_text()
    start = t.index(f"[{agent}]")
    nxt = t.find("\n[", start + 1)
    (repo / "targets.toml").write_text(t[:start] + (t[nxt + 1:] if nxt != -1 else ""))
    assert agent not in tomllib.loads((repo / "targets.toml").read_text())


def test_dropped_agent_leaves_orphans_until_prune(fake_repo, fake_home, mode):
    plan.apply(build(mode))
    gemini = skill_dirs(fake_home)["antigravity"]
    (gemini / "their-own").mkdir()
    drop_agent(fake_repo, "antigravity")

    p = build(mode)
    assert p.steps == []
    assert [(f, n) for f, n in p.orphans] == [(gemini, ["kit-canary"])]

    p = plan.build(load(), mode, prune=True)
    assert [(s.action, s.path, s.agents) for s in p.steps] == [("remove", gemini / "kit-canary", ())]
    assert p.orphans == []
    plan.apply(p)
    assert not os.path.lexists(gemini / "kit-canary")
    assert (gemini / "their-own").is_dir()                     # never touched
    plan.undo()
    assert read_entry(gemini / "kit-canary", fake_repo).owned


def test_folders_are_remembered_only_on_apply(fake_repo, fake_home):
    build()
    assert plan.known_folders() == set()
    plan.apply(build())
    assert plan.known_folders() == set(skill_dirs(fake_home.resolve()).values())


# ---------------------------------------------------------------- safety rails

def test_apply_refuses_when_state_has_errors(fake_repo, fake_home):
    (fake_repo / "profiles" / "default.txt").write_text("kit-canary\ntypo\n")
    p = build()
    with pytest.raises(PlanError) as e:
        plan.apply(p)
    assert e.value.code == "state_errors"
    assert not (fake_home / ".claude").exists()


def test_apply_refuses_a_stale_plan(fake_repo, fake_home):
    p = build()
    (skill_dirs(fake_home)["codex"] / "kit-canary").mkdir(parents=True)
    before = agent_side(fake_home)
    with pytest.raises(PlanError) as e:
        plan.apply(p)
    assert e.value.code == "stale_plan"
    assert agent_side(fake_home) == before
    assert plan.history() == []


def test_undo_refuses_if_something_changed_after_apply(fake_repo, fake_home):
    plan.apply(build())
    installed = skill_dirs(fake_home)["claude"] / "kit-canary"
    shutil.rmtree(installed)
    installed.mkdir()
    (installed / "SKILL.md").write_text("user replaced it")
    before = snapshot(fake_home)
    with pytest.raises(PlanError) as e:
        plan.undo()
    assert e.value.code == "undo_blocked"
    assert snapshot(fake_home) == before


def test_partial_apply_is_journaled_and_undoable(fake_repo, fake_home, monkeypatch, mode):
    real = plan._create
    calls = []

    def flaky(*a):
        calls.append(a)
        if len(calls) == 2:
            raise OSError("disk full")
        real(*a)

    monkeypatch.setattr(plan, "_create", flaky)
    with pytest.raises(PlanError) as e:
        plan.apply(build(mode))
    assert e.value.code == "apply_failed" and "nak undo" in e.value.message
    rec = plan.history()[0]
    assert rec["status"] == "partial"
    monkeypatch.setattr(plan, "_create", real)
    plan.undo()
    assert all(not os.path.exists(d) for d in skill_dirs(fake_home).values())


def test_unreadable_journals_are_skipped(fake_repo, fake_home):
    plan.apply(build())
    (plan.journal_dir() / "junk.json").write_text("not json")
    (plan.journal_dir() / "empty.json").write_text("{}")
    assert len(plan.history()) == 1
    plan.undo()


def test_journal_on_disk_is_current_before_each_write(fake_repo, fake_home, monkeypatch):
    # If nak is killed mid-apply, the journal on disk must already list what was done.
    real = plan._create
    seen = []

    def spy(*a):
        on_disk = json.loads((plan.journal_dir() / f"{plan.history()[0]['id']}.json").read_text())
        seen.append(len([s for s in on_disk["steps"] if s["op"] == "create"]))
        real(*a)

    monkeypatch.setattr(plan, "_create", spy)
    plan.apply(build())
    assert seen == [0, 1, 2]


def test_apply_prunes_old_records(fake_repo, fake_home):
    old = "20000101T000000000000Z"
    plan.backup_dir().mkdir(parents=True)
    (plan.backup_dir() / old).mkdir()
    plan.apply(build())
    assert not (plan.backup_dir() / old).exists()


def test_only_one_writer_at_a_time(fake_repo, fake_home):
    p = build()
    with plan.lock():
        with pytest.raises(PlanError) as e:
            plan.apply(p)
        assert e.value.code == "locked"
    plan.apply(p)                                             # released afterwards


def test_old_journals_and_backups_are_pruned(fake_repo, fake_home):
    plan.apply(build())
    old = "20000101T000000000000Z"
    (plan.journal_dir() / f"{old}.json").write_text(json.dumps({"id": old, "status": "applied", "steps": []}))
    (plan.backup_dir() / old).mkdir(parents=True)
    keep = plan.history()[0]["id"]
    plan._prune()
    assert not (plan.journal_dir() / f"{old}.json").exists()
    assert not (plan.backup_dir() / old).exists()
    assert (plan.journal_dir() / f"{keep}.json").exists()
    plan._prune(now=time.time() + 31 * 86400)
    assert not (plan.journal_dir() / f"{keep}.json").exists()

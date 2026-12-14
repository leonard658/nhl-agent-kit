"""nak run: per-session skill sets (nak/core/session.py, ops.run, cmd_run), in a fake home.

No agent is started: ops.run's subprocess call is replaced. The live proof is
nak/test_live_run.py.
"""
import json
import os
import subprocess
import time
from pathlib import Path

import pytest

from nak.core import ops, session
from nak.core import plan as planmod
from nak.core.errors import CoreError


def add_skill(repo, rel):
    d = repo / rel
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(f"---\nname: {d.name}\ndescription: {d.name} fixture.\n---\nBody.\n")
    return d


def add_profile(repo, name, *skills):
    (repo / "profiles" / f"{name}.txt").write_text("".join(s + "\n" for s in skills))


@pytest.fixture
def world(fake_repo, fake_home):
    """help + kit-canary linked everywhere (default profile); lib-skill in the library.
    Profiles: narrow (help: remove only), swap (lib-skill: add + remove), same (= default)."""
    add_skill(fake_repo, "core/help")
    add_skill(fake_repo, "core/lib-skill")
    add_profile(fake_repo, "default", "help", "kit-canary")
    add_profile(fake_repo, "narrow", "help")
    add_profile(fake_repo, "swap", "lib-skill")
    add_profile(fake_repo, "same", "kit-canary", "help")
    ops.apply(ops.make_plan()[1])
    return fake_repo


def runs(home, agent=None):
    base = home / ".local" / "state" / "nak" / "run"
    return base / agent if agent else base


# ---------------------------------------------------------------- what the session gets

def test_claude_swap_adds_and_hides(world, fake_home):
    d = ops.run("claude", "swap", dry_run=True)
    folder = Path(d["session_dir"])
    assert folder.parent == runs(fake_home, "claude") and len(folder.name) == 16
    assert (d["add"], d["remove"], d["keep"]) == (["lib-skill"], ["help", "kit-canary"], [])
    assert d["flags"] == ["--add-dir", str(folder), "--settings", str(folder / "settings.json")]
    assert d["settings"] == {"skillOverrides": {"help": "off", "kit-canary": "off"}}
    assert d["command"] == ["claude", *d["flags"]]


def test_claude_narrow_only_hides(world, fake_home):
    d = ops.run("claude", "narrow", dry_run=True)
    folder = Path(d["session_dir"])
    assert (d["add"], d["remove"], d["keep"]) == ([], ["kit-canary"], ["help"])
    assert d["flags"] == ["--settings", str(folder / "settings.json")]


def test_codex_narrow_hides_with_config_flag(world):
    d = ops.run("codex", "narrow", dry_run=True)
    assert d["flags"] == ["-c", 'skills.config=[{name="kit-canary",enabled=false}]']
    assert d["session_dir"] is None


def test_codex_hides_several(world, fake_repo):
    add_profile(fake_repo, "none")
    d = ops.run("codex", "none", dry_run=True)
    assert d["flags"] == ["-c", 'skills.config=[{name="help",enabled=false},{name="kit-canary",enabled=false}]']


@pytest.mark.parametrize("agent,profile,word", [("codex", "swap", "add"), ("antigravity", "swap", "add"),
                                                ("antigravity", "narrow", "hide")])
def test_unsupported_sessions_refuse(world, fake_home, agent, profile, word):
    with pytest.raises(CoreError) as e:
        ops.run(agent, profile, dry_run=True)
    assert e.value.code == "session_unsupported"
    assert f"can't {word} skills for one session" in e.value.message
    assert f"nak profile {profile}" in e.value.message           # points at the global switch
    assert not runs(fake_home).exists()


def test_unsupported_for_the_current_profile_says_apply(fake_repo, fake_home):
    add_skill(fake_repo, "core/help")
    add_profile(fake_repo, "default", "help", "kit-canary")       # nothing applied yet
    with pytest.raises(CoreError) as e:
        ops.run("codex", dry_run=True)
    assert "nak plan / nak apply" in e.value.message


@pytest.mark.parametrize("agent", ["claude", "codex", "antigravity"])
def test_same_set_needs_no_flags(world, agent):
    for profile in (None, "same"):
        d = ops.run(agent, profile, dry_run=True)
        assert (d["add"], d["remove"], d["flags"]) == ([], [], [])
        assert d["keep"] == ["help", "kit-canary"]


def test_enabled_file_applies_to_the_session_profile(world, fake_home):
    (fake_home / ".config" / "nak").mkdir(parents=True)
    (fake_home / ".config" / "nak" / "enabled").write_text("-kit-canary claude\n")
    d = ops.run("claude", "same", dry_run=True)
    assert d["remove"] == ["kit-canary"]


def test_agent_only_skill_is_added_only_for_its_agent(world, fake_repo):
    add_skill(fake_repo, "agents/claude/cc-only")
    add_profile(fake_repo, "cc", "help", "kit-canary", "cc-only")
    assert ops.run("claude", "cc", dry_run=True)["add"] == ["cc-only"]
    assert ops.run("codex", "cc", dry_run=True)["add"] == []


def test_something_else_with_the_same_name_is_not_added(fake_repo, fake_home):
    add_skill(fake_repo, "core/lib-skill")
    add_profile(fake_repo, "swap", "lib-skill")
    mine = fake_home / ".claude" / "skills" / "lib-skill"
    mine.mkdir(parents=True)
    (mine / "SKILL.md").write_text("my own\n")
    d = ops.run("claude", "swap", dry_run=True)
    assert d["add"] == [] and "lib-skill" in d["warnings"][0]


def test_only_nak_links_count_as_linked(world, fake_home):
    """A hand-made skill in the folder is never hidden, even if the profile lacks it."""
    mine = fake_home / ".claude" / "skills" / "my-own"
    mine.mkdir()
    (mine / "SKILL.md").write_text("x\n")
    assert "my-own" not in ops.run("claude", "narrow", dry_run=True)["remove"]


@pytest.mark.parametrize("agent,profile,code", [("nope", None, "unknown_agent"), ("claude", "nope", "unknown_profile"),
                                                ("claude", "../default", "bad_profile_name")])
def test_bad_input(world, agent, profile, code):
    with pytest.raises(CoreError) as e:
        ops.run(agent, profile, dry_run=True)
    assert e.value.code == code


def test_profile_with_errors_is_refused(world, fake_repo):
    add_profile(fake_repo, "broken", "no-such-skill")
    with pytest.raises(CoreError) as e:
        ops.run("claude", "broken", dry_run=True)
    assert e.value.code == "profile_errors"


# ---------------------------------------------------------------- the session folder

@pytest.fixture
def launched(monkeypatch):
    calls = []

    def fake_run(cmd, *a, **k):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 7)
    monkeypatch.setattr(ops.subprocess, "run", fake_run)
    monkeypatch.setattr(session.shutil, "which", lambda name: f"/bin/{name}")
    return calls


def test_run_writes_session_folder_then_starts_agent(world, fake_home, launched):
    d = ops.run("claude", "swap", ["-p", "hi"])
    folder = Path(d["session_dir"])
    assert launched == [["/bin/claude", *d["flags"], "-p", "hi"]]
    assert d["exit_code"] == 7
    link = folder / ".claude" / "skills" / "lib-skill"
    e = planmod.read_entry(link, world.resolve())
    assert e.owned and (link / "SKILL.md").read_text().startswith("---\nname: lib-skill")
    assert json.loads((folder / "settings.json").read_text()) == {"skillOverrides": {"help": "off", "kit-canary": "off"}}
    assert sorted(p.name for p in (folder / ".claude" / "skills").iterdir()) == ["lib-skill"]
    assert json.loads((folder / "skills.json").read_text()) == {"agent": "claude", "add": ["lib-skill"],
                                                               "remove": ["help", "kit-canary"]}


def test_agent_folders_are_never_touched(world, fake_home, launched):
    def snap():
        return sorted(str(p) for f in (".claude/skills", ".agents/skills", ".gemini/config/skills")
                      for p in (fake_home / f).rglob("*"))
    before = snap()
    ops.run("claude", "swap")
    ops.run("codex", "narrow")
    assert snap() == before


def skills_in(folder):
    return sorted(p.name for p in (folder / ".claude" / "skills").iterdir())


def test_editing_a_profile_gives_a_new_folder_and_leaves_the_old_one(world, fake_repo, launched):
    """A running session keeps its folder: a changed skill set never reuses it."""
    old = Path(ops.run("claude", "swap")["session_dir"])
    add_skill(fake_repo, "core/other-skill")
    add_profile(fake_repo, "swap", "other-skill", "help", "kit-canary")      # edited mid-session
    new = Path(ops.run("claude", "swap")["session_dir"])
    assert new != old
    assert skills_in(new) == ["other-skill"] and not (new / "settings.json").exists()
    assert skills_in(old) == ["lib-skill"] and (old / "settings.json").is_file()
    assert os.path.isdir(fake_repo / "core" / "lib-skill")                 # repo untouched


def test_same_skill_set_shares_a_folder_across_profiles(world, fake_repo):
    add_profile(fake_repo, "swap2", "lib-skill")
    a = ops.run("claude", "swap", dry_run=True)["session_dir"]
    assert a == ops.run("claude", "swap2", dry_run=True)["session_dir"]
    assert a != ops.run("claude", "narrow", dry_run=True)["session_dir"]
    assert ops.run("claude", "same", dry_run=True)["session_dir"] is None


def test_folder_key_depends_on_sources_and_hidden_set():
    k = session.folder_key({"a": Path("/r1/core/a")}, ["x"])
    assert k == session.folder_key({"a": Path("/r1/core/a")}, ["x"])
    assert k != session.folder_key({"a": Path("/r2/core/a")}, ["x"])         # another checkout
    assert k != session.folder_key({"a": Path("/r1/core/a")}, ["y"])
    assert k != session.folder_key({"a": Path("/r1/core/a")}, [])
    assert k != session.folder_key({}, ["a", "x"])


def test_second_start_changes_nothing_in_a_correct_folder(world, launched, monkeypatch):
    """Starting a session never disturbs one already running from the same folder."""
    folder = Path(ops.run("claude", "swap")["session_dir"])
    settings_mtime = (folder / "settings.json").stat().st_mtime_ns
    calls = []
    monkeypatch.setattr(planmod, "_create", lambda *a: calls.append(("create", a)))
    monkeypatch.setattr(planmod, "_remove_link", lambda *a: calls.append(("remove", a)))
    monkeypatch.setattr(session.shutil, "rmtree", lambda *a, **k: calls.append(("rmtree", a)))
    ops.run("claude", "swap")
    assert calls == []
    assert (folder / "settings.json").stat().st_mtime_ns == settings_mtime


def test_wrong_entries_are_repaired_and_right_ones_kept(world, fake_repo, launched):
    folder = Path(ops.run("claude", "swap")["session_dir"])
    skills = folder / ".claude" / "skills"
    mode = planmod.resolve_mode("auto")
    planmod._remove_link(skills / "lib-skill")
    planmod._create(mode, fake_repo / "core" / "help", skills / "lib-skill", None)   # points at the wrong skill
    planmod._create(mode, fake_repo / "core" / "help", skills / "stale", None)       # left over
    (folder / "settings.json").write_text("{}\n")                                    # damaged
    ops.run("claude", "swap")
    assert skills_in(folder) == ["lib-skill"]
    assert planmod._same(planmod.read_entry(skills / "lib-skill", fake_repo.resolve()).target,
                         (fake_repo / "core" / "lib-skill").resolve())
    assert json.loads((folder / "settings.json").read_text()) == {"skillOverrides": {"help": "off", "kit-canary": "off"}}


def test_stray_settings_in_an_add_only_folder_is_removed(world, fake_repo, launched):
    """A folder that hides nothing must not carry a settings.json Claude would load."""
    add_profile(fake_repo, "plus", "help", "kit-canary", "lib-skill")
    folder = Path(ops.run("claude", "plus")["session_dir"])
    assert not (folder / "settings.json").exists()
    (folder / "settings.json").write_text('{"skillOverrides": {"help": "off"}}\n')
    ops.run("claude", "plus")
    assert not (folder / "settings.json").exists()


def _age(folder, days):
    t = time.time() - days * 86400
    os.utime(folder / "skills.json", (t, t))


def test_old_unused_folders_are_pruned(world, fake_repo, launched):
    old = Path(ops.run("claude", "swap")["session_dir"])
    mine = Path(ops.run("claude", "narrow")["session_dir"])
    (mine / "notes.txt").write_text("mine\n")                            # something not nak's: kept
    for d in (old, mine):
        _age(d, planmod.KEEP_DAYS + 1)
    add_skill(fake_repo, "core/other-skill")
    add_profile(fake_repo, "other", "other-skill", "help", "kit-canary")
    d = ops.run("claude", "other")
    assert d["pruned"] == [str(old)] and not old.exists()
    assert (fake_repo / "core" / "lib-skill" / "SKILL.md").is_file()    # removing the link never touched the repo
    assert mine.is_dir() and Path(d["session_dir"]).is_dir()


def test_recent_and_restarted_folders_are_kept(world, launched):
    a = Path(ops.run("claude", "swap")["session_dir"])
    _age(a, planmod.KEEP_DAYS + 1)
    assert ops.run("claude", "swap")["pruned"] == []                      # started again: refreshed
    assert time.time() - (a / "skills.json").stat().st_mtime < 60
    assert ops.run("claude", "narrow")["pruned"] == []                     # a is recent now


def test_setup_waits_for_other_nak_writers(world, fake_home, launched):
    with planmod.lock():
        with pytest.raises(CoreError) as e:
            ops.run("claude", "swap")
    assert e.value.code == "locked" and launched == []
    assert not runs(fake_home).exists()                                     # nothing written while locked


def test_prune_never_removes_the_folder_it_was_told_to_keep(world, fake_repo, launched):
    a = Path(ops.run("claude", "swap")["session_dir"])
    _age(a, planmod.KEEP_DAYS + 1)
    with planmod.lock():
        assert session.prune("claude", fake_repo.resolve(), keep=a) == []
        assert session.prune("claude", fake_repo.resolve()) == [a]


def test_foreign_file_in_session_folder_stops_the_run(world, fake_home, launched):
    folder = Path(ops.run("claude", "swap")["session_dir"])
    stray = folder / ".claude" / "skills" / "stray"
    stray.mkdir()
    with pytest.raises(CoreError) as e:
        ops.run("claude", "swap")
    assert e.value.code == "session_dir_dirty" and stray.is_dir()
    assert len(launched) == 1                                               # second run never started


def test_dry_run_writes_nothing_and_starts_nothing(world, fake_home, launched):
    ops.run("claude", "swap", dry_run=True)
    assert launched == [] and not runs(fake_home).exists()


def test_missing_cli_is_an_error_before_writing(world, fake_home, monkeypatch, launched):
    monkeypatch.setattr(session.shutil, "which", lambda name: None)
    with pytest.raises(CoreError) as e:
        ops.run("claude", "swap")
    assert e.value.code == "not_installed" and launched == []
    assert not runs(fake_home).exists()


def test_antigravity_with_its_own_set_just_starts(world, launched):
    d = ops.run("antigravity", None, ["-p", "hi"])
    assert launched == [["/bin/agy", "-p", "hi"]] and d["exit_code"] == 7


# ---------------------------------------------------------------- CLI

def test_cli_dry_run_text_and_passthrough(nak, world, fake_home):
    code, out, err = nak("run", "codex", "--profile", "narrow", "--dry-run", "--", "exec", "--json", "hi there")
    assert code == 0
    assert out.splitlines() == ["codex with profile narrow: -kit-canary",
                                "codex -c 'skills.config=[{name=\"kit-canary\",enabled=false}]' exec --json 'hi there'"]


@pytest.mark.parametrize("after,agent_gets", [(["-p", "x"], ["-p", "x"]), (["--", "x"], ["--", "x"]),
                                              (["-p", "--", "y"], ["-p", "--", "y"])])
def test_cli_only_the_first_double_dash_is_nak_s(nak, world, after, agent_gets):
    code, out, _ = nak("run", "claude", "--dry-run", "--json", "--", *after)
    assert json.loads(out)["data"]["command"] == ["claude", *agent_gets]


def test_cli_json(nak, world):
    code, out, _ = nak("run", "claude", "--profile", "swap", "--dry-run", "--json", "--", "-p", "x")
    body = json.loads(out)
    assert code == 0 and body["ok"] and body["data"]["command"][-2:] == ["-p", "x"]
    assert body["data"]["dry_run"] is True and body["data"]["exit_code"] is None


def test_cli_passes_on_the_agents_exit_code(nak, world, launched):
    code, out, err = nak("run", "claude", "--profile", "swap", "--", "-p", "x")
    assert code == 7 and out == ""
    assert "nak run: claude with profile swap: +lib-skill -help -kit-canary" in err
    assert launched[0][-2:] == ["-p", "x"]


def test_cli_refusal_exits_1(nak, world, launched):
    code, out, err = nak("run", "codex", "--profile", "swap")
    assert code == 1 and "can't add skills" in err and launched == []


# ---------------------------------------------------------------- one-off sets (--with / --without)

def test_with_adds_to_the_machine_set(world, fake_home):
    d = ops.run("claude", with_=["lib-skill"], dry_run=True)
    assert d["profile"] == "custom" and d["base_profile"] == "default"
    assert (d["add"], d["remove"], d["keep"]) == (["lib-skill"], [], ["help", "kit-canary"])
    assert d["flags"] == ["--add-dir", d["session_dir"]]


def test_without_removes_from_a_profile(world):
    d = ops.run("codex", "narrow", without=["help"], dry_run=True)
    assert d["base_profile"] == "narrow" and d["profile"] == "custom"
    assert (d["add"], d["remove"]) == ([], ["help", "kit-canary"])


def test_with_and_without_together(world):
    d = ops.run("claude", "swap", with_=["help"], without=["lib-skill"], dry_run=True)
    assert (d["add"], d["remove"], d["keep"]) == ([], ["kit-canary"], ["help"])


def test_one_off_set_equal_to_a_profile_shares_its_folder(world):
    a = ops.run("claude", "swap", dry_run=True)
    b = ops.run("claude", with_=["lib-skill"], without=["help", "kit-canary"], dry_run=True)
    assert a["session_dir"] == b["session_dir"] and a["flags"] == b["flags"]


def test_without_a_skill_not_in_the_set_changes_nothing(world):
    d = ops.run("claude", without=["lib-skill"], dry_run=True)
    assert (d["add"], d["remove"], d["flags"]) == ([], [], [])


def test_one_off_refusal_suggests_dropping_the_flag(world):
    with pytest.raises(CoreError) as e:
        ops.run("codex", with_=["lib-skill"], dry_run=True)
    assert e.value.code == "session_unsupported" and "--with / --without" in e.value.message


def test_with_agent_only_skill_for_another_agent(world, fake_repo):
    add_skill(fake_repo, "agents/claude/cc-thing")
    with pytest.raises(CoreError) as e:
        ops.run("codex", with_=["cc-thing"], dry_run=True)
    assert e.value.code == "wrong_agent"
    assert ops.run("claude", with_=["cc-thing"], dry_run=True)["add"] == ["cc-thing"]


@pytest.mark.parametrize("kw,code", [({"with_": ["nope"]}, "unknown_skill"),
                                     ({"without": ["nope"]}, "unknown_skill"),
                                     ({"with_": ["help"], "without": ["help"]}, "with_and_without")])
def test_one_off_bad_names(world, kw, code):
    with pytest.raises(CoreError) as e:
        ops.run("claude", dry_run=True, **kw)
    assert e.value.code == code


def test_with_deprecated_is_refused(world, fake_repo):
    d = fake_repo / "deprecated" / "core" / "old-skill"
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text("---\nname: old-skill\ndescription: old.\n---\nBody.\n")
    with pytest.raises(CoreError) as e:
        ops.run("claude", with_=["old-skill"], dry_run=True)
    assert e.value.code == "deprecated_skill"


def test_one_off_on_a_broken_profile_is_refused(world, fake_repo):
    add_profile(fake_repo, "broken", "missing")
    with pytest.raises(CoreError) as e:
        ops.run("claude", "broken", with_=["help"], dry_run=True)
    assert e.value.code == "profile_errors"


def test_one_off_run_starts_the_agent(world, fake_home, launched):
    d = ops.run("claude", with_=["lib-skill"], extra=["-p", "x"])
    assert (Path(d["session_dir"]) / ".claude" / "skills" / "lib-skill").exists()
    assert launched[0][1:] == ["--add-dir", d["session_dir"], "-p", "x"]


def test_cli_with_and_without(nak, world):
    code, out, _ = nak("run", "claude", "--with", "lib-skill", "--without", "help,kit-canary", "--dry-run")
    assert code == 0
    assert out.splitlines()[0] == "claude with default --with lib-skill --without help,kit-canary: +lib-skill -help -kit-canary"


def test_cli_with_repeats_and_commas(nak, world, fake_repo):
    add_skill(fake_repo, "core/other")
    code, out, _ = nak("run", "claude", "--with", "lib-skill,other", "--with", " ", "--dry-run", "--json")
    assert json.loads(out)["data"]["with"] == ["lib-skill", "other"]


def test_one_off_for_an_unknown_agent(world):
    with pytest.raises(CoreError) as e:
        ops.run("nobody", with_=["help"], dry_run=True)
    assert e.value.code == "unknown_agent"


# ---------------------------------------------------------------- tool limits (.toml profiles)

def test_profile_tools_become_claude_tools_flag(fake_repo, nak):
    import json as _json
    (fake_repo / "profiles" / "lean.toml").write_text('skills = ["kit-canary"]\ntools = ["read", "grep", "web"]\n')
    code, out, _ = nak("run", "claude", "--profile", "lean", "--dry-run", "--json")
    d = _json.loads(out)["data"]
    assert code == 0 and d["tools"] == ["Read", "Grep", "WebFetch", "WebSearch", "Skill"]
    assert d["command"][-2:] == ["--tools", "Read,Grep,WebFetch,WebSearch,Skill"]


def test_profile_tools_refused_where_unsupported(fake_repo, nak):
    import json as _json
    (fake_repo / "profiles" / "lean.toml").write_text('skills = []\ntools = ["read"]\n')     # nothing to add or hide
    for agent in ("codex", "antigravity"):
        code, out, _ = nak("run", agent, "--profile", "lean", "--dry-run", "--json")
        err = _json.loads(out)["error"]
        assert code == 1 and err["code"] == "session_unsupported" and "can't limit a session's tools" in err["message"]


def test_profile_without_tools_adds_no_flag(fake_repo, nak):
    import json as _json
    (fake_repo / "profiles" / "lean.toml").write_text('skills = ["kit-canary"]\n')
    d = _json.loads(nak("run", "claude", "--profile", "lean", "--dry-run", "--json")[1])["data"]
    assert d["tools"] is None and "--tools" not in d["command"]

"""nak run: per-session skill sets (nak/core/session.py, ops.run, cmd_run), in a fake home.

No agent is started: ops.run's subprocess call is replaced. The live proof is
nak/test_live_run.py.
"""
import json
import os
import subprocess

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


def run_dir(home, agent, profile):
    return home / ".local" / "state" / "nak" / "run" / agent / profile


# ---------------------------------------------------------------- what the session gets

def test_claude_swap_adds_and_hides(world, fake_home):
    d = ops.run("claude", "swap", dry_run=True)
    folder = run_dir(fake_home, "claude", "swap")
    assert (d["add"], d["remove"], d["keep"]) == (["lib-skill"], ["help", "kit-canary"], [])
    assert d["flags"] == ["--add-dir", str(folder), "--settings", str(folder / "settings.json")]
    assert d["settings"] == {"skillOverrides": {"help": "off", "kit-canary": "off"}}
    assert d["command"] == ["claude", *d["flags"]]


def test_claude_narrow_only_hides(world, fake_home):
    d = ops.run("claude", "narrow", dry_run=True)
    folder = run_dir(fake_home, "claude", "narrow")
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
    assert not (fake_home / ".local" / "state" / "nak" / "run").exists()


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
    folder = run_dir(fake_home, "claude", "swap")
    assert launched == [["/bin/claude", *d["flags"], "-p", "hi"]]
    assert d["exit_code"] == 7
    link = folder / ".claude" / "skills" / "lib-skill"
    e = planmod.read_entry(link, world.resolve())
    assert e.owned and (link / "SKILL.md").read_text().startswith("---\nname: lib-skill")
    assert json.loads((folder / "settings.json").read_text()) == {"skillOverrides": {"help": "off", "kit-canary": "off"}}
    assert sorted(p.name for p in (folder / ".claude" / "skills").iterdir()) == ["lib-skill"]


def test_agent_folders_are_never_touched(world, fake_home, launched):
    def snap():
        return sorted(str(p) for f in (".claude/skills", ".agents/skills", ".gemini/config/skills")
                      for p in (fake_home / f).rglob("*"))
    before = snap()
    ops.run("claude", "swap")
    ops.run("codex", "narrow")
    assert snap() == before


def test_rerun_replaces_old_links_and_settings(world, fake_repo, fake_home, launched):
    ops.run("claude", "swap")
    folder = run_dir(fake_home, "claude", "swap")
    add_skill(fake_repo, "core/other-skill")
    add_profile(fake_repo, "swap", "other-skill", "help", "kit-canary")      # profile edited
    ops.run("claude", "swap")
    assert sorted(p.name for p in (folder / ".claude" / "skills").iterdir()) == ["other-skill"]
    assert not (folder / "settings.json").exists()                        # nothing hidden now
    assert os.path.isdir(fake_repo / "core" / "lib-skill")                 # repo untouched


def test_foreign_file_in_session_folder_stops_the_run(world, fake_home, launched):
    ops.run("claude", "swap")
    stray = run_dir(fake_home, "claude", "swap") / ".claude" / "skills" / "stray"
    stray.mkdir()
    with pytest.raises(CoreError) as e:
        ops.run("claude", "swap")
    assert e.value.code == "session_dir_dirty" and stray.is_dir()
    assert len(launched) == 1                                               # second run never started


def test_dry_run_writes_nothing_and_starts_nothing(world, fake_home, launched):
    ops.run("claude", "swap", dry_run=True)
    assert launched == [] and not (fake_home / ".local" / "state" / "nak" / "run").exists()


def test_missing_cli_is_an_error_before_writing(world, fake_home, monkeypatch, launched):
    monkeypatch.setattr(session.shutil, "which", lambda name: None)
    with pytest.raises(CoreError) as e:
        ops.run("claude", "swap")
    assert e.value.code == "not_installed" and launched == []
    assert not (fake_home / ".local" / "state" / "nak" / "run").exists()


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

"""End-to-end tests of the built commands through the CLI, in a fake home and fake repo."""
import json
import os
import shutil
import subprocess
import sys

import pytest

from nak.core import bundled
from nak.core import plan as planmod
from nak.core.plan import read_entry


def j(nak, *argv):
    code, out, err = nak(*argv, "--json")
    return code, json.loads(out)


def dirs(home):
    return [home / ".claude" / "skills", home / ".agents" / "skills", home / ".gemini" / "config" / "skills"]


def linked(home, name="kit-canary"):
    return [os.path.lexists(d / name) for d in dirs(home)]


def add_skill(repo, rel, desc="Does a thing."):
    d = repo / rel
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(f"---\nname: {d.name}\ndescription: {desc}\n---\nBody of {d.name}.\n")
    return d


def own_lines(out):
    """nak list --library lines without the skills nak ships (nak/skills/)."""
    from nak.core import bundled
    return [l for l in out.splitlines() if l.split(":")[0] not in bundled.names()]


def enabled_file(home):
    return home / ".config" / "nak" / "enabled"


# ---------------------------------------------------------------- list / show

def test_list_text_and_json(nak, fake_repo, fake_home):
    add_skill(fake_repo, "core/lib-skill", "A library skill.")
    add_skill(fake_repo, "deprecated/core/old-skill")
    code, out, err = nak("list")
    assert code == 0
    assert out.splitlines() == [
        "profile: default",
        "SKILL       STATUS   AGENTS                    PATH",
        "kit-canary  active   claude,codex,antigravity  core/kit-canary",
        "lib-skill   library  -                         core/lib-skill",
    ]

    code, d = j(nak, "list")
    assert [(s["name"], s["status"]) for s in d["data"]["skills"]] == [("kit-canary", "active"), ("lib-skill", "library")]
    assert d["data"]["profile"] == "default"


def test_list_filters(nak, fake_repo, fake_home):
    add_skill(fake_repo, "core/lib-skill", "A library skill.")
    add_skill(fake_repo, "deprecated/core/old-skill")
    names = lambda flag: [s["name"] for s in j(nak, "list", flag)[1]["data"]["skills"]]
    assert names("--enabled") == ["kit-canary"]
    assert names("--library") == sorted(["lib-skill", *bundled.names()])
    assert names("--deprecated") == ["old-skill"]
    code, out, _ = nak("list", "--library")
    assert own_lines(out) == ["lib-skill: A library skill."]      # what the help skill reads




def test_list_shows_problems_on_stderr(nak, fake_repo):
    (fake_repo / "core" / "half-made").mkdir()
    code, out, err = nak("list")
    assert code == 0
    assert "warning: core/half-made/ has no SKILL.md" in err


def test_show(nak, fake_repo):
    code, out, _ = nak("show", "kit-canary")
    assert code == 0
    assert out == (fake_repo / "core" / "kit-canary" / "SKILL.md").read_text().rstrip("\n") + "\n"


def test_show_json_gives_the_skill_folder(nak, fake_repo):
    add_skill(fake_repo, "core/lib-skill")
    code, d = j(nak, "show", "lib-skill")
    assert code == 0
    assert d["data"]["dir"] == str(fake_repo.resolve() / "core" / "lib-skill")
    assert d["data"]["path"] == "core/lib-skill"
    assert "Body of lib-skill." in d["data"]["text"]


def test_library_lines_tag_agent_only_skills(nak, fake_repo):
    add_skill(fake_repo, "core/lib-skill", "A library skill.")
    add_skill(fake_repo, "agents/claude/cc-thing", "A Claude-only skill.")
    code, out, _ = nak("list", "--library")
    assert own_lines(out) == ["cc-thing (claude only): A Claude-only skill.",
                                "lib-skill: A library skill."]


def test_help_commands_write_nothing(nak, fake_repo, fake_home, tmp_path):
    """help runs these inside agents, some in a read-only sandbox (Codex): no files may appear."""
    add_skill(fake_repo, "core/lib-skill")
    def snapshot():
        return sorted(str(p.relative_to(tmp_path)) for p in tmp_path.rglob("*")
                      if "__pycache__" not in p.parts)
    before = snapshot()
    for argv in (("list", "--library"), ("show", "lib-skill"), ("list", "--library", "--json"),
                 ("show", "lib-skill", "--json"), ("profile",)):
        assert nak(*argv)[0] == 0
    assert snapshot() == before


def test_show_unknown(nak, fake_repo):
    code, d = j(nak, "show", "nope")
    assert code == 1 and d["error"]["code"] == "unknown_skill"


def test_show_deprecated_notes_it(nak, fake_repo):
    add_skill(fake_repo, "deprecated/core/old-skill")
    code, out, err = nak("show", "old-skill")
    assert code == 0 and "Body of old-skill." in out and "deprecated" in err


# ---------------------------------------------------------------- plan / apply / undo

def test_plan_text(nak, fake_repo, fake_home):
    code, out, _ = nak("plan", "--mode", "copy")
    assert code == 0
    assert "Plan (link mode: copy)" in out
    assert "+ create   kit-canary               ~/.claude/skills/kit-canary -> core/kit-canary  [claude]" in out
    assert "3 to change, 0 conflict(s) skipped, 0 already correct" in out
    assert linked(fake_home) == [False] * 3


def test_plan_with_state_errors_exits_1(nak, fake_repo, fake_home):
    (fake_repo / "profiles" / "default.txt").write_text("kit-canary\ntypo\n")
    code, out, err = nak("plan")
    assert code == 1
    assert "Plan (link mode:" in out
    assert "no skill named 'typo'" in err
    code, d = j(nak, "plan")
    assert d["error"]["code"] == "state_errors"


def test_apply_needs_confirmation_when_not_interactive(nak, fake_repo, fake_home):
    code, out, err = nak("apply")
    assert code == 1 and "--yes" in err
    assert "Plan (link mode:" in out                              # the plan was still shown
    assert linked(fake_home) == [False] * 3
    code, d = j(nak, "apply")
    assert d["error"]["code"] == "needs_yes"


@pytest.mark.parametrize("answer, applied", [("y", True), ("n", False), ("", False)])
def test_apply_asks_when_interactive(nak, fake_repo, fake_home, monkeypatch, answer, applied):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    asked = []
    monkeypatch.setattr("builtins.input", lambda prompt: asked.append(prompt) or answer)
    code, out, _ = nak("apply", "--mode", "copy")
    assert code == 0
    assert asked == ["Apply 3 change(s)? [y/N] "]
    assert out.startswith("Plan (link mode: copy)")             # plan shown before asking
    assert linked(fake_home) == [applied] * 3
    assert ("Cancelled; nothing changed." in out) == (not applied)


def test_apply_treats_end_of_input_as_no(nak, fake_repo, fake_home, monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)

    def eof(prompt):
        raise EOFError

    monkeypatch.setattr("builtins.input", eof)
    code, out, _ = nak("apply", "--mode", "copy")
    assert code == 0 and "Cancelled; nothing changed." in out
    assert linked(fake_home) == [False] * 3


def test_apply_yes_then_clean_then_undo(nak, fake_repo, fake_home):
    code, d = j(nak, "apply", "--yes", "--mode", "copy")
    assert code == 0 and d["data"]["applied"] and d["data"]["journal"]["status"] == "applied"
    assert linked(fake_home) == [True] * 3

    code, out, _ = nak("plan", "--mode", "copy")
    assert "nothing to change" in out and "3 already correct" in out
    code, out, _ = nak("apply", "--mode", "copy")                # nothing to do: no question asked
    assert code == 0 and "nothing to change" in out

    code, out, _ = nak("undo")
    assert code == 0 and "3 change(s) reverted" in out
    assert linked(fake_home) == [False] * 3
    code, d = j(nak, "undo")
    assert code == 1 and d["error"]["code"] == "nothing_to_undo"


def test_apply_auto_mode_links(nak, fake_repo, fake_home):
    code, d = j(nak, "apply", "--yes")
    assert d["data"]["plan"]["mode"] in ("symlink", "junction", "copy")
    e = read_entry(dirs(fake_home)[0] / "kit-canary", fake_repo)
    assert e.owned and e.kind == d["data"]["plan"]["mode"]


def test_conflicts_are_shown_and_skipped(nak, fake_repo, fake_home):
    theirs = dirs(fake_home)[0] / "kit-canary"
    theirs.mkdir(parents=True)
    code, out, _ = nak("apply", "--yes", "--mode", "copy")
    assert "! conflict" in out and "something not made by nak" in out
    assert "Applied 2 change(s)" in out
    assert not (theirs / ".nak-copy").exists()


# ---------------------------------------------------------------- enable / disable

def test_disable_for_one_agent_then_apply(nak, fake_repo, fake_home):
    code, out, _ = nak("disable", "kit-canary", "--agent", "codex")
    assert code == 0 and "is now off for codex" in out
    assert enabled_file(fake_home).read_text() == "-kit-canary codex\n"
    nak("apply", "--yes", "--mode", "copy")
    assert linked(fake_home) == [True, False, True]


def test_enable_undoes_a_disable_without_adding_a_line(nak, fake_repo, fake_home):
    nak("disable", "kit-canary", "--agent", "codex")
    code, out, _ = nak("enable", "kit-canary", "--agent", "codex")
    assert "is now on for codex" in out
    assert enabled_file(fake_home).read_text() == ""             # the profile already has it


def test_agent_scoped_toggle_leaves_other_agents_lines(nak, fake_repo, fake_home):
    enabled_file(fake_home).parent.mkdir(parents=True)
    enabled_file(fake_home).write_text("-kit-canary claude\n-kit-canary codex\n")
    nak("enable", "kit-canary", "--agent", "codex")
    assert enabled_file(fake_home).read_text() == "-kit-canary claude\n"


def test_toggle_twice_is_a_no_op(nak, fake_repo, fake_home):
    nak("disable", "kit-canary")
    code, d = j(nak, "disable", "kit-canary")
    assert code == 0 and d["data"]["changed"] is False
    assert enabled_file(fake_home).read_text() == "-kit-canary\n"
    code, out, _ = nak("enable", "kit-canary")
    assert "now on" in out


def test_enable_a_library_skill(nak, fake_repo, fake_home):
    add_skill(fake_repo, "core/lib-skill")
    code, d = j(nak, "enable", "lib-skill")
    assert d["data"]["active"] == {"claude": True, "codex": True, "antigravity": True}
    assert enabled_file(fake_home).read_text() == "lib-skill\n"
    nak("apply", "--yes", "--mode", "copy")
    assert linked(fake_home, "lib-skill") == [True] * 3


def test_enable_keeps_comments_and_other_lines(nak, fake_repo, fake_home):
    add_skill(fake_repo, "core/lib-skill")
    add_skill(fake_repo, "core/other")
    enabled_file(fake_home).parent.mkdir(parents=True)
    enabled_file(fake_home).write_text("# my machine\nother\n-lib-skill claude\n")
    nak("enable", "lib-skill")
    assert enabled_file(fake_home).read_text() == "# my machine\nother\nlib-skill\n"


def test_agent_only_skill_enable_scope(nak, fake_repo, fake_home):
    add_skill(fake_repo, "agents/claude/cc-only")
    code, d = j(nak, "enable", "cc-only", "--agent", "codex")
    assert code == 1 and d["error"]["code"] == "wrong_agent"
    assert d["error"]["message"] == "'cc-only' is only for claude"
    code, d = j(nak, "enable", "cc-only")
    assert code == 0 and d["data"]["active"] == {"claude": True}


@pytest.mark.parametrize("argv, code_", [
    (("enable", "nope"), "unknown_skill"),
    (("disable", "nope"), "unknown_skill"),
    (("enable", "kit-canary", "--agent", "gemini"), "unknown_agent"),
])
def test_enable_disable_errors(nak, fake_repo, fake_home, argv, code_):
    code, d = j(nak, *argv)
    assert code == 1 and d["error"]["code"] == code_
    assert not enabled_file(fake_home).exists()


def test_enable_deprecated_is_refused(nak, fake_repo, fake_home):
    add_skill(fake_repo, "deprecated/core/old-skill")
    code, d = j(nak, "enable", "old-skill")
    assert d["error"]["code"] == "deprecated_skill"


# ---------------------------------------------------------------- sync

def test_sync_outside_git_skips_the_pull(nak, fake_repo, fake_home):
    code, out, _ = nak("sync", "--yes", "--mode", "copy")
    assert code == 0
    assert out.startswith("not a git checkout; skipped git pull")
    assert linked(fake_home) == [True] * 3


GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "init.defaultBranch=main",
       "-c", "core.autocrlf=false"]


def git(cwd, *args):
    r = subprocess.run(GIT + list(args), cwd=cwd, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout


@pytest.fixture
def cloned_repo(fake_repo, tmp_path, monkeypatch):
    """fake_repo pushed to a bare remote; returns (clone used by nak, a second clone to push from)."""
    if shutil.which("git") is None:
        pytest.skip("git not installed")
    git(fake_repo, "init", "-q")
    git(fake_repo, "add", "-A")
    git(fake_repo, "commit", "-qm", "init")
    remote = tmp_path / "remote.git"
    git(tmp_path, "clone", "-q", "--bare", str(fake_repo), str(remote))
    mine, other = tmp_path / "mine", tmp_path / "other"
    git(tmp_path, "clone", "-q", str(remote), str(mine))
    git(tmp_path, "clone", "-q", str(remote), str(other))
    monkeypatch.setenv("NAK_REPO", str(mine))
    return mine, other


def test_sync_pulls_then_links_what_arrived(nak, fake_home, cloned_repo):
    mine, other = cloned_repo
    add_skill(other, "core/new-skill")
    (other / "profiles" / "default.txt").write_text("kit-canary\nnew-skill\n")
    git(other, "add", "-A")
    git(other, "commit", "-qm", "add new-skill")
    git(other, "push", "-q")

    code, d = j(nak, "sync", "--yes", "--mode", "copy")
    assert code == 0, d
    assert d["data"]["pull"]["pulled"] is True
    assert (mine / "core" / "new-skill" / "SKILL.md").is_file()
    assert linked(fake_home, "new-skill") == [True] * 3


def test_sync_stops_if_the_pull_fails(nak, fake_home, cloned_repo):
    mine, other = cloned_repo
    for repo, text in ((other, "theirs\n"), (mine, "mine\n")):    # diverge: ff-only must fail
        (repo / "x.txt").write_text(text)
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", text)
    git(other, "push", "-q")
    code, d = j(nak, "sync", "--yes", "--mode", "copy")
    assert code == 1 and d["error"]["code"] == "pull_failed"
    assert linked(fake_home) == [False] * 3


def test_sync_prune_removes_links_of_a_dropped_agent(nak, fake_repo, fake_home):
    nak("sync", "--yes", "--mode", "copy")
    t = (fake_repo / "targets.toml").read_text()
    (fake_repo / "targets.toml").write_text(t[:t.index("[antigravity]")])
    code, out, _ = nak("plan", "--mode", "copy")
    assert "nak sync --prune removes them" in out
    code, out, _ = nak("sync", "--yes", "--prune", "--mode", "copy")
    assert code == 0 and "[dropped agent]" in out
    assert linked(fake_home) == [True, True, False]


# ---------------------------------------------------------------- profile

def profile_file(home):
    return home / ".config" / "nak" / "profile"


def add_profile(repo, name, *skills):
    (repo / "profiles" / f"{name}.txt").write_text("".join(s + "\n" for s in skills))


def test_profile_lists_and_marks_current(nak, fake_repo, fake_home):
    add_skill(fake_repo, "core/lib-skill")
    add_profile(fake_repo, "web", "lib-skill", "# a comment")
    (fake_repo / "profiles" / "README.md").write_text("# not a profile\n")
    (fake_repo / "profiles" / "notes.txt.bak").write_text("kit-canary\n")
    code, out, _ = nak("profile")
    assert code == 0
    assert out.splitlines() == ["* default          kit-canary",
                                "  web              lib-skill",
                                "* = this machine's profile. nak profile <name> switches."]
    code, d = j(nak, "profile")
    assert d["data"]["current"] == "default"
    assert d["data"]["profiles"] == [{"name": "default", "current": True, "skills": ["kit-canary"]},
                                     {"name": "web", "current": False, "skills": ["lib-skill"]}]
    nak("profile", "web")
    code, out, _ = nak("profile")
    assert out.splitlines()[:2] == ["  default          kit-canary", "* web              lib-skill"]
    assert [r["current"] for r in j(nak, "profile")[1]["data"]["profiles"]] == [False, True]


def test_profile_switch_writes_choice_and_shows_plan(nak, fake_repo, fake_home):
    add_skill(fake_repo, "core/lib-skill")
    add_profile(fake_repo, "web", "lib-skill")
    assert nak("apply", "--yes")[0] == 0
    code, out, _ = nak("profile", "web")
    assert code == 0
    assert profile_file(fake_home).read_text() == "web\n"
    assert out.splitlines()[0] == "Profile is now web (was default)."
    assert "+ create   lib-skill" in out and "- remove   kit-canary" in out
    assert "nak profile default switches back" in out
    assert linked(fake_home) == [True, True, True]        # profile alone doesn't touch agent folders
    assert j(nak, "list")[1]["data"]["profile"] == "web"

    assert nak("apply", "--yes")[0] == 0
    assert linked(fake_home) == [False] * 3 and linked(fake_home, "lib-skill") == [True] * 3
    assert nak("undo")[0] == 0                            # undo reverts links, not the choice
    assert linked(fake_home) == [True] * 3 and linked(fake_home, "lib-skill") == [False] * 3
    assert profile_file(fake_home).read_text() == "web\n"


def test_profile_switch_json(nak, fake_repo, fake_home):
    add_profile(fake_repo, "empty")
    code, d = j(nak, "profile", "empty")
    assert code == 0
    data = d["data"]
    assert (data["profile"], data["previous"], data["changed"]) == ("empty", "default", True)
    assert data["file"] == str(profile_file(fake_home))
    assert data["plan"]["changes"] == []                  # nothing was linked yet


def test_profile_same_again_is_a_no_op(nak, fake_repo, fake_home):
    code, d = j(nak, "profile", "default")
    assert d["data"]["changed"] is False
    code, out, _ = nak("profile", "default")
    assert out.startswith("Profile is already default; nothing to change.")
    assert "switches back" not in out


@pytest.mark.parametrize("name,err", [("nope", "unknown_profile"), ("../default", "bad_profile_name"),
                                      ("a/b", "bad_profile_name"), ("a\b", "bad_profile_name"),
                                      ("default.txt", "bad_profile_name"), ("-x", None), (".hidden", "bad_profile_name")])
def test_profile_bad_names_change_nothing(nak, fake_repo, fake_home, name, err):
    if name == "-x":                                      # looks like an option: argparse rejects it
        with pytest.raises(SystemExit):
            nak("profile", name)
    else:
        code, d = j(nak, "profile", name)
        assert code == 1 and d["error"]["code"] == err
    assert not profile_file(fake_home).exists()


def test_profile_with_unknown_skill_is_refused(nak, fake_repo, fake_home):
    add_profile(fake_repo, "broken", "kit-canary", "no-such-skill")
    nak("profile", "default")
    code, d = j(nak, "profile", "broken")
    assert code == 1 and d["error"]["code"] == "profile_errors"
    assert "no-such-skill" in d["error"]["message"]
    assert profile_file(fake_home).read_text() == "default\n"


def test_profile_with_deprecated_skill_is_allowed_with_warning(nak, fake_repo, fake_home):
    add_skill(fake_repo, "deprecated/core/old-skill")
    add_profile(fake_repo, "legacy", "kit-canary", "old-skill")
    code, out, err = nak("profile", "legacy")
    assert code == 0 and profile_file(fake_home).read_text() == "legacy\n"


def test_previewing_a_profile_does_not_select_it(fake_repo, fake_home):
    from nak.core import state
    add_skill(fake_repo, "core/lib-skill")
    add_profile(fake_repo, "web", "lib-skill")
    st = state.load(profile="web")
    assert st.profile == "web" and [s.name for s in st.active["claude"]] == ["lib-skill"]
    assert state.load().profile == "default" and not profile_file(fake_home).exists()


def test_selected_profile_that_was_deleted_is_an_error(nak, fake_repo, fake_home):
    add_profile(fake_repo, "web", "kit-canary")
    nak("profile", "web")
    (fake_repo / "profiles" / "web.txt").unlink()
    code, out, err = nak("plan")
    assert code == 1 and "profile 'web' not found" in err
    assert nak("profile", "default")[0] == 0              # and switching away still works

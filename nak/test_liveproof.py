"""Fast tests of the evidence helpers that the live tests and the real-home check rely on."""
import os
from pathlib import Path

from nak import liveproof
from nak.check_real_home import snapshot

REPO = Path(r"C:\Users\me\Downloads\nhl-agent-kit") if os.name == "nt" else Path("/home/me/src/nhl-agent-kit")
BS2 = "\\\\"


def test_mentions_repo_in_any_slash_style():
    r = str(REPO)
    assert liveproof.mentions_repo({"Path": r + "\\core\\kit-canary\\SKILL.md"}, REPO)
    assert liveproof.mentions_repo({"c": "cat " + r.replace("\\", "/") + "/core/x"}, REPO)
    assert liveproof.mentions_repo({"c": "Get-Content " + r.replace("\\", BS2) + BS2 + "core"}, REPO)   # doubled backslashes
    assert liveproof.mentions_repo({"c": "Get-Content ..\\..\\nhl-agent-kit\\core"}, REPO)             # relative


def test_installed_paths_are_not_the_repo():
    assert not liveproof.mentions_repo({"Path": "C:\\tmp\\project\\.claude\\skills\\kit-canary\\SKILL.md"}, REPO)
    assert not liveproof.mentions_repo({"c": "rg kit-canary"}, REPO)


def test_agent_env_hides_the_repo(tmp_path):
    env = {"PATH": os.pathsep.join([str(REPO / ".venv" / "Scripts"), "C:\\Windows"]),
           "PWD": str(REPO), "OLDPWD": str(REPO), "CLAUDE_PROJECT_DIR": str(REPO),
           "TRANSCRIPT": "C:\\x\\C--Users-me-Downloads-nhl-agent-kit\\t.jsonl", "KEEP": "yes"}
    out = liveproof.agent_env(env, tmp_path, REPO)
    assert out["PWD"] == str(tmp_path)
    assert "OLDPWD" not in out and "CLAUDE_PROJECT_DIR" not in out and "TRANSCRIPT" not in out
    assert out["PATH"] == "C:\\Windows" and out["KEEP"] == "yes"
    assert not any("nhl-agent-kit" in v.lower() for k, v in out.items() if k != "PWD")


def test_norm_does_not_resolve_links(tmp_path):
    assert liveproof.norm(tmp_path / "a" / ".." / "b") == os.path.normcase(str(tmp_path / "b"))


def test_snapshot_ignores_add_then_remove_but_sees_changes(tmp_path):
    f = tmp_path / "skills"
    (f / "mine").mkdir(parents=True)
    (f / "mine" / "SKILL.md").write_text("x")
    before = snapshot(f)
    (f / "kit-canary").mkdir()
    (f / "kit-canary").rmdir()
    assert snapshot(f) == before                     # folder mtime changed; contents didn't
    (f / "mine" / "SKILL.md").write_text("y")
    assert snapshot(f) != before
    assert snapshot(tmp_path / "nope") == {".": "missing"}


# ---------------------------------------------------------------- help_chain (judges test_live_help.py)

PROJ = Path(r"C:\tmp\project") if os.name == "nt" else Path("/tmp/project")
HELP_MD = PROJ / ".claude" / "skills" / "help" / "SKILL.md"
LIB, MARK = "kit-library-probe", "KIT-LIBRARY-PROBE-OK kit-library-probe v1"


def chain(calls, reply=MARK):
    ev = liveproof.Evidence(reply=reply, tool_calls=calls)
    return liveproof.help_chain("claude", ev, HELP_MD, LIB, MARK, PROJ)


GOOD = [("Skill", {"skill": "help"}), ("Bash", {"command": "nak list --library"}),
        ("Bash", {"command": f"nak show {LIB}"})]


def test_help_chain_accepts_the_full_chain():
    assert chain(GOOD).followed


def test_help_chain_rejects_each_missing_link():
    load, listing, show = GOOD
    c = chain([listing, show])
    assert not c.followed and not c.help_loaded                       # help never loaded
    assert not chain([("Skill", {"skill": "kit-canary"}), listing, show]).help_loaded
    assert not chain([load, show]).followed                           # no nak list
    assert not chain([load, listing]).followed                        # no nak show
    c = chain([load, show, listing])
    assert not c.followed and not c.in_order                          # show before list
    assert not chain(GOOD, reply="done").followed                     # no marker
    c = chain([listing, load, show])
    assert c.help_loaded and not c.in_order and not c.followed        # nak found before help


def test_help_chain_rejects_reading_the_skill_file_directly():
    c = chain(GOOD + [("Read", {"file_path": rf"C:\x\core\{LIB}\SKILL.md"})])
    assert c.read_directly and not c.followed


def test_commands_only_counts_shell_tools():
    ev = liveproof.Evidence(tool_calls=[("Read", {"command": "nak list --library"}), ("Bash", {"command": "ls"})])
    assert liveproof.commands("claude", ev) == ["ls"]


def test_claude_with_allowed_tools_denies_everything_else(monkeypatch):
    """dontAsk denies commands that would ask for permission (read-only built-ins such as ls
    still run; the repo guard covers those)."""
    seen = []

    class Done:
        stdout = iter([])
        pid = 0

        def poll(self):
            return 0
    monkeypatch.setattr(liveproof, "_which", lambda name, env: name)
    monkeypatch.setattr(liveproof, "_popen", lambda cmd, cwd, env: seen.append(cmd) or Done())
    monkeypatch.setattr(liveproof, "kill_tree", lambda proc: None)
    liveproof.claude("hi", PROJ, {}, tools="Skill,Bash", allowed=["Bash(nak:*)"])
    cmd = seen[0]
    assert cmd[cmd.index("--permission-mode") + 1] == "dontAsk"
    assert cmd[cmd.index("--allowedTools") + 1] == "Bash(nak:*)"
    assert cmd[cmd.index("--tools") + 1] == "Skill,Bash"
    liveproof.claude("hi", PROJ, {}, cmd=["nak", "run", "claude", "--"])
    assert seen[1][:4] == ["nak", "run", "claude", "--"] and "--permission-mode" not in seen[1]


def test_strip_to_skills_keeps_only_skill_folders(tmp_path):
    p = tmp_path / "project"
    for f in (".claude/skills/a/SKILL.md", ".claude/agents/r.md", ".claude/settings.json", ".claude/CLAUDE.md",
              ".local/state/nak/x", ".config/nak/enabled"):
        (p / f).parent.mkdir(parents=True, exist_ok=True)
        (p / f).write_text("x")
    liveproof.strip_to_skills(p)
    left = sorted(f.relative_to(p).as_posix() for f in p.rglob("*") if f.is_file())
    assert left == [".claude/skills/a/SKILL.md", ".config/nak/enabled", ".local/state/nak/x"]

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
    assert liveproof.mentions_repo({"c": "Get-Content " + r.replace("\\", BS2) + BS2 + "core"}, REPO)   # Codex
    assert liveproof.mentions_repo({"c": "Get-Content ..\\..\\nhl-agent-kit\\core"}, REPO)             # relative


def test_installed_paths_are_not_the_repo():
    assert not liveproof.mentions_repo({"Path": "C:\\tmp\\project\\.agents\\skills\\kit-canary\\SKILL.md"}, REPO)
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
HELP_MD = PROJ / ".agents" / "skills" / "help" / "SKILL.md"
LIB, MARK = "kit-library-probe", "KIT-LIBRARY-PROBE-OK kit-library-probe v1"


def chain(agent, calls, reply=MARK):
    ev = liveproof.Evidence(reply=reply, tool_calls=calls)
    return liveproof.help_chain(agent, ev, HELP_MD, LIB, MARK, PROJ)


def ps(cmd):                       # how Codex reports a command (doubled backslashes)
    return ("shell", {"command": f'"C:{BS2}WINDOWS{BS2}powershell.exe" -Command \'{cmd}\''})


GOOD = {
    "claude": [("Skill", {"skill": "help"}), ("Bash", {"command": "nak list --library"}),
               ("Bash", {"command": f"nak show {LIB}"})],
    "codex": [ps("Get-Content -Raw " + str(HELP_MD).replace("\\", BS2)), ps("nak list --library"),
              ps(f"nak show {LIB}")],
    "antigravity": [("read_file", {"Path": str(HELP_MD)}), ("run_command", {"CommandLine": "nak list --library"}),
                    ("run_command", {"CommandLine": f"nak show {LIB}"})],
}


def test_help_chain_accepts_the_full_chain():
    for agent, calls in GOOD.items():
        assert chain(agent, calls).followed, agent


def test_help_chain_codex_relative_read():
    calls = [ps("Get-Content .agents/skills/help/SKILL.md")] + GOOD["codex"][1:]
    assert chain("codex", calls).followed


def test_help_chain_rejects_each_missing_link():
    for agent, calls in GOOD.items():
        c = chain(agent, calls[1:])
        assert not c.followed and not c.help_loaded, agent                       # help never loaded
        assert not chain(agent, [calls[0], calls[2]]).followed, agent            # no nak list
        assert not chain(agent, calls[:2]).followed, agent                       # no nak show
        c = chain(agent, [calls[0], calls[2], calls[1]])
        assert not c.followed and not c.in_order, agent                          # show before list
        assert not chain(agent, calls, reply="done").followed, agent             # no marker
        c = chain(agent, [calls[1], calls[0], calls[2]])
        assert c.help_loaded and not c.in_order and not c.followed, agent        # nak found before help


def test_help_chain_rejects_reading_the_skill_file_directly():
    calls = GOOD["claude"] + [("Read", {"file_path": rf"C:\x\core\{LIB}\SKILL.md"})]
    c = chain("claude", calls)
    assert c.read_directly and not c.followed
    calls = GOOD["codex"] + [ps(f"Get-Content C:{BS2}x{BS2}{LIB}{BS2}SKILL.md")]
    assert chain("codex", calls).read_directly


def test_help_chain_wrong_help_file_is_not_loading_help():
    other = str(Path(r"C:\elsewhere") / "help" / "SKILL.md")
    assert not chain("antigravity", [("read_file", {"Path": other})] + GOOD["antigravity"][1:]).help_loaded
    assert not chain("codex", [ps("Get-Content " + other.replace("\\", BS2))] + GOOD["codex"][1:]).help_loaded
    assert not chain("claude", [("Skill", {"skill": "kit-canary"})] + GOOD["claude"][1:]).help_loaded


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
    for f in (".claude/skills/a/SKILL.md", ".claude/agents/r.md", ".claude/settings.json", ".agents/skills/b/SKILL.md",
              ".agents/hooks.json", ".codex/agents/r.toml", ".gemini/config/skills/c/SKILL.md",
              ".gemini/config/hooks.json", ".local/state/nak/x", ".config/nak/enabled", "GEMINI.md"):
        (p / f).parent.mkdir(parents=True, exist_ok=True)
        (p / f).write_text("x")
    liveproof.strip_to_skills(p)
    left = sorted(f.relative_to(p).as_posix() for f in p.rglob("*") if f.is_file())
    assert left == [".agents/skills/b/SKILL.md", ".claude/skills/a/SKILL.md", ".config/nak/enabled",
                    ".gemini/config/skills/c/SKILL.md", ".local/state/nak/x"]


def test_codex_home_is_shared_keeps_sandbox_and_drops_the_sign_in(tmp_path):
    real = tmp_path / "home" / ".codex"
    real.mkdir(parents=True)
    (real / "auth.json").write_text("{}")
    (real / "config.toml").write_text(ELEVATED)
    with liveproof.codex_home(real) as h:
        assert h == tmp_path / "home" / ".nak-test" / "codex-home"
        assert (h / "auth.json").is_file() and 'sandbox = "elevated"' in (h / "config.toml").read_text()
        (h / ".sandbox").mkdir()                                   # Codex's sandbox setup
        (h / "agents").mkdir()                                     # left by a test
    assert not (h / "auth.json").exists()                          # sign-in copy gone afterwards
    link = tmp_path / "nakhome" / ".codex"
    with liveproof.codex_home(real, link=link, config="x = 1\n") as h2:
        assert h2 == h and (h / ".sandbox").is_dir() and not (h / "agents").exists()
        assert (link / "config.toml").read_text() == "x = 1\n"     # nak writes through the link
    assert not link.exists() and (h / ".sandbox").is_dir()
    assert (real / "config.toml").read_text() == ELEVATED


ELEVATED = '[windows]\nsandbox = "elevated"\n'

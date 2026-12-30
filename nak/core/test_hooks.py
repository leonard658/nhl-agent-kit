"""hooks.yaml -> the agent's hook config, and the nak hook runner."""
import json
import shutil
import sys
from pathlib import Path

import pytest

from nak.core import hooks

REPO = Path(__file__).resolve().parents[2]


def setup(repo, yaml_text, scripts=("kit-block.py",)):
    (repo / "hooks").mkdir(exist_ok=True)
    for s in scripts:
        shutil.copy(REPO / "hooks" / s, repo / "hooks" / s)
    (repo / "hooks" / "hooks.yaml").write_text(yaml_text)


BLOCK = "kit-block:\n  event: before-shell\n  script: kit-block.py\n"


def test_written_into_settings_json(fake_repo, fake_home, nak):
    setup(fake_repo, BLOCK)
    code, out, err = nak("apply", "--yes")
    assert code == 0, out + err
    c = json.loads((fake_home / ".claude" / "settings.json").read_text())
    (group,) = c["hooks"]["PreToolUse"]
    assert group["matcher"] == "Bash|PowerShell"
    cmd = group["hooks"][0]["command"]
    assert cmd.startswith(Path(sys.executable).as_posix()) and "-m nak" in cmd
    assert f"--repo {fake_repo.as_posix()}" in cmd and "hook kit-block --agent claude --event before-shell" in cmd
    assert f"--home {fake_home.as_posix()}" in cmd           # the hook sees the same home nak applied with


def test_existing_hooks_kept_and_undo(fake_repo, fake_home, nak):
    s = fake_home / ".claude" / "settings.json"
    s.parent.mkdir(parents=True)
    mine = {"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "mine.sh"}]}]}}
    s.write_text(json.dumps(mine))
    before = s.read_bytes()
    setup(fake_repo, BLOCK)
    nak("apply", "--yes")
    got = json.loads(s.read_text())["hooks"]["PreToolUse"]
    assert got[0] == mine["hooks"]["PreToolUse"][0] and len(got) == 2
    (fake_repo / "hooks" / "hooks.yaml").write_text("")
    nak("apply", "--yes")
    assert json.loads(s.read_text()) == mine
    nak("undo")
    nak("undo")
    assert s.read_bytes() == before


def test_an_event_without_a_matcher(fake_repo, fake_home, nak):
    setup(fake_repo, "session-check:\n  event: session-start\n  script: session-check.py\n", ("session-check.py",))
    nak("apply", "--yes")
    c = json.loads((fake_home / ".claude" / "settings.json").read_text())
    assert "matcher" not in c["hooks"]["SessionStart"][0]


def test_event_an_agent_lacks_is_skipped(two_agents, fake_home, nak):
    f = two_agents / "targets.toml"
    head, other = f.read_text(encoding="utf-8").split("[other]\n")
    f.write_text(head + "[other]\n" + other.replace(', skill-loaded = "PreToolUse|Skill"', ""), encoding="utf-8")
    setup(two_agents, "log-skill-use:\n  event: skill-loaded\n  script: log-skill-use.py\n", ("log-skill-use.py",))
    code, out, err = nak("apply", "--yes")
    assert "Other has no skill-loaded event" in err
    assert json.loads((fake_home / ".claude" / "settings.json").read_text())["hooks"]["PreToolUse"][0]["matcher"] == "Skill"
    assert not (fake_home / ".other" / "settings.json").exists()


def test_disabled_agents_and_match_override(two_agents, fake_home, nak):
    setup(two_agents, BLOCK + "  enabled: false\n")
    assert json.loads(nak("plan", "--json")[1])["data"]["files"] == []
    setup(two_agents, BLOCK + "  agents: [claude]\n  match: { claude: 'Bash|Monitor' }\n")
    nak("apply", "--yes")
    c = json.loads((fake_home / ".claude" / "settings.json").read_text())
    assert c["hooks"]["PreToolUse"][0]["matcher"] == "Bash|Monitor"
    assert not (fake_home / ".other" / "settings.json").exists()


@pytest.mark.parametrize("text,msg", [
    ("x:\n  event: whenever\n  script: kit-block.py\n", "event must be one of"),
    ("x:\n  event: before-shell\n  script: nope.py\n", "not found"),
    ("x:\n  event: before-shell\n  script: ../targets.toml\n", "inside hooks/"),
    ("x:\n  event: before-shell\n", "needs a script"),
    ("x:\n  event: before-shell\n  script: kit-block.py\n  colour: red\n", "unknown key"),
    ("x: [\n", "hooks.yaml"),
])
def test_bad_hooks_yaml_stops_the_plan(fake_repo, nak, text, msg):
    setup(fake_repo, text)
    code, out, err = nak("plan")
    assert code == 1 and msg in err


# ---------------------------------------------------------------- the runner

CLAUDE = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "echo KIT-BLOCK-ME"},
          "cwd": "."}
def run(repo, name, agent, event, payload):
    return hooks.run(name, agent, event, json.dumps(payload), repo)


def test_runner_blocks_with_exit_2(fake_repo):
    setup(fake_repo, BLOCK)
    assert run(fake_repo, "kit-block", "claude", "before-shell", CLAUDE) == \
        (2, "", "kit-block: blocked a command containing KIT-BLOCK-ME\n")


def test_runner_allows_other_commands(fake_repo):
    setup(fake_repo, BLOCK)
    ok = {**CLAUDE, "tool_input": {"command": "echo hi"}}
    assert run(fake_repo, "kit-block", "claude", "before-shell", ok) == (0, "", "")


def test_runner_fails_open(fake_repo):
    setup(fake_repo, BLOCK + "broken:\n  event: before-shell\n  script: broken.py\n", ())
    shutil.copy(REPO / "hooks" / "kit-block.py", fake_repo / "hooks" / "kit-block.py")
    (fake_repo / "hooks" / "broken.py").write_text("raise SystemExit(5)\n")
    code, out, err = run(fake_repo, "broken", "claude", "before-shell", CLAUDE)
    assert code == 0 and "failed (exit 5)" in err
    code, out, err = run(fake_repo, "missing", "claude", "before-shell", CLAUDE)
    assert (code, out) == (0, "") and "no hook 'missing'" in err
    code, out, err = hooks.run("kit-block", "claude", "before-shell", "not json", fake_repo)
    assert code == 0


def test_runner_session_start_context(fake_repo):
    setup(fake_repo, "say:\n  event: session-start\n  script: say.py\n", ())
    (fake_repo / "hooks" / "say.py").write_text("print('nak: 2 change(s) waiting')\n")
    assert run(fake_repo, "say", "claude", "session-start", {}) == (0, "nak: 2 change(s) waiting", "")


def test_runner_neutral_payload(fake_repo):
    setup(fake_repo, "echo:\n  event: before-shell\n  script: echo.py\n", ())
    (fake_repo / "hooks" / "echo.py").write_text(
        "import json,sys,os\np=json.load(sys.stdin)\np.pop('raw')\nsys.stderr.write(json.dumps([p, os.environ['NAK_HOOK_AGENT']]))\nsys.exit(2)\n")
    _, _, err = run(fake_repo, "echo", "claude", "before-shell", CLAUDE)
    p, agent = json.loads(err)
    assert p == {"agent": "claude", "event": "before-shell", "tool": "Bash", "command": "echo KIT-BLOCK-ME",
                 "path": None, "skill": None, "cwd": "."} and agent == "claude"


def test_log_skill_use(fake_repo, fake_home):
    shutil.copytree(REPO / "hooks", fake_repo / "hooks", dirs_exist_ok=True)
    payload = {"hook_event_name": "PreToolUse", "tool_name": "Skill", "tool_input": {"skill": "kit-canary"}}
    assert run(fake_repo, "log-skill-use", "claude", "skill-loaded", payload) == (0, "", "")
    lines = (fake_home / ".local" / "state" / "nak" / "usage.jsonl").read_text().splitlines()
    assert json.loads(lines[0])["skill"] == "kit-canary" and json.loads(lines[0])["agent"] == "claude"
    other = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "ls"}}
    run(fake_repo, "log-skill-use", "claude", "skill-loaded", other)
    assert len((fake_home / ".local" / "state" / "nak" / "usage.jsonl").read_text().splitlines()) == 1


def test_session_check_says_what_is_pending(fake_repo, fake_home):
    shutil.copytree(REPO / "hooks", fake_repo / "hooks", dirs_exist_ok=True)
    code, out, err = run(fake_repo, "session-check", "claude", "session-start", {})
    assert code == 0 and out.startswith("nak: ") and "not applied on this machine" in out, err


def test_cli_hook_command(fake_repo, monkeypatch, capsys):
    import io
    from nak.cli import main
    setup(fake_repo, BLOCK)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(CLAUDE)))
    with pytest.raises(SystemExit) as e:
        main(["hook", "kit-block", "--agent", "claude", "--event", "before-shell"])
    assert e.value.code == 2 and "blocked" in capsys.readouterr().err


def test_skill_loaded_script_runs_only_for_skill_loads(fake_repo, fake_home):
    setup(fake_repo, "mark:\n  event: skill-loaded\n  script: mark.py\n", ())
    marker = fake_home / "ran.txt"
    (fake_repo / "hooks" / "mark.py").write_text(f"open(r'{marker}', 'a').write('x')\n")
    run(fake_repo, "mark", "claude", "skill-loaded", {"tool_name": "Bash", "tool_input": {"command": "ls"}})
    assert not marker.exists()
    run(fake_repo, "mark", "claude", "skill-loaded", {"tool_name": "Skill", "tool_input": {"skill": "x"}})
    assert marker.read_text() == "x"

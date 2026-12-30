"""What a session would have (nak/core/contents.py), with a fake claude program."""
import json
import os
import sys
import time
from pathlib import Path

import pytest

from nak.core import ops
from nak.core.errors import CoreError
from nak.core.test_state import add_skill, write_profile

INIT = {"type": "system", "subtype": "init",
        "skills": ["kit-canary", "mine", "simplify", "pack:docx"],
        "tools": ["Read", "Bash", "mcp__claude_ai_Gmail__send", "mcp__stray__x"],
        "mcp_servers": [{"name": "claude.ai Gmail", "status": "connected", "source": "claudeai"},
                        {"name": "ctx", "status": "pending", "source": "user"}],
        "agents": ["Explore", "kit-reader"]}

@pytest.fixture
def program(tmp_path, monkeypatch):
    """program(name, body): a fake agent on PATH; body is Python with `args` and `record(x)`."""
    bindir = tmp_path / "fakebin"
    bindir.mkdir()
    log = tmp_path / "record.jsonl"
    monkeypatch.setenv("PATH", str(bindir) + os.pathsep + os.environ["PATH"])

    def make(name, body):
        script = bindir / f"{name}_fake.py"
        script.write_text("import json, os, sys, time\nargs = sys.argv[1:]\n"
                          f"def record(x):\n    open({str(log)!r}, 'a').write(json.dumps(x) + '\\n')\n" + body)
        if sys.platform == "win32":
            (bindir / f"{name}.cmd").write_text(f'@"{sys.executable}" "{script}" %*\r\n')
        else:
            f = bindir / name
            f.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
            f.chmod(0o755)
        return lambda: [json.loads(l) for l in log.read_text().splitlines()] if log.exists() else []
    return make


def groups(d):
    return {g["title"]: (g["source"], g["items"]) for g in d["groups"]}


def claude(program, init=INIT):
    return program("claude", "record([args, os.environ.get('ANTHROPIC_BASE_URL')])\nprint('not json')\n"
                             "print(json.dumps({'type': 'system', 'subtype': 'hook_started'}))\n"
                             f"print(json.dumps({init!r}), flush=True)\ntime.sleep(4)\nrecord('ran on')\n")


def test_claude_lists_everything_by_source(fake_repo, fake_home, program):
    (fake_repo / "roles").mkdir()
    (fake_repo / "roles" / "kit-reader.md").write_text("---\nname: kit-reader\ndescription: x\n---\nbody\n")
    (fake_home / ".claude" / "skills" / "mine").mkdir(parents=True)
    claude(program)
    d = ops.session_contents("claude")
    assert groups(d) == {
        "Skills from profile default": ("profile", ["kit-canary"]),
        "Your own skills (not in the profile)": ("yours", ["mine"]),
        "Skills from pack (a plugin or your claude.ai account)": ("account", ["docx"]),
        "Skills built into Claude Code": ("agent", ["simplify"]),
        "Tools built into Claude Code": ("agent", ["Bash", "Read"]),
        "MCP server claude.ai Gmail": ("account", ["send"]),
        "MCP server ctx": ("yours", ["(no tools listed: pending)"]),
        "Other MCP tools": ("yours", ["mcp__stray__x"]),
        "Subagents from the kit": ("kit", ["kit-reader"]),
        "Other subagents": ("agent", ["Explore"])}
    assert d["groups"][0]["source"] == "profile"


def test_claude_gets_the_session_flags_and_is_stopped_before_a_model_call(fake_repo, program):
    log = claude(program)
    add_skill(fake_repo, "core/lib-skill")
    write_profile(fake_repo, "web", "lib-skill")
    ops.session_contents("claude", "web")
    args, url = log()[0]
    flags = ops.run("claude", "web", dry_run=True)["flags"]
    assert args[:2] == ["-p", "hi"] and args[-len(flags):] == flags and flags[0] == "--add-dir"
    assert url == "http://127.0.0.1:9"
    time.sleep(4.5)
    assert "ran on" not in log()                      # the program itself was stopped, not only its shim


def test_a_profile_skill_the_agent_does_not_list_is_called_missing(fake_repo, program):
    claude(program, {**INIT, "skills": []})
    d = ops.session_contents("claude")
    assert d["groups"][0]["items"] == [] and d["notes"][0].startswith("MISSING: Claude Code doesn't list kit-canary")


def test_claude_that_says_nothing_is_an_error(fake_repo, program):
    program("claude", "sys.exit(1)\n")
    with pytest.raises(CoreError) as e:
        ops.session_contents("claude")
    assert e.value.code == "contents_failed"


def test_not_installed_is_an_error(fake_repo, monkeypatch):
    monkeypatch.setenv("PATH", "")
    with pytest.raises(CoreError) as e:
        ops.session_contents("claude")
    assert e.value.code == "not_installed"


def test_refusals(fake_repo):
    write_profile(fake_repo, "web", "kit-canary")
    for agent, profile, code in (("claude", "nope", "unknown_profile"), ("nobody", None, "unknown_agent")):
        with pytest.raises(CoreError) as e:
            ops.session_contents(agent, profile)
        assert e.value.code == code


def test_cli(fake_repo, nak, program):
    claude(program)
    code, out, _ = nak("run", "claude", "--contents")
    assert code == 0 and out.startswith("Skills from profile default (1)\n  kit-canary\n")
    assert json.loads(nak("run", "claude", "--contents", "--json")[1])["data"]["groups"]


@pytest.mark.live
def test_the_real_agent_lists_its_session(real_env, monkeypatch, tmp_path):
    """The real CLI, with an empty profile (so nothing of this repo is in it)."""
    import shutil
    for k, v in real_env.items():
        monkeypatch.setenv(k, v)
    if shutil.which("claude") is None:
        pytest.skip("claude isn't installed")
    repo = tmp_path / "live-repo"
    (repo / "core").mkdir(parents=True)
    (repo / "profiles").mkdir()
    (repo / "profiles" / "default.txt").write_text("")
    shutil.copy(Path(__file__).resolve().parents[2] / "targets.toml", repo / "targets.toml")
    monkeypatch.setenv("NAK_REPO", str(repo))
    monkeypatch.setenv("NAK_HOME", str(tmp_path / "home"))
    monkeypatch.chdir(tmp_path)
    d = ops.session_contents("claude")
    tools = {g["title"]: g["items"] for g in d["groups"]}["Tools built into Claude Code"]
    assert "Read" in tools, d

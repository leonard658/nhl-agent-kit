"""Sign-in status, with fake agent CLIs on a fake PATH (no real agent is run)."""
import json
import os
import sys
from pathlib import Path

import pytest

from nak.core import state, status


def fake_cli(bin_dir: Path, name: str, says: str, code: int, sleep: int = 0):
    bin_dir.mkdir(exist_ok=True)
    if sys.platform == "win32":
        wait = f"ping -n {sleep + 1} 127.0.0.1 >nul\n" if sleep else ""
        (bin_dir / f"{name}.cmd").write_text(f"@echo off\n{wait}echo {says}\nexit /b {code}\n")
    else:
        p = bin_dir / name
        p.write_text(f"#!/bin/sh\n{'sleep ' + str(sleep) if sleep else ''}\necho '{says}'\nexit {code}\n")
        p.chmod(0o755)


@pytest.fixture
def fake_path(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    keep = os.environ.get("SystemRoot", "")
    path = os.pathsep.join([str(bin_dir)] + ([str(Path(keep) / "System32")] if keep else ["/bin", "/usr/bin"]))
    monkeypatch.setenv("PATH", path)
    if sys.platform == "win32":
        monkeypatch.setenv("PATHEXT", ".COM;.EXE;.BAT;.CMD")
    return bin_dir


def agents(fake_repo):
    return state.load_agents(fake_repo)


def test_signed_in_signed_out_and_missing(fake_repo, fake_path):
    fake_cli(fake_path, "claude", "Login method: Claude Pro account", 0)
    fake_cli(fake_path, "codex", "Not logged in", 1)
    # agy not installed
    got = status.all_status(agents(fake_repo))
    assert (got["claude"].state, got["claude"].detail) == ("signed in", "Login method: Claude Pro account")
    assert (got["codex"].state, got["codex"].signed_in, got["codex"].detail) == ("signed out", False, "Not logged in")
    assert (got["antigravity"].state, got["antigravity"].installed, got["antigravity"].signed_in) == \
        ("not installed", False, None)


def test_agent_without_auth_command_is_unknown(fake_repo, fake_path):
    t = (fake_repo / "targets.toml").read_text()
    (fake_repo / "targets.toml").write_text(
        "\n".join(l for l in t.splitlines() if not l.startswith('auth         = "codex')))
    fake_cli(fake_path, "codex", "whatever", 0)
    s = status.agent_status(agents(fake_repo)["codex"])
    assert (s.state, s.detail) == ("unknown", "no auth command in targets.toml")


def test_auth_check_that_hangs_is_unknown(fake_repo, fake_path):
    fake_cli(fake_path, "codex", "Logged in", 0, sleep=5)
    s = status.agent_status(agents(fake_repo)["codex"], timeout=1)
    assert s.state == "unknown" and "didn't answer" in s.detail


def test_warning_lines_are_skipped_in_detail(fake_repo, fake_path):
    fake_cli(fake_path, "codex", "WARNING: proceeding", 0)
    s = status.agent_status(agents(fake_repo)["codex"])
    assert s.signed_in and s.detail == ""


def test_every_agent_in_targets_has_an_auth_command():
    for a in state.load_agents(Path(__file__).resolve().parents[2]).values():
        assert a.config.get("auth"), a.id


def test_nak_agents_command(nak, fake_repo, fake_home, fake_path):
    fake_cli(fake_path, "claude", "Login method: Claude Pro account", 0)
    fake_cli(fake_path, "codex", "Not logged in", 1)
    nak("apply", "--yes", "--mode", "copy")
    (fake_home / ".claude" / "skills" / "my-own-skill").mkdir()        # not nak's: not counted
    code, out, _ = nak("agents")
    assert code == 0
    lines = out.splitlines()
    assert lines[0].split() == ["AGENT", "STATUS", "LINKED", "SKILLS", "FOLDER", "DETAIL"]
    assert "signed in" in lines[1] and "1/1" in lines[1] and "~/.claude/skills" in lines[1]
    assert "signed out" in lines[2] and "Not logged in" in lines[2]
    assert "not installed" in lines[3]
    assert "Signing in is optional" in out
    code, out, _ = nak("agents", "--json")
    rows = {r["id"]: r for r in json.loads(out)["data"]["agents"]}
    assert rows["claude"]["signed_in"] is True and rows["codex"]["signed_in"] is False
    assert rows["antigravity"]["installed"] is False and rows["antigravity"]["linked"] == 1

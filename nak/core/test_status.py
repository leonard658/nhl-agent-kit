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


@pytest.mark.parametrize("says,code,signed_in,shown", [
    ("Login method: Claude Pro account", 0, True, "signed in"), ("Not logged in", 1, False, "signed out")])
def test_signed_in_and_signed_out(fake_repo, fake_path, says, code, signed_in, shown):
    fake_cli(fake_path, "claude", says, code)
    s = status.all_status(agents(fake_repo))["claude"]
    assert (s.state, s.installed, s.signed_in, s.detail) == (shown, True, signed_in, says)


def test_not_installed(fake_repo, fake_path):
    s = status.all_status(agents(fake_repo))["claude"]
    assert (s.state, s.installed, s.signed_in) == ("not installed", False, None)


def test_auth_check_that_hangs_is_unknown(fake_repo, fake_path):
    fake_cli(fake_path, "claude", "Logged in", 0, sleep=5)
    s = status.agent_status(agents(fake_repo)["claude"], timeout=1)
    assert s.state == "unknown" and "didn't answer" in s.detail


def test_warning_lines_are_skipped_in_detail(fake_repo, fake_path):
    fake_cli(fake_path, "claude", "WARNING: proceeding", 0)
    s = status.agent_status(agents(fake_repo)["claude"])
    assert s.signed_in and s.detail == ""


def test_nak_agents_command(nak, fake_repo, fake_home, fake_path):
    fake_cli(fake_path, "claude", "Login method: Claude Pro account", 0)
    nak("apply", "--yes", "--mode", "copy")
    (fake_home / ".claude" / "skills" / "my-own-skill").mkdir()        # not nak's: not counted
    code, out, _ = nak("agents")
    assert code == 0
    lines = out.splitlines()
    assert lines[0].split() == ["AGENT", "STATUS", "LINKED", "SKILLS", "FOLDER", "DETAIL"]
    assert "signed in" in lines[1] and "1/1" in lines[1] and "~/.claude/skills" in lines[1]
    assert len(lines) == 2
    code, out, _ = nak("agents", "--json")
    [row] = json.loads(out)["data"]["agents"]
    assert (row["id"], row["signed_in"], row["linked"]) == ("claude", True, 1)

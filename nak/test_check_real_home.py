"""nak-check-real-home's logic in a fake home, with stand-in agents (no real agent runs)."""
import os
from pathlib import Path

import pytest

from nak import check_real_home, liveproof
from nak.core import status as statusmod
from nak.core.status import AgentStatus

MARKER = check_real_home.MARKER


@pytest.fixture
def agents_world(fake_repo, fake_home, monkeypatch):
    """Stand-in agents that answer from whatever nak linked into the fake home."""
    folders = {"claude": fake_home / ".claude" / "skills", "codex": fake_home / ".agents" / "skills",
               "antigravity": fake_home / ".gemini" / "config" / "skills"}
    signed = {"claude": True, "codex": True, "antigravity": True}

    def fake_status(agents, env=None, timeout=0):
        return {a: AgentStatus(a, a, a, installed=signed[a] is not None, signed_in=signed[a] or (None if signed[a] is None else False),
                               detail="stand-in") for a in agents}

    def answer(agent):
        def run(prompt, cwd, env, *rest, **kw):
            here = os.path.lexists(folders[agent] / "kit-canary" / "SKILL.md")
            return liveproof.Evidence(reply=MARKER if here else "no such check", delivered=here,
                                      triggered=here, tool_calls=[])
        return run

    monkeypatch.setattr(statusmod, "all_status", fake_status)
    monkeypatch.setattr(liveproof, "claude", answer("claude"))
    monkeypatch.setattr(liveproof, "antigravity", answer("antigravity"))
    monkeypatch.setattr(liveproof, "codex", answer("codex"))
    monkeypatch.setattr(liveproof, "codex_home", lambda real, scratch: scratch)
    return signed


def run(tmp_path, *extra):
    return check_real_home.main(["--yes", "--no-pull", "--logs", str(tmp_path / "logs"), *extra])


def test_all_signed_in_passes_and_leaves_nothing(agents_world, fake_home, tmp_path, capsys):
    assert run(tmp_path) == 0
    out = capsys.readouterr().out
    assert "FAILURES: 0" in out and "at least one agent loaded the skill" in out
    assert not os.path.lexists(fake_home / ".claude" / "skills" / "kit-canary")


def test_signed_out_and_missing_agents_are_skipped(agents_world, tmp_path, capsys):
    agents_world["codex"] = False           # installed, signed out
    agents_world["antigravity"] = None      # not installed
    assert run(tmp_path) == 0
    out = capsys.readouterr().out
    assert "NOTE codex: signed out, skipped" in out
    assert "NOTE antigravity: not installed, skipped" in out
    assert "PASS claude: loaded kit-canary from its skill folder" in out
    assert "codex: loaded" not in out


def test_require_all_fails_on_a_skipped_agent(agents_world, tmp_path, capsys):
    agents_world["codex"] = False
    assert run(tmp_path, "--require-all") == 1
    assert "FAIL codex: signed out" in capsys.readouterr().out


def test_no_agent_signed_in_refuses_before_applying(agents_world, fake_home, tmp_path, capsys):
    for a in agents_world:
        agents_world[a] = False
    assert run(tmp_path) == 1
    assert "FAIL at least one agent is installed and signed in" in capsys.readouterr().out
    assert not (fake_home / ".claude").exists()


def test_an_agent_that_fails_to_load_fails_the_check_and_still_undoes(agents_world, fake_home, tmp_path,
                                                                      monkeypatch, capsys):
    monkeypatch.setattr(liveproof, "codex", lambda *a, **k: liveproof.Evidence(reply="nope"))
    assert run(tmp_path) == 1
    out = capsys.readouterr().out
    assert "FAIL codex: loaded kit-canary from its skill folder" in out
    assert not os.path.lexists(fake_home / ".agents" / "skills" / "kit-canary")      # undone anyway

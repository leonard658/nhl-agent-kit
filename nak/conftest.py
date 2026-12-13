"""Shared test setup for nak.

Every test gets a fake home (NAK_HOME, HOME and USERPROFILE all point into
tmp_path), so nothing can write to the real ~/.claude, ~/.codex or ~/.gemini.
As a second guard, the session fingerprints every real agent path named in
targets.toml before the run and fails the run if any of them changed.
"""
import hashlib
import os
import shutil
import tomllib
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
REAL_HOME = Path.home()
REAL_ENV = dict(os.environ)          # captured before any test changes it; live tests use it
GUARDED_KEYS = ("skills", "agents", "settings", "hooks", "mcp", "instructions")
# Subfolders the agents rewrite on their own during live runs, which nak never touches.
# ~/.claude/skills/synced: Claude Code's sync of skills from the claude.ai account.
GUARD_IGNORE = {REAL_HOME / ".claude" / "skills" / "synced"}


def _real_agent_paths() -> list[Path]:
    targets = tomllib.loads((REPO / "targets.toml").read_text(encoding="utf-8"))
    paths = set()
    for t in targets.values():
        for key in GUARDED_KEYS:
            v = t.get(key, "")
            if v.startswith("~/"):
                paths.add(REAL_HOME / v[2:])
    return sorted(paths)


def _fingerprint(p: Path) -> str:
    """Changes if anything at or under p is added, removed, retargeted or rewritten."""
    if p.is_symlink() or p.is_file():
        target = os.readlink(p) if p.is_symlink() else ""
        content = hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "dangling"
        return f"file:{target}:{content}"
    if p.is_dir():
        h = hashlib.sha256()
        for root, dirs, files in os.walk(p):            # doesn't follow symlinked dirs
            dirs[:] = sorted(d for d in dirs if Path(root, d) not in GUARD_IGNORE)
            for name in sorted(dirs + files):
                c = Path(root, name)
                st = c.lstat()
                link = os.readlink(c) if c.is_symlink() else ""
                h.update(f"{c.relative_to(p)}|{st.st_size}|{st.st_mtime_ns}|{link}\n".encode())
        return "dir:" + h.hexdigest()
    return "missing"


def pytest_sessionstart(session):
    session.config._nak_guard = {p: _fingerprint(p) for p in _real_agent_paths()}


def pytest_sessionfinish(session, exitstatus):
    before = getattr(session.config, "_nak_guard", {})
    changed = [p for p, fp in before.items() if _fingerprint(p) != fp]
    if changed:
        print("\nREAL AGENT PATHS CHANGED DURING TESTS:\n  " + "\n  ".join(map(str, changed)))
        session.exitstatus = 1


@pytest.fixture(autouse=True)
def fake_home(tmp_path, monkeypatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    for var in ("NAK_HOME", "HOME", "USERPROFILE"):
        monkeypatch.setenv(var, str(home))
    monkeypatch.delenv("NAK_REPO", raising=False)
    return home


@pytest.fixture
def fake_repo(tmp_path, monkeypatch) -> Path:
    """A minimal repo: the real targets.toml, kit-canary, empty global.md, default profile."""
    repo = tmp_path / "repo"
    (repo / "core").mkdir(parents=True)
    shutil.copy(REPO / "targets.toml", repo / "targets.toml")
    shutil.copytree(REPO / "core" / "kit-canary", repo / "core" / "kit-canary")
    (repo / "instructions").mkdir()
    (repo / "instructions" / "global.md").write_text("")
    (repo / "profiles").mkdir()
    (repo / "profiles" / "default.txt").write_text("kit-canary\n")
    monkeypatch.setenv("NAK_REPO", str(repo))
    return repo


@pytest.fixture
def nak(capsys):
    """Run the CLI in-process: nak("plan", "--json") -> (exit_code, stdout, stderr)."""
    from nak.cli import main

    def run(*argv: str):
        code = main(list(argv))
        out, err = capsys.readouterr()
        return code, out, err
    return run


@pytest.fixture
def real_env() -> dict:
    """The environment as it was before tests started (real home, so agents are signed in)."""
    return dict(REAL_ENV)

from pathlib import Path

from nak.core import paths


def test_home_follows_nak_home(fake_home):
    assert paths.home() == fake_home.resolve()


def test_expand_tilde_goes_to_fake_home(fake_home):
    assert paths.expand("~/.claude/skills") == fake_home.resolve() / ".claude" / "skills"
    assert paths.expand("~") == fake_home.resolve()


def test_nak_home_wins_over_the_os_home(tmp_path, monkeypatch):
    # fake_home points NAK_HOME and HOME/USERPROFILE at the same folder; split them so
    # code that reads the OS home instead of NAK_HOME is caught.
    other = tmp_path / "nak-home"
    monkeypatch.setenv("NAK_HOME", str(other))
    assert Path.home() != other.resolve()
    assert paths.home() == other.resolve()
    assert paths.expand("~/.gemini/GEMINI.md") == other.resolve() / ".gemini" / "GEMINI.md"


def test_expand_leaves_other_paths_alone():
    assert paths.expand("cli") == Path("cli")
    assert paths.expand("/etc/x") == Path("/etc/x")


def test_home_falls_back_to_real_home(monkeypatch, fake_home):
    monkeypatch.delenv("NAK_HOME")
    assert paths.home() == Path.home()          # HOME/USERPROFILE still point at the fake


def test_repo_root_default_is_this_checkout():
    assert (paths.repo_root() / "targets.toml").is_file()
    assert (paths.repo_root() / "nak" / "cli.py").is_file()


def test_repo_root_follows_nak_repo(fake_repo):
    assert paths.repo_root() == fake_repo.resolve()

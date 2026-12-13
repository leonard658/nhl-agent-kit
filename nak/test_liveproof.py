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

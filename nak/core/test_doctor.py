"""Global instructions, project scope, the snapshot and nak doctor."""
import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from nak.core import doctor


def j(nak, *a):
    code, out, err = nak(*a, "--json")
    return code, json.loads(out)


# ---------------------------------------------------------------- instructions/global.md

def test_empty_global_writes_nothing(fake_repo, fake_home, nak):
    assert nak("apply", "--yes")[0] == 0
    for f in (".claude/CLAUDE.md", ".codex/AGENTS.md", ".gemini/GEMINI.md"):
        assert not (fake_home / f).exists()


def test_global_reaches_each_agent_its_own_way(fake_repo, fake_home, nak):
    (fake_repo / "instructions" / "global.md").write_text("Be brief.\n")
    mine = fake_home / ".claude" / "CLAUDE.md"
    mine.parent.mkdir(parents=True)
    mine.write_text("# my notes\nuse tabs\n")
    before = mine.read_bytes()
    assert nak("apply", "--yes")[0] == 0
    g = (fake_repo / "instructions" / "global.md").resolve().as_posix()
    assert mine.read_text() == f"# my notes\nuse tabs\n@{g}\n"
    assert (fake_home / ".gemini" / "GEMINI.md").read_text() == f"@[global]({g})\n"
    codex = (fake_home / ".codex" / "AGENTS.md").read_text()
    assert "Be brief." in codex and codex.startswith("<!-- >>> nak: instructions/global.md")
    # changing the text: only Codex's copy changes (the others import the file)
    (fake_repo / "instructions" / "global.md").write_text("Be very brief.\n")
    code, body = j(nak, "plan")
    assert [Path(f["path"]).name for f in body["data"]["files"] if f["kind"] != "nak"] == ["AGENTS.md"]
    nak("apply", "--yes")
    assert "Be very brief." in (fake_home / ".codex" / "AGENTS.md").read_text()
    # emptied: nak's parts come out, the user's file stays as it was
    (fake_repo / "instructions" / "global.md").write_text("")
    nak("apply", "--yes")
    assert mine.read_bytes() == before
    assert not (fake_home / ".gemini" / "GEMINI.md").exists() and not (fake_home / ".codex" / "AGENTS.md").exists()


def test_codex_agents_md_of_the_users_keeps_its_text(fake_repo, fake_home, nak):
    a = fake_home / ".codex" / "AGENTS.md"
    a.parent.mkdir(parents=True)
    a.write_text("# mine\nrule one\n")
    (fake_repo / "instructions" / "global.md").write_text("Be brief.\n")
    nak("apply", "--yes")
    t = a.read_text()
    assert t.startswith("# mine\nrule one\n") and "Be brief." in t
    nak("undo")
    assert a.read_text() == "# mine\nrule one\n"


# ---------------------------------------------------------------- project scope

def project(tmp_path):
    p = tmp_path / "work" / "proj"
    (p / ".git").mkdir(parents=True)
    (p / ".claude" / "skills" / "proj-skill").mkdir(parents=True)
    (p / ".claude" / "skills" / "proj-skill" / "SKILL.md").write_text("---\nname: proj-skill\ndescription: x\n---\n")
    (p / ".agents" / "skills" / "shared").mkdir(parents=True)
    (p / ".agents" / "skills" / "shared" / "SKILL.md").write_text("---\nname: shared\ndescription: x\n---\n")
    (p / ".agents" / "agents").mkdir()
    (p / ".agents" / "agents" / "helper.md").write_text("x")
    (p / ".mcp.json").write_text(json.dumps({"mcpServers": {"db": {"command": "x"}}}))
    (p / "AGENTS.md").write_text("rules")
    (p / "sub").mkdir()
    return p


def test_project_items_and_nak_list(fake_repo, tmp_path, nak, monkeypatch):
    p = project(tmp_path)
    monkeypatch.chdir(p / "sub")
    code, body = j(nak, "list")
    rows = {(r["name"], tuple(r["agents"])) for r in body["data"]["project"]}
    assert rows == {("proj-skill", ("claude",)), ("shared", ("codex", "antigravity"))}
    assert body["data"]["project_root"] == str(p.resolve())
    code, out, _ = nak("list")
    assert "[project]" in out and "proj-skill" in out
    from nak.core import ops
    kinds = {(r["kind"], r["name"]) for r in ops.context()["rows"] if r["source"] == "project"}
    assert {("role", "helper"), ("mcp", "db"), ("instructions", "AGENTS.md")} <= kinds


def test_no_project_outside_a_repo(fake_repo, tmp_path, nak, monkeypatch):
    (tmp_path / "loose").mkdir()
    monkeypatch.chdir(tmp_path / "loose")
    assert j(nak, "list")[1]["data"]["project"] == []


def test_project_never_written(fake_repo, tmp_path, nak, monkeypatch):
    p = project(tmp_path)
    monkeypatch.chdir(p)
    before = sorted((str(f), f.stat().st_mtime_ns) for f in p.rglob("*"))
    nak("apply", "--yes")
    assert sorted((str(f), f.stat().st_mtime_ns) for f in p.rglob("*")) == before


# ---------------------------------------------------------------- snapshot

def test_apply_and_undo_write_the_snapshot(fake_repo, fake_home, nak):
    assert doctor.read_snapshot() is None
    nak("apply", "--yes")
    s = doctor.read_snapshot()
    assert s["profile"] == "default" and s["linked"]["claude"] == ["kit-canary"] and s["repo"] == str(fake_repo.resolve())
    nak("undo")
    assert doctor.read_snapshot()["linked"]["claude"] == []


# ---------------------------------------------------------------- doctor

def checks(nak, *mode):
    code, body = j(nak, "doctor", *mode)
    return code, {(c["name"], c["level"]) for c in body["data"]["checks"]}, body["data"]


def test_doctor_clean_after_apply(fake_repo, nak):
    nak("apply", "--yes")
    code, got, d = checks(nak, "--quick")
    assert code == 0 and d["ok"]
    for name in ("repo", "plan", "drift", "prompt", "vendor", "usage"):
        assert (name, "ok") in got, got
    assert not any(n == "agents" for n, _ in got)                      # quick skips the agent CLIs


def test_doctor_pending_and_drift(fake_repo, fake_home, nak):
    code, got, _ = checks(nak, "--quick")
    assert ("plan", "warn") in got and ("drift", "warn") in got            # nothing applied, no snapshot
    nak("apply", "--yes")
    import os
    import shutil
    from nak.core import plan
    link = fake_home / ".claude" / "skills" / "kit-canary"
    if link.is_symlink() or os.path.isjunction(link):
        plan._remove_link(link)
    else:
        shutil.rmtree(link)                                               # copy mode
    code, body = j(nak, "doctor", "--quick")
    msgs = [c["message"] for c in body["data"]["checks"] if c["name"] == "drift"]
    assert any("kit-canary removed" in m for m in msgs)


def test_doctor_file_drift(fake_repo, fake_home, nak):
    (fake_repo / "builtins.toml").write_text('[claude]\noverrides = { "x" = "off" }\n')
    nak("apply", "--yes")
    s = fake_home / ".claude" / "settings.json"
    s.write_text(s.read_text().replace('"off"', '"on"'))
    code, body = j(nak, "doctor", "--quick")
    assert any(c["name"] == "drift" and "settings.json changed" in c["message"] for c in body["data"]["checks"])


def test_doctor_errors_exit_1(fake_repo, nak):
    (fake_repo / "profiles" / "default.txt").write_text("no-such-skill\n")
    code, got, d = checks(nak, "--quick")
    assert code == 1 and ("repo", "error") in got and not d["ok"]
    code, out, _ = nak("doctor", "--quick")
    assert "FAIL" in out


def test_doctor_prompt_keys(fake_repo, fake_home, nak):
    s = fake_home / ".claude" / "settings.json"
    s.parent.mkdir(parents=True)
    s.write_text('{"outputStyle": "Concise"}')
    c = fake_home / ".codex" / "config.toml"
    c.parent.mkdir(parents=True)
    c.write_text('model_instructions_file = "x.md"\n')
    code, body = j(nak, "doctor", "--quick")
    msgs = [x["message"] for x in body["data"]["checks"] if x["name"] == "prompt"]
    assert any("outputStyle" in m for m in msgs) and any("model_instructions_file" in m for m in msgs)
    assert code == 0                                                      # warnings, not errors


def test_doctor_vendor_hash(fake_repo, nak):
    from nak.core import lock
    d = fake_repo / "vendor" / "acme" / "v"
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text("---\nname: v\ndescription: x\n---\n")
    lock.write(fake_repo, {"v": lock.Entry("v", "s", "p", "r", "sha256:0", "acme")})
    code, got, _ = checks(nak, "--quick")
    assert code == 1 and ("vendor", "error") in got


def test_doctor_unused_skills(fake_repo, fake_home):
    from nak.core import state
    st = state.load()
    log = fake_home / ".local" / "state" / "nak" / "usage.jsonl"
    log.parent.mkdir(parents=True)
    now = datetime(2027, 6, 1, tzinfo=timezone.utc)
    old = (now - timedelta(days=90)).strftime("%Y-%m-%dT%H:%M:%SZ")
    log.write_text(json.dumps({"time": old, "agent": "claude", "skill": "kit-canary"}) + "\n")
    out = []
    doctor._usage_checks(st, out, now)
    assert out[0].level == "warn" and "kit-canary" in out[0].message
    recent = (now - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
    log.write_text(log.read_text() + json.dumps({"time": recent, "agent": "claude", "skill": "kit-canary"}) + "\n")
    out = []
    doctor._usage_checks(st, out, now)
    assert out[0].level == "ok"
    log.write_text(json.dumps({"time": recent, "agent": "claude", "skill": "x"}) + "\n")
    out = []
    doctor._usage_checks(st, out, now)
    assert "too early" in out[0].message


def test_doctor_ci_checks_listings(fake_repo, nak, monkeypatch):
    nak("apply", "--yes")
    monkeypatch.setattr(doctor, "_claude_lists", lambda cwd, env: ["kit-canary", "simplify"])
    monkeypatch.setattr(doctor, "_codex_lists", lambda cwd, env: [])
    monkeypatch.setattr(doctor, "_agent_checks", lambda st, snap, out: None)
    code, body = j(nak, "doctor", "--ci")
    ci = [c for c in body["data"]["checks"] if c["name"] == "ci"]
    assert code == 1
    assert any(c["level"] == "ok" and "Claude Code lists all 1" in c["message"] for c in ci)
    assert any(c["level"] == "error" and "Codex doesn't list kit-canary" in c["message"] for c in ci)
    assert any(c["level"] == "warn" and "Antigravity" in c["message"] for c in ci)


def test_project_search_stops_at_home(fake_repo, fake_home, tmp_path, monkeypatch):
    """A .git above home (or anywhere above it) never makes a folder inside home a project."""
    (tmp_path / ".git").mkdir()                       # tmp_path holds fake_home
    (fake_home / "notes").mkdir()
    from nak.core import project
    assert project.root(fake_home / "notes") is None



def test_doctor_mcp_sign_in_and_plugin_clash(fake_repo, fake_home, nak):
    (fake_repo / "mcp.yaml").write_text("gh:\n  url: https://example.com/mcp\nk:\n  url: https://x/mcp\n  token_env: K\n")
    clash = fake_home / ".claude" / "plugins" / "cache" / "m" / "p" / "1.0" / "skills" / "kit-canary"
    clash.mkdir(parents=True)
    (clash / "SKILL.md").write_text("x")
    code, body = j(nak, "doctor", "--quick")
    msgs = {c["name"]: c["message"] for c in body["data"]["checks"] if c["name"] in ("mcp",)}
    assert "sign in once per agent for gh " in msgs["mcp"] and " k " not in msgs["mcp"]
    plug = [c for c in body["data"]["checks"] if c["name"] == "plugins"]
    assert plug[0]["level"] == "warn" and "kit-canary" in plug[0]["message"]


def test_context_lists_mcp(fake_repo, nak):
    (fake_repo / "mcp.yaml").write_text("gh:\n  url: https://example.com/mcp\n  agents: [codex]\n")
    from nak.core import ops
    rows = [(r["agent"], r["kind"], r["name"]) for r in ops.context()["rows"] if r["kind"] == "mcp"]
    assert rows == [("codex", "mcp", "gh")]

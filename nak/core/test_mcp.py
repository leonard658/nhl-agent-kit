"""mcp.yaml and plugins.toml through plan / apply / undo, with a fake agent CLI.
(The real CLIs run in nak/test_live_mcp_plugins.py.)"""
import json
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from nak.core import commands, mcp

REPO = Path(__file__).resolve().parents[2]


class FakeCLI:
    """Plays claude / codex / agy: records each command and changes the files their real
    CLIs change, so nak's 'what's there now' reads see the result."""
    def __init__(self, home: Path):
        self.home, self.calls, self.envs, self.fail = home, [], [], None

    def __call__(self, argv, env):
        self.calls.append(argv)
        self.envs.append(env)
        if self.fail and self.fail in " ".join(argv):
            return subprocess.CompletedProcess(argv, 1, "", "boom")
        cli, rest = argv[0], argv[1:]
        if cli == "claude" and rest[:2] == ["mcp", "add-json"]:
            self._json(self.home / ".claude" / ".claude.json", ["mcpServers", rest[4]], json.loads(rest[5]))
        elif cli == "claude" and rest[:2] == ["mcp", "remove"]:
            self._json(self.home / ".claude" / ".claude.json", ["mcpServers", rest[4]], None)
        elif cli == "claude" and rest[:3] == ["plugin", "marketplace", "add"]:
            self._json(self.home / ".claude" / "plugins" / "known_marketplaces.json", ["kit-market"], {"source": rest[3]})
        elif cli == "claude" and rest[:3] == ["plugin", "marketplace", "remove"]:
            self._json(self.home / ".claude" / "plugins" / "known_marketplaces.json", [rest[3]], None)
        elif cli == "claude" and rest[:2] == ["plugin", "install"]:
            self._json(self.home / ".claude" / "settings.json", ["enabledPlugins", rest[2]], True)
        elif cli == "claude" and rest[:2] == ["plugin", "uninstall"]:
            self._json(self.home / ".claude" / "settings.json", ["enabledPlugins", rest[2]], None)
        elif cli == "agy" and rest[:2] == ["plugin", "install"]:
            (self.home / ".gemini" / "config" / "plugins" / Path(rest[2]).name).mkdir(parents=True)
        elif cli == "agy" and rest[:2] == ["plugin", "uninstall"]:
            (self.home / ".gemini" / "config" / "plugins" / rest[2]).rmdir()
        return subprocess.CompletedProcess(argv, 0, "ok", "")

    @staticmethod
    def _json(f: Path, keys, value):
        f.parent.mkdir(parents=True, exist_ok=True)
        d = json.loads(f.read_text()) if f.is_file() else {}
        cur = d
        for k in keys[:-1]:
            cur = cur.setdefault(k, {})
        if value is None:
            cur.pop(keys[-1], None)
        else:
            cur[keys[-1]] = value
        f.write_text(json.dumps(d))


@pytest.fixture
def cli(fake_home, monkeypatch):
    f = FakeCLI(fake_home)
    monkeypatch.setattr(commands, "run_argv", f)
    return f


def setup_mcp(repo, text):
    (repo / "mcp").mkdir(exist_ok=True)
    (repo / "mcp" / "kit-echo.py").write_text((REPO / "mcp" / "kit-echo.py").read_text())
    (repo / "mcp.yaml").write_text(text)


ECHO = "kit-echo:\n  script: kit-echo.py\n  approve: true\n"


def j(nak, *a):
    code, out, err = nak(*a, "--json")
    return code, json.loads(out)


def test_each_agent_gets_the_server_its_way(fake_repo, fake_home, cli, nak):
    setup_mcp(fake_repo, ECHO)
    code, body = j(nak, "plan")
    assert [(c["agent"], c["kind"], c["name"], c["action"]) for c in body["data"]["commands"]] == \
        [("claude", "mcp", "kit-echo", "add")]
    code, out, err = nak("apply", "--yes")
    assert code == 0, out + err
    script = (fake_repo / "mcp" / "kit-echo.py").resolve().as_posix()
    add = cli.calls[0]
    assert cli.envs[0] == {"CLAUDE_CONFIG_DIR": str(fake_home / ".claude")}   # never the real home
    assert add[:6] == ["claude", "mcp", "add-json", "--scope", "user", "kit-echo"]
    assert json.loads(add[6]) == {"type": "stdio", "command": Path(sys.executable).as_posix(), "args": [script]}
    s = json.loads((fake_home / ".claude" / "settings.json").read_text())
    assert s["permissions"]["allow"] == ["mcp__kit-echo"]                       # approve
    c = tomllib.loads((fake_home / ".codex" / "config.toml").read_text())
    assert c["mcp_servers"]["kit-echo"] == {"command": Path(sys.executable).as_posix(), "args": [script],
                                            "default_tools_approval_mode": "approve"}
    a = json.loads((fake_home / ".gemini" / "config" / "mcp_config.json").read_text())
    assert a["mcpServers"]["kit-echo"] == {"command": Path(sys.executable).as_posix(), "args": [script]}
    assert j(nak, "plan")[1]["data"]["commands"] == []                          # applied: nothing left


def test_undo_runs_the_inverse_command(fake_repo, fake_home, cli, nak):
    setup_mcp(fake_repo, ECHO)
    nak("apply", "--yes")
    assert nak("undo")[0] == 0
    assert cli.calls[-1] == ["claude", "mcp", "remove", "--scope", "user", "kit-echo"]
    assert "kit-echo" not in json.loads((fake_home / ".claude" / ".claude.json").read_text())["mcpServers"]
    assert not (fake_home / ".codex" / "config.toml").exists()
    assert not commands.owned_file().exists()


def test_removed_from_repo_is_removed_and_changed_is_replaced(fake_repo, fake_home, cli, nak):
    setup_mcp(fake_repo, ECHO)
    nak("apply", "--yes")
    setup_mcp(fake_repo, ECHO + "  args: [--loud]\n")
    code, body = j(nak, "plan")
    assert [c["action"] for c in body["data"]["commands"]] == ["replace"]
    nak("apply", "--yes")
    assert cli.calls[-2][:3] == ["claude", "mcp", "remove"] and cli.calls[-1][:3] == ["claude", "mcp", "add-json"]
    (fake_repo / "mcp.yaml").unlink()
    nak("apply", "--yes")
    assert cli.calls[-1] == ["claude", "mcp", "remove", "--scope", "user", "kit-echo"]
    assert "mcp_servers" not in (fake_home / ".codex" / "config.toml").read_text() \
        if (fake_home / ".codex" / "config.toml").exists() else True


def test_server_of_the_users_is_a_conflict(fake_repo, fake_home, cli, nak):
    FakeCLI._json(fake_home / ".claude" / ".claude.json", ["mcpServers", "kit-echo"], {"command": "mine"})
    setup_mcp(fake_repo, ECHO)
    code, body = j(nak, "plan")
    assert body["data"]["commands"] == [] and "nak didn't add it" in body["data"]["cmd_conflicts"][0]["message"]
    nak("apply", "--yes")
    assert cli.calls == []


def test_failed_command_stops_and_undo_reverts_the_rest(fake_repo, fake_home, cli, nak):
    setup_mcp(fake_repo, ECHO)
    cli.fail = "add-json"
    code, out, err = nak("apply", "--yes")
    assert code == 1 and "failed" in err
    assert (fake_home / ".codex" / "config.toml").is_file()                     # files before commands were written
    cli.fail = None
    assert nak("undo")[0] == 0
    assert not (fake_home / ".codex" / "config.toml").exists()


def test_tokens_are_names_and_antigravity_skips_them(fake_repo, fake_home, cli, nak):
    setup_mcp(fake_repo, "gh:\n  url: https://example.com/mcp\n  token_env: GH_PAT\n  tools: [search]\n")
    code, out, err = nak("apply", "--yes")
    assert "can't take a token" in err
    spec = json.loads(cli.calls[0][6])
    assert spec == {"type": "http", "url": "https://example.com/mcp", "headers": {"Authorization": "Bearer ${GH_PAT}"}}
    c = tomllib.loads((fake_home / ".codex" / "config.toml").read_text())["mcp_servers"]["gh"]
    assert c == {"url": "https://example.com/mcp", "bearer_token_env_var": "GH_PAT", "enabled_tools": ["search"]}
    assert not (fake_home / ".gemini" / "config" / "mcp_config.json").exists()


@pytest.mark.parametrize("text,msg", [
    ("x:\n  command: a\n  url: b\n", "exactly one of"),
    ("x:\n  url: b\n  token_env: ghp_abc123\n", "NAME of an environment variable"),
    ("x:\n  command: a\n  env: {API_TOKEN: secret}\n", "looks like a secret"),
    ("x:\n  script: ../targets.toml\n", "must be inside mcp/"),
    ("x:\n  command: a\n  colour: red\n", "unknown key"),
    ("x:\n  command: a\n  token_env: X\n", "token_env goes with url"),
])
def test_bad_mcp_yaml(fake_repo, cli, nak, text, msg):
    setup_mcp(fake_repo, text)
    code, out, err = nak("plan")
    assert code == 1 and msg in err


def test_session_mcp(fake_repo, cli, nak):
    setup_mcp(fake_repo, ECHO)
    (fake_repo / "profiles" / "with-mcp.toml").write_text('skills = []\nmcp = ["kit-echo"]\n')
    code, body = j(nak, "run", "claude", "--profile", "with-mcp", "--dry-run")
    cmd = body["data"]["command"]
    assert code == 0 and cmd[cmd.index("--mcp-config") + 1].endswith("mcp.json")
    code, body = j(nak, "run", "codex", "--profile", "with-mcp", "--dry-run")
    assert any(a.startswith("mcp_servers.kit-echo.command=") for a in body["data"]["command"])
    assert 'mcp_servers.kit-echo.default_tools_approval_mode="approve"' in body["data"]["command"]
    code, body = j(nak, "run", "antigravity", "--profile", "with-mcp", "--dry-run")
    assert body["error"]["code"] == "session_unsupported"
    (fake_repo / "profiles" / "bad.toml").write_text('skills = []\nmcp = ["nope"]\n')
    assert j(nak, "run", "claude", "--profile", "bad", "--dry-run")[1]["error"]["code"] == "unknown_mcp"


def test_session_mcp_file_written_on_start(fake_repo, cli, fake_home, monkeypatch):
    from nak.core import ops, session
    setup_mcp(fake_repo, ECHO)
    (fake_repo / "profiles" / "with-mcp.toml").write_text('skills = []\nmcp = ["kit-echo"]\n')
    monkeypatch.setattr(session, "command", lambda a, s, extra: ["true"])
    monkeypatch.setattr(subprocess, "run", lambda cmd, **k: subprocess.CompletedProcess(cmd, 0))
    d = ops.run("claude", "with-mcp")
    f = Path(d["session_dir"]) / "mcp.json"
    assert json.loads(f.read_text())["mcpServers"]["kit-echo"]["type"] == "stdio"


# ---------------------------------------------------------------- plugins

PLUGINS = '''[claude]
marketplaces = { kit-market = "C:/somewhere/kit-market" }
plugins = ["kit-plugin@kit-market"]

[antigravity]
plugins = ["C:/somewhere/kit-plugin"]
'''


def test_plugins_installed_and_undone(fake_repo, fake_home, cli, nak):
    (fake_repo / "plugins.toml").write_text(PLUGINS)
    code, out, err = nak("apply", "--yes")
    assert code == 0, out + err
    assert ["claude", "plugin", "marketplace", "add", "C:/somewhere/kit-market"] in cli.calls
    assert ["claude", "plugin", "install", "kit-plugin@kit-market"] in cli.calls
    assert not [c for c in cli.calls if c[0] == "agy"]          # agy can't be redirected: see below
    assert cli.calls.index(["claude", "plugin", "marketplace", "add", "C:/somewhere/kit-market"]) < \
        cli.calls.index(["claude", "plugin", "install", "kit-plugin@kit-market"])     # marketplace first
    assert json.loads(nak("plan", "--json")[1])["data"]["commands"] == []
    nak("undo")
    assert cli.calls[-1] == ["claude", "plugin", "marketplace", "remove", "kit-market"]   # reverse order
    assert not [c for c in cli.calls if c[0] == "agy"]


def test_agy_plugin_never_runs_with_nak_home(fake_repo, fake_home, cli, nak):
    """`agy plugin install` ignores NAK_HOME and writes the real ~/.gemini (it once installed a
    fixture plugin there during a live run), so with NAK_HOME set it's a conflict, never run."""
    (fake_repo / "plugins.toml").write_text('[antigravity]\nplugins = ["C:/somewhere/kit-plugin"]\n')
    code, body = j(nak, "plan")
    assert body["data"]["commands"] == []
    [c] = body["data"]["cmd_conflicts"]
    assert (c["agent"], c["kind"], c["name"]) == ("antigravity", "plugin", "kit-plugin")
    assert "can't be pointed at NAK_HOME" in c["message"]
    code, out, err = nak("apply", "--yes")
    assert code == 0, out + err
    assert "can't be pointed at NAK_HOME" in out
    assert cli.calls == []
    assert not commands.owned_file().exists()                    # nothing recorded as added


def test_a_command_that_would_reach_the_real_home_is_refused(fake_home, cli):
    """The last guard, for anything that gets past the plan (an old journal entry, a new CLI)."""
    for env in ({}, {"CODEX_HOME": str(fake_home.parent / "elsewhere")}):
        with pytest.raises(commands.CommandError) as e:
            commands._run_all([["agy", "plugin", "install", "x"]], env)
        assert e.value.code == "real_home"
    assert cli.calls == []
    commands._run_all([["codex", "plugin", "add", "p@m"]], {"CODEX_HOME": str(fake_home / ".codex")})
    assert cli.calls == [["codex", "plugin", "add", "p@m"]]


def test_without_nak_home_every_command_may_run(monkeypatch):
    monkeypatch.delenv("NAK_HOME")
    assert commands.redirected({})


@pytest.mark.parametrize("text,msg", [
    ('[claude]\nplugins = ["no-marketplace"]\n', "must be plugin@marketplace"),
    ('[claude]\nplugins = "x"\n', "plugins is a list"),
    ('[claude]\nextra = 1\n', "takes marketplaces"),
])
def test_bad_plugins_toml(fake_repo, cli, nak, text, msg):
    (fake_repo / "plugins.toml").write_text(text)
    code, out, err = nak("plan")
    assert code == 1 and msg in err


def test_ops_plugins_rows(fake_repo, fake_home):
    """ops.plugins(): declared marketplaces and plugins with what each agent has now."""
    from nak.core import ops
    (fake_repo / "plugins.toml").write_text(PLUGINS)
    rows = {(r["agent"], r["kind"], r["name"]): r for r in ops.plugins()["plugins"]}
    assert rows[("claude", "marketplace", "kit-market")]["status"] == "pending"
    assert rows[("claude", "plugin", "kit-plugin@kit-market")]["status"] == "pending"
    assert rows[("claude", "plugin", "kit-plugin@kit-market")]["add"] == ["claude plugin install kit-plugin@kit-market"]
    assert rows[("antigravity", "plugin", "kit-plugin")]["status"] == "blocked"   # agy can't be redirected
    d = fake_home / ".claude"
    (d / "plugins").mkdir(parents=True)
    (d / "plugins" / "known_marketplaces.json").write_text('{"kit-market": {}}')
    (d / "settings.json").write_text('{"enabledPlugins": {"kit-plugin@kit-market": true, "other@x": true, "off@x": false}}')
    rows = {(r["agent"], r["kind"], r["name"]): r["status"] for r in ops.plugins()["plugins"]}
    assert rows[("claude", "marketplace", "kit-market")] == "installed"
    assert rows[("claude", "plugin", "kit-plugin@kit-market")] == "installed"
    assert rows[("claude", "plugin", "other@x")] == "extra"
    assert ("claude", "plugin", "off@x") not in rows


def test_ops_plugins_without_plugins_toml(fake_repo):
    from nak.core import ops
    assert ops.plugins()["plugins"] == []

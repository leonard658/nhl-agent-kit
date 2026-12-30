"""MCP servers: mcp.yaml -> each agent's config, and per-session servers for nak run.

    mcp.yaml
    kit-echo:
      script: kit-echo.py         # in mcp/: run with nak's Python   (or command + args)
    github:
      url: https://api.githubcopilot.com/mcp/
      token_env: GITHUB_MCP_PAT   # the env var holding the token: a name, never the value
      tools: [search_code]        # optional, a wish: Claude Code can't limit them (the plan says so)
    context7:
      command: npx
      args: ["-y", "@upstash/context7-mcp"]
      env_vars: [CONTEXT7_KEY]    # names passed through from the environment
      approve: true               # its tools run without asking
      agents: [claude]            # optional: default every agent
      enabled: false              # optional: listed, not written

Claude Code (targets.toml `mcp` = "cli") takes them through `claude mcp add-json --scope user`
/ `claude mcp remove`: command steps, because ~/.claude.json is a busy state file. approve
adds mcp__<server> to settings.json permissions.allow.
"""
from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from nak.core import paths
from nak.core.state import Problem, State

KEYS = ("script", "command", "args", "env", "env_vars", "url", "token_env", "tools", "approve", "agents", "enabled")
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")


@dataclass
class Server:
    name: str
    command: str | None = None
    args: list[str] = field(default_factory=list)
    env: dict = field(default_factory=dict)
    env_vars: list[str] = field(default_factory=list)
    url: str | None = None
    token_env: str | None = None
    tools: list[str] | None = None
    approve: bool = False
    agents: list[str] | None = None
    enabled: bool = True


def load_servers(repo: Path, problems: list[Problem]) -> list[Server]:
    import yaml
    f = repo / "mcp.yaml"
    if not f.is_file():
        return []
    try:
        data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        problems.append(Problem("error", "bad_mcp", f"mcp.yaml: {e}", f))
        return []
    if not isinstance(data, dict):
        problems.append(Problem("error", "bad_mcp", "mcp.yaml must map server names to settings", f))
        return []
    out = []
    for name, s in data.items():
        where = f"mcp.yaml {name}"
        err = None
        if not isinstance(name, str) or not NAME.match(name):
            err = "server names are letters, digits, - and _"
        elif not isinstance(s, dict):
            err = "must be a mapping"
        elif sorted(set(s) - set(KEYS)):
            err = f"unknown key(s) {', '.join(sorted(set(s) - set(KEYS)))}"
        elif sum(1 for k in ("script", "command", "url") if s.get(k)) != 1:
            err = "needs exactly one of script, command or url"
        elif any(not isinstance(v, str) or not v for v in s.get("args") or []) or \
                not isinstance(s.get("env", {}), dict) or \
                any(not isinstance(v, str) or not re.match(r"^[A-Z_][A-Z0-9_]*$", v) for v in s.get("env_vars") or []):
            err = "args must be strings, env a mapping, env_vars variable names"
        elif s.get("token_env") is not None and not s.get("url"):
            err = "token_env goes with url"
        elif s.get("token_env") is not None and not re.match(r"^[A-Z_][A-Z0-9_]*$", str(s["token_env"])):
            err = "token_env is the NAME of an environment variable, never the token"
        if err is None and s.get("env"):
            secretish = [k for k, v in s["env"].items() if re.search(r"(?i)token|secret|key|password", k)]
            if secretish:
                err = f"env {', '.join(secretish)} looks like a secret; use env_vars (names only) instead"
        if err is None and s.get("script"):
            script = (repo / "mcp" / s["script"]).resolve()
            if not script.is_relative_to((repo / "mcp").resolve()) or not script.is_file():
                err = f"script mcp/{s['script']} not found (it must be inside mcp/)"
        if err:
            problems.append(Problem("error", "bad_mcp", f"{where}: {err}", f))
            continue
        cmd, args = s.get("command"), list(s.get("args") or [])
        if s.get("script"):
            cmd, args = Path(sys.executable).as_posix(), [(repo / "mcp" / s["script"]).resolve().as_posix(), *args]
        out.append(Server(name, cmd, args, dict(s.get("env") or {}), list(s.get("env_vars") or []), s.get("url"),
                          s.get("token_env"), s.get("tools"), bool(s.get("approve")), s.get("agents"),
                          s.get("enabled", True)))
    return out


# ---------------------------------------------------------------- Claude Code's form

def claude_json(s: Server) -> dict:
    if s.url:
        d = {"type": "http", "url": s.url}
        if s.token_env:
            d["headers"] = {"Authorization": f"Bearer ${{{s.token_env}}}"}
        return d
    d = {"type": "stdio", "command": s.command, "args": s.args}
    env = dict(s.env) | {v: f"${{{v}}}" for v in s.env_vars}
    if env:
        d["env"] = env
    return d


def claude_env() -> dict:
    """Where `claude mcp` reads and writes: the scratch config folder when nak runs with
    NAK_HOME (tests, dry runs), else Claude Code's default."""
    if os.environ.get("NAK_HOME"):
        return {"CLAUDE_CONFIG_DIR": str(paths.home() / ".claude")}
    return {}


def claude_state_file() -> Path:
    if os.environ.get("NAK_HOME"):
        return paths.home() / ".claude" / ".claude.json"
    if os.environ.get("CLAUDE_CONFIG_DIR"):
        return Path(os.environ["CLAUDE_CONFIG_DIR"]) / ".claude.json"
    return paths.home() / ".claude.json"


def claude_present() -> set[str] | None:
    f = claude_state_file()
    if not f.is_file():
        return set()
    try:
        return set((json.loads(f.read_text(encoding="utf-8-sig")).get("mcpServers") or {}))
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------- wants

def mcp_wants(st: State, problems: list[Problem], out: dict):
    from nak.core.commands import CmdWant
    from nak.core.files import JsonWant
    servers = [s for s in load_servers(st.repo, problems) if s.enabled]
    for agent_id, agent in st.agents.items():
        mine = [s for s in servers if s.agents is None or agent_id in s.agents]
        allow = []
        for s in mine:
            spec = claude_json(s)
            out["cmd_wants"].append(CmdWant(agent_id, "mcp", s.name, spec,
                                            add=[[agent.cli, "mcp", "add-json", "--scope", "user", s.name,
                                                  json.dumps(spec)]],
                                            remove=[[agent.cli, "mcp", "remove", "--scope", "user", s.name]],
                                            env=claude_env(),
                                            note="takes effect in new sessions" if not s.tools else
                                            f"Claude Code can't limit an MCP server's tools; {s.name} exposes all of them"))
            if s.approve:
                allow.append(f"mcp__{s.name}")
        if allow:
            out["json_wants"].append(JsonWant(agent.paths["settings"], agent_id,
                                              items=[(("permissions", "allow"), a) for a in allow], what="MCP approval"))


# ---------------------------------------------------------------- one session (nak run)

def session_config(st: State, names: list[str]) -> dict:
    """What --mcp-config reads to give one session these servers."""
    from nak.core.errors import CoreError
    servers = {s.name: s for s in load_servers(st.repo, [])}
    unknown = [n for n in names if n not in servers]
    if unknown:
        raise CoreError("unknown_mcp", f"no MCP server {', '.join(unknown)} in mcp.yaml")
    return {"mcpServers": {n: claude_json(servers[n]) for n in names}}

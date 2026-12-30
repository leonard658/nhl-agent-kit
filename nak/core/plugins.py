"""Plugins: plugins.toml -> each agent's own plugin commands. Plugins aren't vendored:
they're the agent's own bundles, so nak runs the agent's CLI to match the file.

    plugins.toml
    [claude]
    marketplaces = { kit-market = "C:/path/or/owner-repo-or-URL" }   # name = source
    plugins      = ["kit-plugin@kit-market"]

Claude Code (targets.toml `plugins` = "claude-cli"): claude plugin marketplace add|remove,
claude plugin install|uninstall. What's present is read from <config>/plugins/
known_marketplaces.json and settings.json enabledPlugins.

Each is a command step (nak/core/commands.py): nak removes only what it added.
"""
from __future__ import annotations

import json
import os
import tomllib
from pathlib import Path

from nak.core import paths
from nak.core.state import Problem, State


def _load(repo: Path, problems: list[Problem]) -> dict:
    f = repo / "plugins.toml"
    if not f.is_file():
        return {}
    try:
        data = tomllib.loads(f.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        problems.append(Problem("error", "bad_plugins", f"plugins.toml: {e}", f))
        return {}
    return data


def _claude_dir() -> Path:
    if os.environ.get("NAK_HOME"):
        return paths.home() / ".claude"
    return Path(os.environ["CLAUDE_CONFIG_DIR"]) if os.environ.get("CLAUDE_CONFIG_DIR") else paths.home() / ".claude"


def _env() -> dict:
    return {"CLAUDE_CONFIG_DIR": str(paths.home() / ".claude")} if os.environ.get("NAK_HOME") else {}


def plugin_wants(st: State, problems: list[Problem], out: dict):
    from nak.core.commands import CmdWant
    data = _load(st.repo, problems)
    for agent_id, sec in data.items():
        where = f"plugins.toml [{agent_id}]"
        if agent_id not in st.agents:
            problems.append(Problem("warning", "unknown_agent", f"{where}: no such agent in targets.toml; ignored"))
            continue
        if not isinstance(sec, dict) or sorted(set(sec) - {"marketplaces", "plugins"}):
            problems.append(Problem("error", "bad_plugins", f"{where}: takes marketplaces = {{name = source}} and plugins = [...]"))
            continue
        markets, plugs = sec.get("marketplaces", {}), sec.get("plugins", [])
        if not isinstance(markets, dict) or not all(isinstance(v, str) and v for v in markets.values()) or \
                not isinstance(plugs, list) or not all(isinstance(p, str) and p for p in plugs):
            problems.append(Problem("error", "bad_plugins", f"{where}: marketplaces maps names to sources, plugins is a list"))
            continue
        env, cli = _env(), st.agents[agent_id].cli
        for name, src in markets.items():
            out["cmd_wants"].append(CmdWant(agent_id, "marketplace", name, {"source": src},
                                            add=[[cli, "plugin", "marketplace", "add", src]],
                                            remove=[[cli, "plugin", "marketplace", "remove", name]], env=env))
        for p in plugs:
            if "@" not in p:
                problems.append(Problem("error", "bad_plugins", f"{where}: '{p}' must be plugin@marketplace"))
                continue
            out["cmd_wants"].append(CmdWant(agent_id, "plugin", p, {"plugin": p}, add=[[cli, "plugin", "install", p]],
                                            remove=[[cli, "plugin", "uninstall", p]], env=env,
                                            note="takes effect in new sessions"))


def present(agent_id: str, kind: str) -> set[str] | None:
    """What an agent has now: marketplace names or plugin ids (read from its files). None for an
    agent no longer in targets.toml: nak runs nothing for it."""
    from nak.core import state as statemod
    if agent_id not in statemod.load_agents(paths.repo_root()):
        return None
    d = _claude_dir()
    try:
        if kind == "marketplace":
            f = d / "plugins" / "known_marketplaces.json"
            return set(json.loads(f.read_text(encoding="utf-8"))) if f.is_file() else set()
        f = d / "settings.json"
        enabled = (json.loads(f.read_text(encoding="utf-8-sig")).get("enabledPlugins") or {}) if f.is_file() else {}
        return {k for k, v in enabled.items() if v}
    except (OSError, ValueError):
        return None

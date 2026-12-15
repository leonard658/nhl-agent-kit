"""Plugins: plugins.toml -> each agent's own plugin commands. Plugins aren't vendored:
they're the agent's own bundles, so nak runs the agent's CLI to match the file.

    plugins.toml
    [claude]
    marketplaces = { kit-market = "C:/path/or/owner-repo-or-URL" }   # name = source
    plugins      = ["kit-plugin@kit-market"]
    [codex]
    marketplaces = { kit-market = "..." }
    plugins      = ["kit-plugin@kit-market"]
    [antigravity]
    plugins      = ["C:/path/to/plugin-folder"]                     # a folder, URL or plugin@marketplace

targets.toml `plugins` per agent names its CLI's dialect:
    "claude-cli"   claude plugin marketplace add|remove, claude plugin install|uninstall
                   (present: <config>/plugins/known_marketplaces.json, settings.json enabledPlugins)
    "codex-cli"    codex plugin marketplace add|remove, codex plugin add|remove
                   (present: config.toml [marketplaces] / [plugins])
    "agy-cli"      agy plugin install|uninstall (present: ~/.gemini/config/plugins/<name>/)

Each is a command step (nak/core/commands.py): nak removes only what it added. `agy plugin`
can't be pointed at NAK_HOME, so with NAK_HOME set its steps are conflicts and never run.
"""
from __future__ import annotations

import json
import os
import re
import tomllib
from pathlib import Path

from nak.core import paths
from nak.core.state import Problem, State

KINDS = {"claude-cli", "codex-cli", "agy-cli"}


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


def _env(how: str) -> dict:
    if not os.environ.get("NAK_HOME"):
        return {}
    if how == "claude-cli":
        return {"CLAUDE_CONFIG_DIR": str(paths.home() / ".claude")}
    if how == "codex-cli":
        return {"CODEX_HOME": str(paths.home() / ".codex")}
    return {}


def _plugin_name(target: str) -> str:
    """Antigravity installs a plugin under its folder name: the last path part, before any @."""
    return re.split(r"[/\\]", target.rstrip("/\\"))[-1].split("@")[0].removesuffix(".zip")


def plugin_wants(st: State, problems: list[Problem], out: dict):
    from nak.core.commands import CmdWant
    data = _load(st.repo, problems)
    for agent_id, sec in data.items():
        where = f"plugins.toml [{agent_id}]"
        if agent_id not in st.agents:
            problems.append(Problem("warning", "unknown_agent", f"{where}: no such agent in targets.toml; ignored"))
            continue
        agent = st.agents[agent_id]
        how = agent.config.get("plugins")
        if how not in KINDS:
            problems.append(Problem("warning", "no_plugins", f"{where}: {agent.name} has no plugins key in targets.toml; ignored"))
            continue
        if not isinstance(sec, dict) or sorted(set(sec) - {"marketplaces", "plugins"}):
            problems.append(Problem("error", "bad_plugins", f"{where}: takes marketplaces = {{name = source}} and plugins = [...]"))
            continue
        markets, plugs = sec.get("marketplaces", {}), sec.get("plugins", [])
        if not isinstance(markets, dict) or not all(isinstance(v, str) and v for v in markets.values()) or \
                not isinstance(plugs, list) or not all(isinstance(p, str) and p for p in plugs):
            problems.append(Problem("error", "bad_plugins", f"{where}: marketplaces maps names to sources, plugins is a list"))
            continue
        if how == "agy-cli" and markets:
            problems.append(Problem("warning", "no_marketplaces", f"{where}: Antigravity installs plugins directly; "
                                                                  "marketplaces ignored"))
            markets = {}
        env, cli = _env(how), agent.cli
        for name, src in markets.items():
            out["cmd_wants"].append(CmdWant(agent_id, "marketplace", name, {"source": src},
                                            add=[[cli, "plugin", "marketplace", "add", src]],
                                            remove=[[cli, "plugin", "marketplace", "remove", name]], env=env))
        for p in plugs:
            if how == "agy-cli":
                name = _plugin_name(p)
                add, remove = [[cli, "plugin", "install", p]], [[cli, "plugin", "uninstall", name]]
            elif how == "claude-cli":
                name = p
                add, remove = [[cli, "plugin", "install", p]], [[cli, "plugin", "uninstall", p]]
            else:
                name = p
                add, remove = [[cli, "plugin", "add", p]], [[cli, "plugin", "remove", p]]
            if how != "agy-cli" and "@" not in p:
                problems.append(Problem("error", "bad_plugins", f"{where}: '{p}' must be plugin@marketplace"))
                continue
            out["cmd_wants"].append(CmdWant(agent_id, "plugin", name, {"plugin": p}, add=add, remove=remove, env=env,
                                            note="takes effect in new sessions"))


def present(agent_id: str, kind: str) -> set[str] | None:
    """What an agent has now: marketplace names or plugin ids (read from its files)."""
    from nak.core import state as statemod
    agents = statemod.load_agents(paths.repo_root())
    how = agents[agent_id].config.get("plugins") if agent_id in agents else None
    try:
        if how == "claude-cli":
            d = _claude_dir()
            if kind == "marketplace":
                f = d / "plugins" / "known_marketplaces.json"
                return set(json.loads(f.read_text(encoding="utf-8"))) if f.is_file() else set()
            f = d / "settings.json"
            enabled = (json.loads(f.read_text(encoding="utf-8-sig")).get("enabledPlugins") or {}) if f.is_file() else {}
            return {k for k, v in enabled.items() if v}
        if how == "codex-cli":
            home = paths.home() / ".codex" if os.environ.get("NAK_HOME") else \
                Path(os.environ.get("CODEX_HOME") or paths.home() / ".codex")
            f = home / "config.toml"
            data = tomllib.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}
            return set(data.get("marketplaces") or {}) if kind == "marketplace" else \
                {k for k, v in (data.get("plugins") or {}).items() if isinstance(v, dict) and v.get("enabled", True)}
        if how == "agy-cli":
            d = agents[agent_id].paths.get("plugins") or (paths.home() / ".gemini" / "config" / "plugins")
            return {c.name for c in Path(d).iterdir() if c.is_dir()} if Path(d).is_dir() else set()
    except (OSError, ValueError, tomllib.TOMLDecodeError):
        return None
    return None

"""What the repo wants written into each agent's own files, as files.py wants.

    kwargs, problems = wants.collect(st)      # -> files.build(**kwargs)

One section per kind of content; targets.toml says where each agent takes it:

  builtins.toml   settings.json skillOverrides.<name> and disableBundledSkills
  instructions/global.md  one import line (targets.toml `import`) in the agent's `instructions`
                  file. An empty or missing global.md writes nothing, and nak's own line
                  comes out.
  roles/*.md      one generated file per agent in its `agents` folder (nak/core/roles.py); nak
                  removes its own files no role wants any more
  hooks/hooks.yaml  entries in the agent's `hooks` file (nak/core/hooks.py)
  permissions/    permissions/<agent>.json merged into the agent's settings file key by key
                  (lists item by item). Keys that would replace the system prompt stop the plan.
  mcp.yaml, plugins.toml  commands of the agent's own CLI (nak/core/mcp.py, plugins.py)

Problems at level "error" stop the plan (a broken file must not half-apply).
"""
from __future__ import annotations

import tomllib
from pathlib import Path

from nak.core.files import JsonWant, LineWant
from nak.core.state import Problem, State

OVERRIDES = ("on", "name-only", "user-invocable-only", "off")
# Keys that replace or edit an agent's built-in system prompt: never merged (README "Global instructions").
PROMPT_KEYS = {"outputStyle", "systemPrompt", "system_prompt", "customSystemPrompt"}


def _toml(repo: Path, name: str, problems: list[Problem]) -> dict:
    f = repo / name
    if not f.is_file():
        return {}
    try:
        return tomllib.loads(f.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        problems.append(Problem("error", "bad_" + name.replace(".", "_"), f"{name}: {e}", f))
        return {}


# ---------------------------------------------------------------- builtins.toml

def builtins_policy(st: State, problems: list[Problem]) -> dict[str, dict]:
    """agent -> its checked builtins.toml section."""
    data = _toml(st.repo, "builtins.toml", problems)
    out = {}
    for agent, sec in data.items():
        where = f"builtins.toml [{agent}]"
        if not isinstance(sec, dict):
            problems.append(Problem("error", "bad_builtins", f"{where} must be a section"))
            continue
        if agent not in st.agents:
            problems.append(Problem("warning", "unknown_agent", f"{where}: no such agent in targets.toml; ignored"))
            continue
        if _check_builtins(sec, where, problems):
            out[agent] = sec
    return out


def _check_builtins(sec: dict, where: str, problems: list[Problem]) -> bool:
    bad = sorted(set(sec) - {"disable_bundled", "overrides"})
    if bad:
        problems.append(Problem("error", "bad_builtins", f"{where}: unknown key(s) {', '.join(bad)} "
                                                         "(it takes disable_bundled, overrides)"))
        return False
    if not isinstance(sec.get("disable_bundled", False), bool):
        problems.append(Problem("error", "bad_builtins", f"{where}: disable_bundled must be true or false"))
        return False
    ov = sec.get("overrides", {})
    if not isinstance(ov, dict) or not all(isinstance(v, str) and v in OVERRIDES for v in ov.values()):
        problems.append(Problem("error", "bad_builtins", f"{where}: overrides values must be one of {', '.join(OVERRIDES)}"))
        return False
    return True


def _builtins_wants(st: State, problems: list[Problem], out: dict):
    for agent, pol in builtins_policy(st, problems).items():
        keys = {("skillOverrides", n): v for n, v in sorted((pol.get("overrides") or {}).items())}
        if pol.get("disable_bundled"):
            keys[("disableBundledSkills",)] = True
        out["json_wants"].append(JsonWant(st.agents[agent].paths["settings"], agent, keys=keys, what="built-in skills"))


# ---------------------------------------------------------------- permissions/

def _flatten(d: dict, prefix: tuple = ()) -> tuple[dict, list]:
    keys, items = {}, []
    for k, v in d.items():
        p = prefix + (k,)
        if isinstance(v, dict) and v:
            k2, i2 = _flatten(v, p)
            keys.update(k2)
            items += i2
        elif isinstance(v, list):
            items += [(p, x) for x in v]
        else:
            keys[p] = v
    return keys, items


def _prompt_keys(data, path=()) -> list[str]:
    found = []
    if isinstance(data, dict):
        for k, v in data.items():
            if k in PROMPT_KEYS:
                found.append(".".join(path + (k,)))
            found += _prompt_keys(v, path + (k,))
    return found


def _permission_wants(st: State, problems: list[Problem], out: dict):
    import json
    for f in sorted((st.repo / "permissions").glob("*")):
        if f.suffix.lower() != ".md" and f.name not in {f"{a}.json" for a in st.agents}:
            problems.append(Problem("warning", "unused_permissions", f"permissions/{f.name} is ignored: nak reads "
                                    f"only permissions/<agent>.json for an agent in targets.toml", f))
    for agent_id, agent in st.agents.items():
        rel = f"permissions/{agent_id}.json"
        f = st.repo / rel
        if not f.is_file():
            continue
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except ValueError as e:
            problems.append(Problem("error", "bad_permissions", f"{rel}: {e}", f))
            continue
        if not isinstance(data, dict):
            problems.append(Problem("error", "bad_permissions", f"{rel}: must be a JSON object", f))
            continue
        bad = _prompt_keys(data)
        if bad:
            problems.append(Problem("error", "system_prompt_key", f"{rel}: {', '.join(bad)} would replace "
                                                                  f"{agent.name}'s built-in system prompt; nak never sets it", f))
            continue
        keys, items = _flatten(data)
        out["json_wants"].append(JsonWant(agent.paths["settings"], agent_id, keys=keys, items=items, what="permissions"))


# ---------------------------------------------------------------- instructions/global.md

def _instruction_wants(st: State, problems: list[Problem], out: dict):
    g = st.repo / "instructions" / "global.md"
    text = g.read_text(encoding="utf-8") if g.is_file() else ""
    if not text.strip():
        return                                              # empty means untouched
    for agent_id, agent in st.agents.items():
        line = agent.config["import"].replace("{path}", g.resolve().as_posix())
        out["line_wants"].append(LineWant(agent.paths["instructions"], agent_id, line, "instructions"))


# ---------------------------------------------------------------- entry point

def collect(st: State) -> tuple[dict, list[Problem]]:
    from nak.core import hooks, roles
    out = {"json_wants": [], "file_wants": [], "line_wants": [], "managed_dirs": {}, "cmd_wants": []}
    problems: list[Problem] = []
    _builtins_wants(st, problems, out)
    _instruction_wants(st, problems, out)
    fw, managed = roles.role_wants(st, problems)
    out["file_wants"] += fw
    out["managed_dirs"].update(managed)
    out["json_wants"] += hooks.hook_wants(st, problems)
    _permission_wants(st, problems, out)
    from nak.core import mcp, plugins
    mcp.mcp_wants(st, problems, out)
    plugins.plugin_wants(st, problems, out)
    return out, problems


def present(agent: str, kind: str):
    """What an agent has now, for command steps (None: can't tell)."""
    from nak.core import mcp, plugins
    if kind == "mcp":
        return mcp.claude_present()
    return plugins.present(agent, kind)

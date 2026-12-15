"""What the repo wants written into each agent's own files, as files.py wants.

    kwargs, problems = wants.collect(st)      # -> files.build(**kwargs)

One section per kind of content, each driven by a targets.toml key that names how that
agent takes it (agents are data):

  builtins.toml   targets.toml `builtins`:
                    "skill-overrides"  Claude Code settings.json: skillOverrides.<name>,
                                       disableBundledSkills
                    "skills-config"    Codex config.toml block: [[skills.config]] name/enabled,
                                       [skills.bundled] enabled
                    missing            the agent has no control; its section is ignored (warning)

  instructions/global.md  targets.toml `instructions` and `import`: "@{path}"-style
                  templates add one import line to the agent's instructions file; "copy"
                  writes the text in a marked block (Codex can't import). An empty or
                  missing global.md writes nothing, and nak's own line or block comes out.
  roles/*.md      targets.toml `agents`, `agent_format` (nak/core/roles.py): one generated
                  file per agent; nak removes its own files no role wants any more
  hooks/hooks.yaml targets.toml `hooks`, `hooks_format`, `hook_events` (nak/core/hooks.py)
  permissions/    targets.toml `permissions`: "json" merges permissions/<agent>.json into
                  the agent's settings file key by key (lists item by item); "toml-block"
                  puts permissions/<agent>.toml into nak's block in its config file.
                  Keys that would replace the system prompt stop the plan.

Problems at level "error" stop the plan (a broken file must not half-apply).
"""
from __future__ import annotations

import tomllib
from pathlib import Path

from nak.core.files import BlockWant, JsonWant, LineWant, TextWant
from nak.core.state import Problem, State

OVERRIDES = ("on", "name-only", "user-invocable-only", "off")
# Keys that replace or edit an agent's built-in system prompt: never merged (README "Global instructions").
PROMPT_KEYS = {"outputStyle", "systemPrompt", "system_prompt", "instructions", "model_instructions_file",
               "experimental_instructions_file", "customSystemPrompt"}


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
    """agent -> its checked builtins.toml section (only agents that can take it)."""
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
        how = st.agents[agent].config.get("builtins")
        if not how:
            problems.append(Problem("warning", "no_builtins_control",
                                    f"{where}: {st.agents[agent].name} has no setting for its built-in skills; ignored"))
            continue
        ok = _check_builtins(how, sec, where, problems)
        if ok:
            out[agent] = {"how": how, **sec}
    return out


def _check_builtins(how: str, sec: dict, where: str, problems: list[Problem]) -> bool:
    allowed = {"skill-overrides": {"disable_bundled", "overrides"},
               "skills-config": {"bundled", "disable"}}.get(how)
    if allowed is None:
        problems.append(Problem("error", "bad_targets", f"targets.toml builtins = '{how}' isn't a known kind"))
        return False
    bad = sorted(set(sec) - allowed)
    if bad:
        problems.append(Problem("error", "bad_builtins", f"{where}: unknown key(s) {', '.join(bad)} "
                                                         f"(this agent takes {', '.join(sorted(allowed))})"))
        return False
    for k in ("disable_bundled", "bundled"):
        if k in sec and not isinstance(sec[k], bool):
            problems.append(Problem("error", "bad_builtins", f"{where}: {k} must be true or false"))
            return False
    ov = sec.get("overrides", {})
    if not isinstance(ov, dict) or not all(isinstance(v, str) and v in OVERRIDES for v in ov.values()):
        problems.append(Problem("error", "bad_builtins", f"{where}: overrides values must be one of {', '.join(OVERRIDES)}"))
        return False
    dis = sec.get("disable", [])
    if not isinstance(dis, list) or not all(isinstance(n, str) and n.strip() for n in dis):
        problems.append(Problem("error", "bad_builtins", f"{where}: disable must be a list of skill names"))
        return False
    return True


def _builtins_wants(st: State, problems: list[Problem], out: dict):
    for agent, pol in builtins_policy(st, problems).items():
        a = st.agents[agent]
        settings = a.paths.get("settings")
        if settings is None:
            problems.append(Problem("error", "bad_targets", f"targets.toml [{agent}] needs settings for builtins"))
            continue
        if pol["how"] == "skill-overrides":
            keys = {("skillOverrides", n): v for n, v in sorted((pol.get("overrides") or {}).items())}
            if pol.get("disable_bundled"):
                keys[("disableBundledSkills",)] = True
            out["json_wants"].append(JsonWant(settings, agent, keys=keys, what="built-in skills"))
        else:
            parts = []
            if pol.get("bundled") is False:
                parts.append("[skills.bundled]\nenabled = false")
            for n in pol.get("disable") or []:
                parts.append(f'[[skills.config]]\nname = "{n}"\nenabled = false')
            out["block_wants"].append(BlockWant(settings, agent, [("built-in skills (builtins.toml)", "\n\n".join(parts))]))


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
    d = st.repo / "permissions"
    if not d.is_dir():
        return
    for agent_id, agent in st.agents.items():
        how = agent.config.get("permissions")
        files = [f for f in (d / f"{agent_id}.json", d / f"{agent_id}.toml") if f.is_file()]
        if not files:
            continue
        rel = f"permissions/{files[0].name}"
        if not how:
            problems.append(Problem("warning", "no_permissions", f"{rel}: {agent.name} has no permissions key in "
                                                                 "targets.toml; not merged"))
            continue
        f = files[0]
        settings = agent.paths.get("settings")
        try:
            data = json.loads(f.read_text(encoding="utf-8")) if f.suffix == ".json" else \
                tomllib.loads(f.read_text(encoding="utf-8"))
        except (ValueError, tomllib.TOMLDecodeError) as e:
            problems.append(Problem("error", "bad_permissions", f"{rel}: {e}", f))
            continue
        bad = _prompt_keys(data)
        if bad:
            problems.append(Problem("error", "system_prompt_key", f"{rel}: {', '.join(bad)} would replace "
                                                                  f"{agent.name}'s built-in system prompt; nak never sets it", f))
            continue
        if how == "json" and f.suffix == ".json" and isinstance(data, dict):
            keys, items = _flatten(data)
            out["json_wants"].append(JsonWant(settings, agent_id, keys=keys, items=items, what="permissions"))
        elif how == "toml-block" and f.suffix == ".toml":
            out["block_wants"].append(BlockWant(settings, agent_id, [(f"permissions ({rel})", f.read_text(encoding="utf-8"))]))
        else:
            problems.append(Problem("error", "bad_permissions", f"{rel}: {agent.name} takes permissions as "
                                                                f"{'a .json object' if how == 'json' else 'a .toml file'}", f))


# ---------------------------------------------------------------- instructions/global.md

def _instruction_wants(st: State, problems: list[Problem], out: dict):
    g = st.repo / "instructions" / "global.md"
    text = g.read_text(encoding="utf-8") if g.is_file() else ""
    if not text.strip():
        return                                              # empty means untouched
    for agent_id, agent in st.agents.items():
        target, how = agent.paths.get("instructions"), agent.config.get("import")
        if target is None or not how:
            continue
        if how == "copy":
            out["text_wants"].append(TextWant(target, agent_id, text))
        elif "{path}" in how:
            out["line_wants"].append(LineWant(target, agent_id, how.replace("{path}", g.resolve().as_posix()),
                                              "instructions"))
        else:
            problems.append(Problem("error", "bad_targets", f"targets.toml [{agent_id}] import must be a template "
                                                            "with {path} or \"copy\""))


# ---------------------------------------------------------------- entry point

def collect(st: State) -> tuple[dict, list[Problem]]:
    from nak.core import hooks, roles
    out = {"json_wants": [], "block_wants": [], "file_wants": [], "line_wants": [], "managed_dirs": {},
           "text_wants": [], "cmd_wants": []}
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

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

Problems at level "error" stop the plan (a broken file must not half-apply).
"""
from __future__ import annotations

import tomllib
from pathlib import Path

from nak.core.files import BlockWant, JsonWant
from nak.core.state import Problem, State

OVERRIDES = ("on", "name-only", "user-invocable-only", "off")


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


# ---------------------------------------------------------------- entry point

def collect(st: State) -> tuple[dict, list[Problem]]:
    out = {"json_wants": [], "block_wants": [], "file_wants": [], "line_wants": [], "managed_dirs": {}}
    problems: list[Problem] = []
    _builtins_wants(st, problems, out)
    return out, problems

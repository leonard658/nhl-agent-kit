"""Hooks: hooks.yaml -> each agent's hook config, and `nak hook`, the runner they all call.

    hooks/hooks.yaml
    no-force-push:
      event: before-shell           # neutral event (below)
      script: no-force-push.py      # in hooks/: .py runs with nak's Python, .sh with bash
      match: { claude: Bash }           # optional: the agent's matcher instead of the event's
      agents: [claude]              # optional: default every agent that has the event
      timeout: 10                   # optional, seconds (default 30)
      enabled: false                # optional: listed but not written to any agent

Every agent's config calls the same runner:

    <python> -m nak --repo <repo> hook <name> --agent <id> --event <event>

which reads the agent's own payload, turns it into one neutral JSON object on the
script's stdin ({agent, event, tool, command, path, skill, cwd, raw}), runs the script,
and turns its result back into what the agent expects:

    script exit 0   allowed; its stdout is context for session-start (else ignored)
    script exit 2   blocked; stderr is the reason
    anything else   the hook failed: allowed (fail open), the error goes to stderr

targets.toml `hooks` is the file, `hooks_format` its shape ("settings-json": settings.json
"hooks": {Event: [{matcher, hooks: [...]}]}) and `hook_events` maps a neutral event to
"Event" or "Event|matcher"; an event an agent lacks is skipped.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from nak.core import paths
from nak.core.files import JsonWant
from nak.core.state import Problem, State

EVENTS = ("before-shell", "after-edit", "session-start", "stop", "skill-loaded")
KEYS = ("event", "script", "match", "agents", "timeout", "enabled")


@dataclass
class Hook:
    name: str
    event: str
    script: Path
    match: dict = field(default_factory=dict)
    agents: list[str] | None = None
    timeout: int = 30
    enabled: bool = True


def load_hooks(repo: Path, problems: list[Problem]) -> list[Hook]:
    import yaml
    f = repo / "hooks" / "hooks.yaml"
    if not f.is_file():
        return []
    try:
        data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        problems.append(Problem("error", "bad_hooks", f"hooks/hooks.yaml: {e}", f))
        return []
    if not isinstance(data, dict):
        problems.append(Problem("error", "bad_hooks", "hooks/hooks.yaml must map hook names to settings", f))
        return []
    out = []
    for name, h in data.items():
        where = f"hooks/hooks.yaml {name}"
        err = None
        if not isinstance(name, str) or not re.match(r"^[A-Za-z0-9][A-Za-z0-9_-]*$", name):
            err = "hook names are letters, digits, - and _"
        elif not isinstance(h, dict):
            err = "must be a mapping"
        elif sorted(set(h) - set(KEYS)):
            err = f"unknown key(s) {', '.join(sorted(set(h) - set(KEYS)))}"
        elif h.get("event") not in EVENTS:
            err = f"event must be one of {', '.join(EVENTS)}"
        elif not isinstance(h.get("script"), str) or not h["script"]:
            err = "needs a script"
        elif not isinstance(h.get("match", {}), dict) or not isinstance(h.get("agents", []) or [], list):
            err = "match must map agents to matchers, agents must be a list"
        elif not isinstance(h.get("timeout", 30), int) or not isinstance(h.get("enabled", True), bool):
            err = "timeout must be a number of seconds, enabled true or false"
        if err is None:
            script = (repo / "hooks" / h["script"]).resolve()
            if not script.is_relative_to((repo / "hooks").resolve()):
                err = "script must be inside hooks/"
            elif not script.is_file():
                err = f"script hooks/{h['script']} not found"
        if err:
            problems.append(Problem("error", "bad_hooks", f"{where}: {err}", f))
            continue
        out.append(Hook(name, h["event"], script, dict(h.get("match") or {}), h.get("agents"),
                        h.get("timeout", 30), h.get("enabled", True)))
    return out


# ---------------------------------------------------------------- writing agents' configs

def runner_command(repo: Path, name: str, agent: str, event: str) -> str:
    """The command an agent runs for a hook: nak's own Python, so no PATH lookup."""
    py = Path(sys.executable).as_posix()
    parts = [py, "-m", "nak", "--repo", repo.as_posix()]
    if os.environ.get("NAK_HOME"):
        parts += ["--home", Path(os.environ["NAK_HOME"]).as_posix()]
    parts += ["hook", name, "--agent", agent, "--event", event]
    return " ".join(f'"{p}"' if " " in p else p for p in parts)


def hook_wants(st: State, problems: list[Problem]) -> list[JsonWant]:
    hooks = [h for h in load_hooks(st.repo, problems) if h.enabled]
    wants = []
    for agent_id, agent in st.agents.items():
        events = agent.config["hook_events"]
        mine = [h for h in hooks if h.agents is None or agent_id in h.agents]
        if not mine:
            continue
        w = JsonWant(agent.paths["hooks"], agent_id, what="hooks")
        for h in mine:
            spec = events.get(h.event)
            if spec is None:
                problems.append(Problem("warning", "no_hook_event",
                                        f"hook {h.name}: {agent.name} has no {h.event} event; not written for it"))
                continue
            event, _, matcher = spec.partition("|")
            matcher = h.match.get(agent_id, matcher)
            handler = {"type": "command", "command": runner_command(st.repo, h.name, agent_id, h.event),
                       "timeout": h.timeout}
            group = {"hooks": [handler]}
            if matcher:
                group = {"matcher": matcher, **group}
            w.items.append((("hooks", event), group))
        if w.items:
            wants.append(w)
    return wants


# ---------------------------------------------------------------- the runner (nak hook)

def normalize(agent: str, event: str, raw: dict) -> dict:
    """The agent's payload as one neutral shape."""
    ti = raw.get("tool_input")
    ti = ti if isinstance(ti, dict) else {}
    tool = raw.get("tool_name")
    return {"agent": agent, "event": event, "tool": tool, "command": ti.get("command"),
            "path": ti.get("file_path") or ti.get("path"), "skill": ti.get("skill") if tool == "Skill" else None,
            "cwd": raw.get("cwd"), "raw": raw}


def _script_cmd(script: Path) -> list[str]:
    if script.suffix == ".py":
        return [sys.executable, str(script)]
    if script.suffix == ".sh":
        return ["bash", str(script)]
    return [str(script)]


def run(name: str, agent: str, event: str, stdin_text: str, repo: Path) -> tuple[int, str, str]:
    """(exit code, stdout, stderr) to give back to the agent."""
    try:
        raw = json.loads(stdin_text) if stdin_text.strip() else {}
    except ValueError:
        raw = {"text": stdin_text}
    payload = normalize(agent, event, raw if isinstance(raw, dict) else {"value": raw})
    if event == "skill-loaded" and not payload["skill"]:
        return 0, "", ""
    problems: list[Problem] = []
    hook = next((h for h in load_hooks(repo, problems) if h.name == name), None)
    if hook is None:
        return 0, "", f"nak hook: no hook '{name}' in hooks/hooks.yaml; allowed"
    from nak.core import plan as planmod
    env = {**os.environ, "NAK_HOOK_AGENT": agent, "NAK_HOOK_EVENT": event, "NAK_REPO": str(repo),
           "NAK_PYTHON": sys.executable, "NAK_STATE_DIR": str(planmod.state_dir())}
    try:
        r = subprocess.run(_script_cmd(hook.script), input=json.dumps(payload), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", env=env, cwd=payload.get("cwd") or None,
                           timeout=max(1, hook.timeout - 1))
    except (OSError, subprocess.TimeoutExpired) as e:
        return 0, "", f"nak hook {name}: {type(e).__name__}: {e}; allowed"
    if r.returncode == 2:
        return 2, "", (r.stderr.strip() or f"blocked by {name}") + "\n"
    if r.returncode != 0:
        return 0, "", f"nak hook {name} failed (exit {r.returncode}): {r.stderr.strip()[:500]}; allowed"
    return 0, r.stdout.strip() if event == "session-start" else "", r.stderr.strip()

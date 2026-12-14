"""Hooks: hooks.yaml -> each agent's hook config, and `nak hook`, the runner they all call.

    hooks/hooks.yaml
    no-force-push:
      event: before-shell           # neutral event (below)
      script: no-force-push.py      # in hooks/: .py runs with nak's Python, .sh with bash
      match: { antigravity: run_command }   # optional: the agent's matcher instead of the event's
      agents: [claude, codex]       # optional: default every agent that has the event
      timeout: 10                   # optional, seconds (default 30)
      enabled: false                # optional: listed but not written to any agent

Every agent's config calls the same runner:

    <python> -m nak --repo <repo> hook <name> --agent <id> --event <event>

which reads the agent's own payload, turns it into one neutral JSON object on the
script's stdin ({agent, event, tool, command, path, skill, cwd, raw}), runs the script,
and turns its result back into what that agent expects:

    script exit 0   allowed; its stdout is context for session-start (else ignored)
    script exit 2   blocked; stderr is the reason
    anything else   the hook failed: allowed (fail open), the error goes to stderr

targets.toml per agent:
    hooks_format  "settings-json"  settings.json "hooks": {Event: [{matcher, hooks: [...]}]}   (Claude Code)
                  "hooks-json"     hooks.json "hooks": {Event: [{matcher, hooks: [...]}]}       (Codex)
                  "named-json"     hooks.json {"nak-<name>": {Event: [...]}}                    (Antigravity)
    hook_events   neutral event -> "Event" or "Event|matcher"; an event an agent lacks is skipped
    hook_block    "exit2" (exit 2 + stderr) | "json-deny" (stdout {"decision": "deny"})
    hook_trust    "review": the agent runs new hooks only after you trust them (Codex /hooks)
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
FLAT_EVENTS = {"SessionStart", "Stop", "PreInvocation", "PostInvocation"}      # named-json: no matcher groups
PREFIX = "nak-"                                                                # named-json hook names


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
        fmt, events = agent.config.get("hooks_format"), agent.config.get("hook_events") or {}
        target = agent.paths.get("hooks")
        mine = [h for h in hooks if h.agents is None or agent_id in h.agents]
        if not mine:
            continue
        if not fmt or target is None:
            problems.append(Problem("warning", "no_hooks", f"{agent.name} has no hooks_format in targets.toml; "
                                                           "hooks aren't written for it"))
            continue
        w = JsonWant(target, agent_id, what="hooks")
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
            if fmt == "named-json":
                body = [handler] if event in FLAT_EVENTS else [{"matcher": matcher or "*", "hooks": [handler]}]
                w.keys[(PREFIX + h.name,)] = {event: body}
            else:
                group = {"hooks": [handler]}
                if matcher:
                    group = {"matcher": matcher, **group}
                w.items.append((("hooks", event), group))
        if agent.config.get("hook_trust") == "review":
            w.note = f"{agent.name} runs new or changed hooks only after you trust them: review them in its /hooks"
        if w.keys or w.items:
            wants.append(w)
    return wants


# ---------------------------------------------------------------- the runner (nak hook)

def _skill_from_path(p: str) -> str | None:
    m = re.search(r"([^/\\]+)[/\\]+SKILL\.md$", p or "")
    return m.group(1) if m else None


def normalize(agent: str, event: str, raw: dict) -> dict:
    """The agent's payload as one neutral shape."""
    out = {"agent": agent, "event": event, "tool": None, "command": None, "path": None, "skill": None,
           "cwd": raw.get("cwd"), "raw": raw}
    if "toolCall" in raw:                                   # Antigravity
        call = raw.get("toolCall") or {}
        args = call.get("args") or {}
        out["tool"] = call.get("name")
        out["command"] = args.get("CommandLine")
        out["path"] = args.get("TargetFile") or args.get("AbsolutePath") or args.get("Path") or args.get("FilePath")
    else:                                                   # Claude Code, Codex
        out["tool"] = raw.get("tool_name")
        ti = raw.get("tool_input") or {}
        out["command"] = ti.get("command") if isinstance(ti, dict) else None
        out["path"] = (ti.get("file_path") or ti.get("path")) if isinstance(ti, dict) else None
        if out["tool"] == "Skill" and isinstance(ti, dict):
            out["skill"] = ti.get("skill")
    if out["skill"] is None and event == "skill-loaded":
        out["skill"] = _skill_from_path(out["path"] or "")
    return out


def _script_cmd(script: Path) -> list[str]:
    if script.suffix == ".py":
        return [sys.executable, str(script)]
    if script.suffix == ".sh":
        return ["bash", str(script)]
    return [str(script)]


def run(name: str, agent: str, event: str, stdin_text: str, repo: Path, block_style: str) -> tuple[int, str, str]:
    """(exit code, stdout, stderr) to give back to the agent."""
    def allow(text: str = "", note: str = "") -> tuple[int, str, str]:
        if block_style == "json-deny":
            if text and event == "session-start":
                return 0, json.dumps({"injectSteps": [{"systemMessage": {"systemMessage": text}}]}), note
            return 0, "{}", note
        return 0, text, note

    try:
        raw = json.loads(stdin_text) if stdin_text.strip() else {}
    except ValueError:
        raw = {"text": stdin_text}
    payload = normalize(agent, event, raw if isinstance(raw, dict) else {"value": raw})
    if event == "skill-loaded" and not payload["skill"]:
        return allow()
    problems: list[Problem] = []
    hook = next((h for h in load_hooks(repo, problems) if h.name == name), None)
    if hook is None:
        return allow(note=f"nak hook: no hook '{name}' in hooks/hooks.yaml; allowed")
    from nak.core import plan as planmod
    env = {**os.environ, "NAK_HOOK_AGENT": agent, "NAK_HOOK_EVENT": event, "NAK_REPO": str(repo),
           "NAK_PYTHON": sys.executable, "NAK_STATE_DIR": str(planmod.state_dir())}
    try:
        r = subprocess.run(_script_cmd(hook.script), input=json.dumps(payload), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", env=env, cwd=payload.get("cwd") or None,
                           timeout=max(1, hook.timeout - 1))
    except (OSError, subprocess.TimeoutExpired) as e:
        return allow(note=f"nak hook {name}: {type(e).__name__}: {e}; allowed")
    if r.returncode == 2:
        reason = r.stderr.strip() or f"blocked by {name}"
        if block_style == "json-deny":
            if event != "before-shell":
                return allow(note=f"nak hook {name}: {reason} (this event can't block here)")
            return 0, json.dumps({"decision": "deny", "reason": reason}), ""
        return 2, "", reason + "\n"
    if r.returncode != 0:
        return allow(note=f"nak hook {name} failed (exit {r.returncode}): {r.stderr.strip()[:500]}; allowed")
    return allow(r.stdout.strip() if event == "session-start" else "", r.stderr.strip())

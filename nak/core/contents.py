"""What a session would really have: the profile's skills, and everything the agent brings
itself (its own tools and skills, plugins, account connectors, MCP servers, your own skills).

    now = state.load(); s = session.build(now, state.load(profile="web"), "claude")
    session.prepare(s, now.agents["claude"], now.repo)
    contents.read(now, s, cwd) -> {"groups": [{"title", "source", "items"}], "complete", "notes"}

The list comes from the agent, not from guessing. targets.toml `session_contents` names how:

  "init-event"    start `claude -p` with the session's flags and stop it at its first `init`
                  event, which lists tools, skills, MCP servers and subagents. That event comes
                  before any model call, and the API address is pointed at a dead port in case
                  the stop is late. SessionStart hooks do run, as in any session.
  "prompt-input"  `codex debug prompt-input` prints what the model would be sent
  missing         the agent can't say; only the profile's skills are listed

Source of a group: "profile", "kit" (roles), "yours" (in the agent's or project's folder,
or an MCP server you added), "account" (connected through the agent's account) or "agent".
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
from pathlib import Path

from nak.core.errors import CoreError
from nak.core.session import Session
from nak.core.state import Agent, State

TIMEOUT = 60
DEAD_API = "http://127.0.0.1:9"             # nothing listens there: a late stop can't reach a model


def _group(title: str, source: str, items) -> dict:
    return {"title": title, "source": source, "items": sorted(set(items), key=str.lower)}


def read(now: State, s: Session, cwd: Path) -> dict:
    agent = now.agents[s.agent]
    wanted = sorted(s.add + s.keep)
    kind = agent.config.get("session_contents")
    if kind is None:
        return {"agent": s.agent, "profile": s.profile, "complete": False,
                "groups": [_group(f"Skills from profile {s.profile}", "profile", wanted)],
                "notes": [f"{agent.name} can't list what a session has, so its own tools and skills aren't shown."]}
    exe = shutil.which(agent.cli)
    if exe is None:
        raise CoreError("not_installed", f"{agent.cli} isn't on PATH; is {agent.name} installed?")
    try:
        if kind == "init-event":
            groups, listed, notes = _claude(_init_event([exe, *s.flags], cwd), now, agent, wanted, cwd)
        elif kind == "prompt-input":
            groups, listed, notes = _codex([exe, *s.flags], agent, wanted, cwd)
        else:
            raise CoreError("bad_targets", f"targets.toml: unknown session_contents '{kind}' for {s.agent}")
    except (OSError, subprocess.TimeoutExpired) as e:
        raise CoreError("contents_failed", f"{agent.name} didn't say what the session has: {e}") from None
    missing = [n for n in wanted if n not in listed]
    if missing:
        notes.insert(0, f"MISSING: {agent.name} doesn't list {', '.join(missing)} from the profile.")
    first = _group(f"Skills from profile {s.profile}", "profile", [n for n in wanted if n in listed])
    return {"agent": s.agent, "profile": s.profile, "complete": True,
            "groups": [first, *(g for g in groups if g["items"])], "notes": notes}


# ---------------------------------------------------------------- Claude Code

def _stop(proc: subprocess.Popen):
    """Stop the agent and what it started (npm shims, MCP servers)."""
    if proc.poll() is None:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
        else:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
    proc.wait(timeout=10)


def _init_event(cmd: list[str], cwd: Path) -> dict:
    # one stdin-less print session; the prompt comes before --add-dir, which takes several values
    cmd = [cmd[0], "-p", "hi", "--output-format", "stream-json", "--verbose", "--no-session-persistence", *cmd[1:]]
    proc = subprocess.Popen(cmd, cwd=cwd, env={**os.environ, "ANTHROPIC_BASE_URL": DEAD_API},
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            text=True, encoding="utf-8", errors="replace", start_new_session=sys.platform != "win32")
    timer = threading.Timer(TIMEOUT, _stop, [proc])
    timer.start()
    try:
        for line in proc.stdout:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if isinstance(e, dict) and e.get("type") == "system" and e.get("subtype") == "init":
                return e
    finally:
        timer.cancel()
        _stop(proc)
        proc.stdout.close()
    raise CoreError("contents_failed", "Claude Code ended without saying what the session has")


def _claude(e: dict, now: State, agent: Agent, wanted: list[str], cwd: Path):
    skills, tools = e.get("skills") or [], e.get("tools") or []
    groups, notes = [], []
    yours, own, packs = [], [], {}
    for n in skills:
        if n in wanted:
            continue
        if ":" in n:
            pack, short = n.split(":", 1)
            packs.setdefault(pack, []).append(short)
        elif (agent.skills / n).exists() or (cwd / ".claude" / "skills" / n).exists():
            yours.append(n)
        else:
            own.append(n)
    groups.append(_group("Your own skills (not in the profile)", "yours", yours))
    groups += [_group(f"Skills from {p} (a plugin or your claude.ai account)", "account", v)
               for p, v in sorted(packs.items())]
    groups.append(_group("Skills built into Claude Code", "agent", own))
    groups.append(_group("Tools built into Claude Code", "agent", [t for t in tools if not t.startswith("mcp__")]))

    left = [t for t in tools if t.startswith("mcp__")]
    for m in e.get("mcp_servers") or []:
        name, status = m.get("name", "?"), m.get("status")
        prefix = "mcp__" + re.sub(r"[^A-Za-z0-9_-]", "_", name) + "__"
        got = [t for t in left if t.startswith(prefix)]
        left = [t for t in left if t not in got]
        source = "account" if m.get("source") == "claudeai" else "yours"
        if got:
            groups.append(_group(f"MCP server {name}", source, [t[len(prefix):] for t in got]))
        else:
            groups.append(_group(f"MCP server {name}", source, [f"(no tools listed: {status})"]))
    groups.append(_group("Other MCP tools", "yours", left))

    roles = {f.stem for f in (now.repo / "roles").glob("*.md")}
    agents = e.get("agents") or []
    groups.append(_group("Subagents from the kit", "kit", [a for a in agents if a in roles]))
    groups.append(_group("Other subagents", "agent", [a for a in agents if a not in roles]))
    notes.append("Listed by a print session (claude -p); an interactive one can differ by a few of "
                 "Claude Code's own tools, such as asking you questions and plan mode.")
    return groups, set(skills), notes


# ---------------------------------------------------------------- Codex

def _run(cmd: list[str], cwd: Path) -> str:
    r = subprocess.run(cmd, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=TIMEOUT)
    if r.returncode:
        raise CoreError("contents_failed", f"`{' '.join(cmd[-2:])}` failed: {r.stderr.strip()[-300:]}")
    return r.stdout


def _codex_tools(items: list) -> list[str]:
    """Tool names in the prompt: declared ones (namespace.name) and those its exec tool lists."""
    out = []
    for m in items:
        for t in m.get("tools") or []:
            kids = t.get("tools") or []
            ns = t.get("name", "")
            for x in kids or [t]:
                out.append(x["name"] if ns == "functions" or not kids else f"{ns}.{x['name']}")
                out += re.findall(r"^### `([^`]+)`", x.get("description") or "", re.M)
    return out


def _codex(cmd: list[str], agent: Agent, wanted: list[str], cwd: Path):
    try:
        items = [m for m in json.loads(_run([*cmd, "debug", "prompt-input", "hi"], cwd)) if isinstance(m, dict)]
        servers = json.loads(_run([*cmd, "mcp", "list", "--json"], cwd) or "[]")
    except ValueError:
        raise CoreError("contents_failed", "Codex's answer isn't the JSON nak expects; did it change?") from None
    text = "\n".join(c.get("text") or "" for m in items for c in m.get("content") or [] if isinstance(c, dict))
    roots = dict(re.findall(r"^- `(r\d+)` = `([^`]+)`", text, re.M))
    found = re.findall(r"^- ([\w.:-]+): .*?\(file: (.+?)/SKILL\.md\)", text, re.M)
    groups, own, yours = [], [], {}
    for name, path in found:
        root = path.split("/", 1)[0]
        folder = roots.get(root) or path.rsplit("/", 1)[0]
        if name in wanted:
            continue
        if "/.system" in folder:
            own.append(name)
        else:
            yours.setdefault(folder, []).append(name)
    groups += [_group(f"Your own skills in {f} (not in the profile)", "yours", v) for f, v in sorted(yours.items())]
    groups.append(_group("Skills built into Codex", "agent", own))
    groups.append(_group("Tools built into Codex", "agent", _codex_tools(items)))
    groups.append(_group("MCP servers", "yours", [m.get("name", "?") for m in servers if m.get("enabled", True)]))
    return groups, {n for n, _ in found}, ["Codex may hold back some tools until it needs them; those aren't listed."]

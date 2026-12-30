"""Per-session skill sets for `nak run <agent> --profile <name>`.

The session gets the profile's active set without touching the agent's skills folder:
compared with what nak has linked there now, extra skills are added and missing ones
hidden, each by a mechanism the agent supports for one session. targets.toml names
the mechanism per agent (session_add / session_remove); an agent without one refuses
rather than falling back to switching the global set.

  session_add    "add-dir"          link the skills into <dir>/.claude/skills and pass
                                    --add-dir <dir> (Claude Code)
  session_remove "skill-overrides"  --settings <dir>/settings.json with {"skillOverrides": {"<name>": "off"}} (Claude Code)
                 "skills-config"    -c 'skills.config=[{name="<name>",enabled=false}]' (Codex)

A .toml profile's `tools` list (neutral names) limits the session's tools:

  session_tools  "tools-flag"       --tools <the agent's names, comma-separated>, plus the
                                    tools that keep skills usable (session_tools_always)
                                    (Claude Code)
                 missing            the agent can't; nak run refuses a profile with tools

Session folders (<dir>) are run/<agent>/<hash of exactly what they hold>, so different
skill sets never share one and sessions can run side by side. prepare() changes only
what differs, so starting a session never disturbs one already using the folder.
prune() removes folders not started for KEEP_DAYS.

Checked live 2026-12-14: Claude Code 2.1.316 (both), Codex 0.153.4 (remove; adding
would need a second CODEX_HOME, i.e. a copy of the sign-in). Antigravity 1.5.30 has
no documented setting for skills, so it has neither.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from nak.core import plan as planmod
from nak.core.errors import CoreError
from nak.core.state import Agent, State

MANIFEST = "skills.json"
ADD_KINDS = ("add-dir",)
REMOVE_KINDS = ("skill-overrides", "skills-config")


@dataclass
class Session:
    agent: str
    profile: str
    add: list[str]                      # in the profile, not linked: added for this session
    remove: list[str]                   # linked by nak, not in the profile: hidden for this session
    keep: list[str]                     # linked and in the profile
    flags: list[str]                    # agent arguments that do the above
    tools: list[str] | None = None      # the agent's own tool names, when the profile limits them
    session_dir: Path | None = None     # holds the added skills' links (add-dir)
    sources: dict = field(default_factory=dict)     # added skill name -> its folder in the repo
    settings: dict | None = None        # written to <session_dir>/settings.json (skill-overrides)
    mcp: dict | None = None             # written to <session_dir>/mcp.json (session_mcp = "mcp-config")
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"agent": self.agent, "profile": self.profile, "add": self.add, "remove": self.remove,
                "keep": self.keep, "flags": self.flags, "tools": self.tools,
                "session_dir": str(self.session_dir) if self.session_dir else None,
                "settings": self.settings, "warnings": self.warnings}


def run_dir() -> Path:
    return planmod.state_dir() / "run"


def _present(agent: Agent, repo: Path) -> tuple[set[str], set[str]]:
    """(names nak has linked in the agent's skills folder, names of anything else there)."""
    owned, other = set(), set()
    if agent.skills.is_dir():
        for c in agent.skills.iterdir():
            (owned if planmod.read_entry(c, repo).owned else other).add(c.name)
    return owned, other


def build(now: State, target: State, agent_id: str, as_if_applied: bool = False) -> Session:
    """now: the machine's current state (what's linked); target: loaded with the session's
    profile. as_if_applied: pretend the profile's skills are what's linked, so only what
    applying can't fix is refused."""
    if agent_id not in now.agents:
        raise CoreError("unknown_agent", f"no agent '{agent_id}' in targets.toml ({', '.join(now.agents)})")
    if target.errors:
        raise CoreError("profile_errors", f"profile '{target.profile}' has errors: "
                                          + "; ".join(e.message for e in target.errors))
    agent = now.agents[agent_id]
    want = {s.name: s for s in target.active[agent_id]}
    owned, other = (set(want), set()) if as_if_applied else _present(agent, now.repo)
    s = Session(agent_id, target.profile, add=sorted(set(want) - owned - other),
                remove=sorted(owned - set(want)), keep=sorted(owned & set(want)), flags=[])
    clash = sorted(set(want) & other)
    if clash:
        s.warnings.append(f"not added, something else with the same name is in {agent.skills}: {', '.join(clash)}")

    add_kind, remove_kind = agent.config.get("session_add"), agent.config.get("session_remove")
    fix = ("This is the machine's profile, so nak plan / nak apply links them for every session"
           if target.profile == now.profile else f"Switch for every session with nak profile {target.profile}")
    if s.add and add_kind not in ADD_KINDS:
        raise CoreError("session_unsupported",
                        f"{agent.name} can't add skills for one session (profile '{target.profile}' adds "
                        f"{', '.join(s.add)}). {fix}, or reach them through help.")
    if s.remove and remove_kind not in REMOVE_KINDS:
        raise CoreError("session_unsupported",
                        f"{agent.name} can't hide skills for one session (profile '{target.profile}' drops "
                        f"{', '.join(s.remove)}). {fix}.")

    servers = (target.session or {}).get("mcp") or []
    folder = run_dir() / agent_id / folder_key({n: want[n].path for n in s.add}, s.remove, servers)
    if s.add:                                               # add-dir
        s.session_dir = folder
        s.sources = {n: want[n].path for n in s.add}
        s.flags += ["--add-dir", str(folder)]
    if s.remove and remove_kind == "skill-overrides":
        # a file, not inline JSON: npm installs agents as .cmd shims, and cmd.exe re-parses arguments
        s.session_dir = folder
        s.settings = {"skillOverrides": {n: "off" for n in s.remove}}
        s.flags += ["--settings", str(folder / "settings.json")]
    elif s.remove and remove_kind == "skills-config":
        rules = ",".join(f"{{name={json.dumps(n)},enabled=false}}" for n in s.remove)
        s.flags += ["-c", f"skills.config=[{rules}]"]
    if servers:
        from nak.core import mcp as mcpmod
        mflags, mfile = mcpmod.session_flags(now, agent_id, servers, folder)
        if mfile is not None:
            s.session_dir = folder
            s.mcp = mfile
        s.flags += mflags
    tools = (target.session or {}).get("tools")
    if tools is not None:
        if agent.config.get("session_tools") != "tools-flag":
            raise CoreError("session_unsupported",
                            f"{agent.name} can't limit a session's tools (profile '{target.profile}' lists tools: "
                            f"{', '.join(tools)}). Use a profile without tools for {agent.name}.")
        names = []
        for t in tools:
            v = (agent.config.get("tools") or {}).get(t)
            for x in ([v] if isinstance(v, str) else (v or [])):
                if x not in names:
                    names.append(x)
        for x in agent.config.get("session_tools_always") or []:
            if x not in names:
                names.append(x)
        s.tools = names
        s.flags += ["--tools", ",".join(names)]
    return s


def folder_key(add: dict[str, Path], remove: list[str], mcp: list[str] | None = None) -> str:
    """A session folder's name: a hash of exactly what it holds (added skills with their
    source folders, hidden skills, MCP servers). Different sets never share a folder, so
    starting one session can't change another that's running."""
    body = {"add": sorted((n, str(p)) for n, p in add.items()), "remove": sorted(remove)}
    if mcp:
        body["mcp"] = sorted(mcp)
    body = json.dumps(body)
    return hashlib.sha256(body.encode()).hexdigest()[:16]


def _write_if_changed(f: Path, text: str):
    if f.is_file() and f.read_text(encoding="utf-8") == text:
        return
    tmp = f.with_name(f".{f.name}.nak-tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, f)


def _correct(path: Path, src: Path, repo: Path) -> bool:
    e = planmod.read_entry(path, repo)
    if e.kind in planmod.LINK_KINDS:
        return planmod._same(e.target, src)
    if e.kind == "copy":
        return planmod._same(e.target, src) and e.hash == planmod.tree_hash(src)
    return False


def _ours(e) -> bool:
    """nak made it: it points into the repo, or at a skill nak ships (nak author sessions;
    nak/skills is outside the repo when nak isn't installed from this checkout)."""
    if e.owned:
        return True
    from nak.core import bundled
    return e.target is not None and planmod._inside(e.target, bundled.bundled_dir())


def prepare(s: Session, agent: Agent, repo: Path) -> None:
    """Bring the session folder to what it should hold, changing only what differs:
    settings.json (skillOverrides) or none, .claude/skills with exactly the added skills,
    and skills.json naming them. A session already using the folder sees no change unless
    something was wrong (or a copied skill changed in the repo). Only nak's own links and
    copies are removed; anything else there stops the run. Runs under nak's lock."""
    if s.session_dir is None:
        return
    with planmod.lock():
        s.session_dir.mkdir(parents=True, exist_ok=True)
        settings = s.session_dir / "settings.json"
        if s.settings is not None:
            _write_if_changed(settings, json.dumps(s.settings, indent=2) + "\n")
        elif settings.exists():
            settings.unlink()
        mcpf = s.session_dir / "mcp.json"
        if s.mcp is not None:
            _write_if_changed(mcpf, json.dumps(s.mcp, indent=2) + "\n")
        elif mcpf.exists():
            mcpf.unlink()
        folder = s.session_dir / ".claude" / "skills"
        folder.mkdir(parents=True, exist_ok=True)
        mode = planmod.resolve_mode("auto")
        if mode == "junction" and agent.config.get("junctions", True) is False:
            mode = "copy"
        for c in folder.iterdir():
            if c.name in s.sources and _correct(c, s.sources[c.name], repo):
                continue                                        # already right: leave it alone
            e = planmod.read_entry(c, repo)
            if not _ours(e):
                raise CoreError("session_dir_dirty", f"{c} wasn't made by nak; remove it and run again")
            if e.kind == "copy":
                shutil.rmtree(c)
            else:
                planmod._remove_link(c)
        for name, src in s.sources.items():
            if not os.path.lexists(folder / name):
                planmod._create(mode, src, folder / name, None)
        _write_if_changed(s.session_dir / MANIFEST, json.dumps(
            {"agent": s.agent, "add": sorted(s.sources), "remove": s.remove}, indent=2) + "\n")
        os.utime(s.session_dir / MANIFEST)                      # last used, for prune()


def prune(agent_id: str, repo: Path, keep: Path | None = None, now: float | None = None) -> list[Path]:
    """Remove session folders not started for KEEP_DAYS (by skills.json's time). Only
    folders holding nothing but nak's own entries are removed; keep is never removed."""
    base = run_dir() / agent_id
    if not base.is_dir():
        return []
    cutoff = (now or time.time()) - planmod.KEEP_DAYS * 86400
    gone = []
    for d in base.iterdir():
        manifest = d / MANIFEST
        if d == keep or not d.is_dir() or not manifest.is_file() or manifest.stat().st_mtime > cutoff:
            continue
        skills = d / ".claude" / "skills"
        entries = list(skills.iterdir()) if skills.is_dir() else []
        if not all(_ours(planmod.read_entry(c, repo)) for c in entries):
            continue
        if any(c.name not in (MANIFEST, "settings.json", "mcp.json", ".claude") for c in d.iterdir()):
            continue
        for c in entries:
            shutil.rmtree(c) if planmod.read_entry(c, repo).kind == "copy" else planmod._remove_link(c)
        shutil.rmtree(d)
        gone.append(d)
    return gone


def command(agent: Agent, s: Session, extra: list[str]) -> list[str]:
    exe = shutil.which(agent.cli)
    if exe is None:
        raise CoreError("not_installed", f"{agent.cli} isn't on PATH; is {agent.name} installed?")
    return [exe, *s.flags, *extra]


def display(agent: Agent, s: Session, extra: list[str]) -> list[str]:
    """The command as a person would type it (no PATH lookup), for --dry-run."""
    return [agent.cli, *s.flags, *extra]

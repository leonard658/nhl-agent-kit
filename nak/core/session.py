"""Per-session skill sets for `nak run <agent> --profile <name>`.

The session gets the profile's active set without touching the agent's skills folder:
compared with what nak has linked there now, extra skills are added and missing ones
hidden, each by a mechanism the agent supports for one session. targets.toml names
the mechanism per agent (session_add / session_remove); an agent without one refuses
rather than falling back to switching the global set.

  session_add    "add-dir"          link the skills into <dir>/.claude/skills and pass
                                    --add-dir <dir> (Claude Code)
  session_remove "skill-overrides"  --settings '{"skillOverrides": {"<name>": "off"}}' (Claude Code)
                 "skills-config"    -c 'skills.config=[{name="<name>",enabled=false}]' (Codex)

Checked live 2026-12-14: Claude Code 2.1.316 (both), Codex 0.153.4 (remove; adding
would need a second CODEX_HOME, i.e. a copy of the sign-in). Antigravity 1.5.30 has
no documented setting for skills, so it has neither.
"""
from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from nak.core import plan as planmod
from nak.core.errors import CoreError
from nak.core.state import Agent, State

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
    session_dir: Path | None = None     # holds the added skills' links (add-dir)
    sources: dict = field(default_factory=dict)     # added skill name -> its folder in the repo
    settings: dict | None = None        # written to <session_dir>/settings.json (skill-overrides)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"agent": self.agent, "profile": self.profile, "add": self.add, "remove": self.remove,
                "keep": self.keep, "flags": self.flags,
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


def build(now: State, target: State, agent_id: str) -> Session:
    """now: the machine's current state (what's linked); target: loaded with the session's profile."""
    if agent_id not in now.agents:
        raise CoreError("unknown_agent", f"no agent '{agent_id}' in targets.toml ({', '.join(now.agents)})")
    if target.errors:
        raise CoreError("profile_errors", f"profile '{target.profile}' has errors: "
                                          + "; ".join(e.message for e in target.errors))
    agent = now.agents[agent_id]
    want = {s.name: s for s in target.active[agent_id]}
    owned, other = _present(agent, now.repo)
    s = Session(agent_id, target.profile, add=sorted(set(want) - owned - other),
                remove=sorted(owned - set(want)), keep=sorted(owned & set(want)), flags=[])
    clash = sorted(set(want) & other)
    if clash:
        s.warnings.append(f"not added, something else with the same name is in {agent.skills}: {', '.join(clash)}")

    add_kind, remove_kind = agent.config.get("session_add"), agent.config.get("session_remove")
    fix = ("This is the machine's profile, so nak plan / nak apply links them for every session"
           if target.profile == now.profile else
           f"Switch for every session with nak profile {target.profile}")
    if s.add and add_kind not in ADD_KINDS:
        raise CoreError("session_unsupported",
                        f"{agent.name} can't add skills for one session (profile '{target.profile}' adds "
                        f"{', '.join(s.add)}). {fix}, or reach them through help.")
    if s.remove and remove_kind not in REMOVE_KINDS:
        raise CoreError("session_unsupported",
                        f"{agent.name} can't hide skills for one session (profile '{target.profile}' drops "
                        f"{', '.join(s.remove)}). {fix}.")

    folder = run_dir() / agent_id / target.profile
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
    return s


def prepare(s: Session, agent: Agent, repo: Path) -> None:
    """Write the session folder: settings.json (or none), and .claude/skills holding exactly
    the added skills. Only nak's own links and copies are removed from it; anything else
    there stops the run."""
    if s.session_dir is None:
        return
    s.session_dir.mkdir(parents=True, exist_ok=True)
    settings = s.session_dir / "settings.json"
    if s.settings is not None:
        settings.write_text(json.dumps(s.settings, indent=2) + "\n", encoding="utf-8")
    elif settings.exists():
        settings.unlink()
    folder = s.session_dir / ".claude" / "skills"
    folder.mkdir(parents=True, exist_ok=True)
    mode = planmod.resolve_mode("auto")
    if mode == "junction" and agent.config.get("junctions", True) is False:
        mode = "copy"
    for c in folder.iterdir():
        e = planmod.read_entry(c, repo)
        if not e.owned:
            raise CoreError("session_dir_dirty", f"{c} wasn't made by nak; remove it and run again")
        if e.kind == "copy":
            shutil.rmtree(c)
        else:
            planmod._remove_link(c)
    for name, src in s.sources.items():
        planmod._create(mode, src, folder / name, None)


def command(agent: Agent, s: Session, extra: list[str]) -> list[str]:
    exe = shutil.which(agent.cli)
    if exe is None:
        raise CoreError("not_installed", f"{agent.cli} isn't on PATH; is {agent.name} installed?")
    return [exe, *s.flags, *extra]


def display(agent: Agent, s: Session, extra: list[str]) -> list[str]:
    """The command as a person would type it (no PATH lookup), for --dry-run."""
    return [agent.cli, *s.flags, *extra]

"""What the commands do. The CLI and TUI call only this module (and format its results).

Each function returns plain data (dicts, lists, Plan) and raises CoreError on failure.
Agent folders are written only through plan.apply / plan.undo. The only other files
written here are nak's own per-machine choices, ~/.config/nak/enabled and
~/.config/nak/profile.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

from nak.core import plan as planmod
from nak.core import state as statemod
from nak.core.errors import CoreError
from nak.core.plan import Plan
from nak.core.state import State


def load(profile: str | None = None) -> State:
    return statemod.load(profile=profile)


def _problems(st: State) -> list[dict]:
    return [{"level": p.level, "code": p.code, "message": p.message} for p in st.problems]


# ---------------------------------------------------------------- list / show

def list_skills(which: str | None = None) -> dict:
    """which: None (live + deprecated), "enabled", "library" or "deprecated"."""
    st = load()
    rows = []
    for s in list(st.skills.values()) + list(st.deprecated.values()):
        active_for = [a for a, skills in st.active.items() if s in skills]
        status = "deprecated" if s.deprecated else ("active" if active_for else "library")
        if which == "enabled" and status != "active":
            continue
        if which == "library" and status != "library":
            continue
        if which == "deprecated" and status != "deprecated":
            continue
        if which is None and status == "deprecated":
            continue                                    # hidden unless asked for
        rows.append({"name": s.name, "status": status, "source": s.source, "agent": s.agent,
                     "owner": s.owner, "active_for": active_for, "description": s.description,
                     "path": s.path.relative_to(st.repo).as_posix()})
    rows.sort(key=lambda r: r["name"])
    return {"profile": st.profile, "skills": rows, "problems": _problems(st)}


def show(name: str) -> dict:
    st = load()
    s = st.skills.get(name) or st.deprecated.get(name)
    if s is None:
        raise CoreError("unknown_skill", f"no skill named '{name}' (see nak list)")
    return {"name": s.name, "deprecated": s.deprecated, "path": s.path.relative_to(st.repo).as_posix(),
            "dir": str(s.path),                 # where the skill's scripts/ and references/ are
            "text": (s.path / "SKILL.md").read_text(encoding="utf-8")}


# ---------------------------------------------------------------- agents

def agents() -> dict:
    """Each agent: installed, signed in, its skills folder, how many skills should be linked
    there and how many nak has linked. Sign-in is optional; nak links skills either way."""
    from nak.core import status as statusmod
    st = load()
    found = statusmod.all_status(st.agents)
    rows = []
    for a, agent in st.agents.items():
        folder = agent.skills
        linked = 0
        if folder.is_dir():
            linked = sum(1 for c in folder.iterdir() if planmod.read_entry(c, st.repo).owned)
        rows.append({**found[a].to_dict(), "skills_folder": str(folder),
                     "active": len(st.active[a]), "linked": linked})
    return {"agents": rows, "problems": _problems(st)}


# ---------------------------------------------------------------- plan / apply / undo

def make_plan(mode: str = "auto", prune: bool = False) -> tuple[State, Plan]:
    st = load()
    return st, planmod.build(st, mode, prune)


def apply(p: Plan) -> dict:
    return planmod.apply(p)


def undo() -> dict:
    return planmod.undo()


# ---------------------------------------------------------------- enable / disable

def _enabled_file() -> Path:
    return statemod.config_dir() / "enabled"


def _parse_line(line: str) -> tuple[str, str | None] | None:
    body = line.split("#", 1)[0].split()
    if not body or len(body) > 2:
        return None
    return body[0].lstrip("+-"), (body[1] if len(body) == 2 else None)


def set_enabled(name: str, on: bool, agent: str | None = None) -> dict:
    """Turn a skill on or off on this machine (all agents, or one). Doesn't touch agent
    folders; run plan / apply afterwards. Rewrites only the lines about this skill."""
    st = load()
    if agent is not None and agent not in st.agents:
        raise CoreError("unknown_agent", f"no agent '{agent}' in targets.toml ({', '.join(st.agents)})")
    if name not in st.skills:
        if name in st.deprecated:
            if on:
                raise CoreError("deprecated_skill", f"'{name}' is deprecated; nak restore {name} first")
        else:
            raise CoreError("unknown_skill", f"no skill named '{name}' (see nak list)")
    skill = st.skills.get(name)
    if on and agent and not skill.available_to(agent):
        raise CoreError("wrong_agent", f"'{name}' is a {skill.agent}-only skill")
    targets = [a for a in ([agent] if agent else st.agents) if skill is None or skill.available_to(a)]
    if on and not targets:
        raise CoreError("wrong_agent", f"'{name}' can't be linked into any agent")

    f = _enabled_file()
    lines = f.read_text(encoding="utf-8").splitlines() if f.is_file() else []

    def ours(line):
        parsed = _parse_line(line)
        return parsed is not None and parsed[0] == name and (agent is None or parsed[1] == agent)

    kept = [l for l in lines if not ours(l)]
    removed = len(lines) - len(kept)

    def write(ls):
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("".join(l + "\n" for l in ls), encoding="utf-8")

    def satisfied():
        s2 = load()
        return all((name in [x.name for x in s2.active[a]]) == on for a in targets)

    before = {a: name in [x.name for x in st.active[a]] for a in targets}
    added = None
    if removed:
        write(kept)
    if not satisfied():
        added = ("" if on else "-") + name + (f" {agent}" if agent else "")
        write(kept + [added])
        if not satisfied():
            write(lines)                                   # put it back as it was
            raise CoreError("not_applied", f"couldn't turn '{name}' {'on' if on else 'off'}; "
                                           f"check {f} for conflicting lines")
    after = {a: name in [x.name for x in load().active[a]] for a in targets}
    return {"skill": name, "on": on, "agent": agent, "changed": before != after,
            "active": after, "line_added": added, "lines_removed": removed, "file": str(f)}


# ---------------------------------------------------------------- profiles

PROFILE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")


def _profile_file() -> Path:
    return statemod.config_dir() / "profile"


def _check_profile(st: State, name: str):
    if not PROFILE_NAME.match(name) or name.endswith(".txt"):
        raise CoreError("bad_profile_name", f"'{name}' isn't a profile name (letters, digits, - _ .)")
    if name not in statemod.profile_names(st.repo):
        have = ", ".join(statemod.profile_names(st.repo)) or "none"
        raise CoreError("unknown_profile", f"no profile '{name}' (profiles/{name}.txt); have: {have}")


def profiles() -> dict:
    """Every profile in profiles/, its skills and which one this machine uses."""
    st = load()
    rows = []
    for name in statemod.profile_names(st.repo):
        lines = statemod._read_list(st.repo / "profiles" / f"{name}.txt")
        rows.append({"name": name, "current": name == st.profile, "skills": [l for _, l in lines]})
    return {"current": st.profile, "profiles": rows, "problems": _problems(st)}


def set_profile(name: str) -> dict:
    """Choose this machine's profile. Refuses one that doesn't exist or whose active set
    has errors (an unknown skill), so a bad choice never stops nak plan. Doesn't touch
    agent folders; run plan / apply afterwards."""
    st = load()
    _check_profile(st, name)
    preview = load(profile=name)
    if preview.errors:
        raise CoreError("profile_errors", f"profile '{name}' has errors: "
                                          + "; ".join(e.message for e in preview.errors))
    previous = st.profile
    f = _profile_file()
    if previous != name or not f.is_file():
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(name + "\n", encoding="utf-8")
    return {"profile": name, "previous": previous, "changed": previous != name, "file": str(f)}


# ---------------------------------------------------------------- run

def run(agent: str, profile: str | None = None, extra: list[str] | None = None,
        dry_run: bool = False) -> dict:
    """Start an agent with a profile's skill set for that session only (nak/core/session.py).
    The agent's skills folder is never touched. dry_run: work out the command, write nothing."""
    from nak.core import session as sessmod
    extra = list(extra or [])
    now = load()
    if profile is not None:
        _check_profile(now, profile)
    s = sessmod.build(now, load(profile=profile or now.profile), agent)
    a = now.agents[agent]
    out = {**s.to_dict(), "command": sessmod.display(a, s, extra), "dry_run": dry_run, "exit_code": None}
    if dry_run:
        return out
    cmd = sessmod.command(a, s, extra)
    sessmod.prepare(s, a, now.repo)
    with planmod.lock():
        out["pruned"] = [str(p) for p in sessmod.prune(agent, now.repo, keep=s.session_dir)]
    out["exit_code"] = subprocess.run(cmd).returncode      # the agent gets this terminal
    return out


# ---------------------------------------------------------------- sync

def git_pull(repo: Path) -> dict:
    """git pull --ff-only, if the repo is a git checkout with an upstream branch."""
    def git(*args):
        return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                              stdin=subprocess.DEVNULL)
    try:
        inside = git("rev-parse", "--is-inside-work-tree")
    except FileNotFoundError:
        return {"pulled": False, "note": "git not found; skipped git pull"}
    if inside.returncode != 0 or inside.stdout.strip() != "true":
        return {"pulled": False, "note": "not a git checkout; skipped git pull"}
    if git("rev-parse", "--abbrev-ref", "@{u}").returncode != 0:
        return {"pulled": False, "note": "this branch has no upstream; skipped git pull"}
    r = git("pull", "--ff-only")
    if r.returncode != 0:
        raise CoreError("pull_failed", f"git pull --ff-only failed: {(r.stderr or r.stdout).strip()}")
    return {"pulled": True, "note": r.stdout.strip()}

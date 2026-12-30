"""What the commands do. The CLI and TUI call only this module (and format its results).

Each function returns plain data (dicts, lists, Plan) and raises CoreError on failure.
Agent folders are written only through plan.apply / plan.undo. The only other files
written here are nak's own per-machine choices, ~/.config/nak/enabled and
~/.config/nak/profile, and a new profiles/<name>.txt from save_profile (never an
existing one).
"""
from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from nak.core import paths
from nak.core import plan as planmod
from nak.core import state as statemod
from nak.core.errors import CoreError
from nak.core.plan import Plan
from nak.core.state import State


def load(profile: str | None = None, enabled: str | None = None) -> State:
    return statemod.load(profile=profile, enabled=enabled)


def _problems(st: State) -> list[dict]:
    return [{"level": p.level, "code": p.code, "message": p.message} for p in st.problems]


# ---------------------------------------------------------------- list / show

def _rel(st: State, p: Path) -> str:
    try:
        return p.relative_to(st.repo).as_posix()
    except ValueError:
        return str(p)                               # a bundled skill from an installed (non-editable) nak


def find_skill(st: State, name: str):
    """A live or deprecated repo skill, else a skill nak ships (nak/skills/), else None."""
    from nak.core import bundled
    return st.skills.get(name) or st.deprecated.get(name) or bundled.bundled_skills().get(name)


def list_skills(which: str | None = None, group: str | None = None) -> dict:
    """which: None (live + deprecated), "enabled", "library" or "deprecated". The library
    also lists the skills nak ships (source "nak"), which are never linked, so help finds them.
    group: only skills in that group or the groups below it ("frontend" or "frontend/")."""
    from nak.core import bundled
    st = load()
    rows = []
    if group is not None:
        if group.strip("/") not in statemod.groups(st.skills) | statemod.groups(st.deprecated):
            known = ", ".join(sorted(statemod.groups(st.skills))) or "none"
            raise CoreError("unknown_group", f"no group named '{group}' (groups: {known})")
    if which == "library" and group is None:        # what help reads; nak list leaves them out
        for s in bundled.bundled_skills().values():
            rows.append({"name": s.name, "status": "library", "source": "nak", "agent": None, "owner": None,
                         "group": None, "active_for": [], "description": s.description, "path": _rel(st, s.path)})
    for s in list(st.skills.values()) + list(st.deprecated.values()):
        if group is not None and not statemod.in_group(s, group):
            continue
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
        row = {"name": s.name, "status": status, "source": s.source, "agent": s.scope,
               "owner": s.owner, "group": s.group, "active_for": active_for, "description": s.description,
               "path": s.path.relative_to(st.repo).as_posix()}
        if s.deprecated:
            from nak.core import retire
            row["deprecated"] = retire.read_info(s.path)
        rows.append(row)
    rows.sort(key=lambda r: r["name"])
    proj = project_items() if which in (None, "enabled") else {"root": None, "items": []}
    project = [i for i in proj["items"] if i["kind"] == "skill"]
    return {"profile": st.profile, "skills": rows, "project": project, "project_root": proj["root"],
            "problems": _problems(st)}


def show(name: str) -> dict:
    st = load()
    s = find_skill(st, name)
    if s is None:
        raise CoreError("unknown_skill", f"no skill named '{name}' (see nak list)")
    return {"name": s.name, "deprecated": s.deprecated, "source": s.source, "group": getattr(s, "group", None),
            "path": _rel(st, s.path),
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


def _read_enabled() -> str:
    f = _enabled_file()
    return f.read_text(encoding="utf-8") if f.is_file() else ""


def _write_enabled(text: str):
    f = _enabled_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding="utf-8")


def _active(st: State, name: str, agents) -> dict[str, bool]:
    return {a: name in [x.name for x in st.active[a]] for a in agents}


def _toggle(text: str, name: str, on: bool, agent: str | None) -> tuple[str, dict]:
    """The enabled file's text after turning a skill on or off (all agents, or one).
    Pure: reads the repo, writes nothing. Changes only the lines about this skill: drops
    them, and adds one line only if that's still needed. A name ending in "/" is a group."""
    st = load(enabled=text)
    if agent is not None and agent not in st.agents:
        raise CoreError("unknown_agent", f"no agent '{agent}' in targets.toml ({', '.join(st.agents)})")
    if statemod.is_group_ref(name):
        return _toggle_group(text, st, name, on, agent)
    if name not in st.skills:
        if name in st.deprecated:
            if on:
                raise CoreError("deprecated_skill", f"'{name}' is deprecated; nak restore {name} first")
        else:
            raise CoreError("unknown_skill", f"no skill named '{name}' (see nak list)")
    skill = st.skills.get(name)
    if on and agent and not skill.available_to(agent):
        raise CoreError("wrong_agent", f"'{name}' is only for {skill.scope}")
    targets = [a for a in ([agent] if agent else st.agents) if skill is None or skill.available_to(a)]
    if on and not targets:
        raise CoreError("wrong_agent", f"'{name}' can't be linked into any agent")

    lines = text.splitlines()

    def ours(line):
        parsed = _parse_line(line)
        return parsed is not None and parsed[0] == name and (agent is None or parsed[1] == agent)

    def join(ls):
        return "".join(l + "\n" for l in ls)

    def satisfied(t):
        return all(v == on for v in _active(load(enabled=t), name, targets).values())

    kept = [l for l in lines if not ours(l)]
    removed = len(lines) - len(kept)
    new = join(kept) if removed else text
    added = None
    if not satisfied(new):
        added = ("" if on else "-") + name + (f" {agent}" if agent else "")
        new = join(kept + [added])
        if not satisfied(new):
            raise CoreError("not_applied", f"couldn't turn '{name}' {'on' if on else 'off'}; "
                                           f"check {_enabled_file()} for conflicting lines")
    before, after = _active(st, name, targets), _active(load(enabled=new), name, targets)
    return new, {"skill": name, "on": on, "agent": agent, "changed": before != after,
                 "active": after, "line_added": added, "lines_removed": removed}


def _toggle_group(text: str, st: State, ref: str, on: bool, agent: str | None) -> tuple[str, dict]:
    """_toggle for a group ("frontend/"): one line for the group; lines about the group or
    its skills (for the same agents) are dropped first, so the group line decides."""
    ref = ref.strip("/") + "/"
    if ref.strip("/") not in statemod.groups(st.skills) | statemod.groups(st.deprecated):
        known = ", ".join(g + "/" for g in sorted(statemod.groups(st.skills))) or "none"
        raise CoreError("unknown_group", f"no group named '{ref}' (groups: {known})")
    members = statemod.expand(ref, st.skills)
    targets = [a for a in ([agent] if agent else st.agents)]
    pairs = [(n, a) for n in members for a in targets if st.skills[n].available_to(a)]
    if on and not pairs:
        raise CoreError("empty_group", f"'{ref}' has no live skill that can be linked"
                                       + (f" into {agent}" if agent else ""))

    def states(s: State) -> dict[str, dict[str, bool]]:
        out = {}
        for n, a in pairs:
            out.setdefault(n, {})[a] = n in [x.name for x in s.active[a]]
        return out

    def ours(line):
        parsed = _parse_line(line)
        if parsed is None or (agent is not None and parsed[1] != agent):
            return False
        return parsed[0].strip("/") + "/" == ref if parsed[0].endswith("/") else parsed[0] in members

    lines = text.splitlines()
    kept = [l for l in lines if not ours(l)]
    removed = len(lines) - len(kept)
    join = lambda ls: "".join(l + "\n" for l in ls)
    satisfied = lambda t: all(v == on for per in states(load(enabled=t)).values() for v in per.values())
    new = join(kept) if removed else text
    added = None
    if not satisfied(new):
        added = ("" if on else "-") + ref + (f" {agent}" if agent else "")
        new = join(kept + [added])
        if not satisfied(new):
            raise CoreError("not_applied", f"couldn't turn '{ref}' {'on' if on else 'off'}; "
                                           f"check {_enabled_file()} for conflicting lines")
    before, after = states(st), states(load(enabled=new))
    return new, {"skill": ref, "group": True, "skills": members, "on": on, "agent": agent,
                 "changed": before != after, "active": after, "line_added": added, "lines_removed": removed}


def set_enabled(name: str, on: bool, agent: str | None = None) -> dict:
    """Turn a skill on or off on this machine (all agents, or one). Doesn't touch agent
    folders; run plan / apply afterwards. Rewrites only the lines about this skill."""
    old = _read_enabled()
    new, info = _toggle(old, name, on, agent)
    if new != old:
        _write_enabled(new)
    return {**info, "file": str(_enabled_file())}


# ---------------------------------------------------------------- pending changes (TUI)

@dataclass(frozen=True)
class Change:
    skill: str
    on: bool
    agent: str | None = None            # None: every agent


def preview(changes: list[Change], mode: str = "auto") -> dict:
    """What a list of pending on/off changes would do, writing nothing: the enabled file's
    new text and the plan for it. Changes are applied in order (a later one wins).
    Returns {"base", "enabled", "changes", "plan"}; pass the whole dict to apply_changes."""
    base = _read_enabled()
    text, results = base, []
    for c in changes:
        text, info = _toggle(text, c.skill, c.on, c.agent)
        results.append(info)
    return {"base": base, "enabled": text, "changes": results,
            "plan": planmod.build(load(enabled=text), mode)}


def _steps(p: Plan) -> list[dict]:
    return [s.to_dict() for s in p.steps] + [f.to_dict() for f in p.files] + [c.to_dict() for c in p.commands]


def apply_changes(pv: dict) -> dict:
    """Write a preview's enabled file and apply its plan, together under nak's lock.
    Refuses if the enabled file or the agents' folders changed since the preview (the plan
    shown must be the plan applied). If applying fails, the enabled file is put back; the
    links already made stay in the journal, and nak undo reverts them."""
    f = _enabled_file()
    with planmod.lock():
        if _read_enabled() != pv["base"]:
            raise CoreError("stale_changes", f"{f} changed since the preview; preview again")
        p = planmod.build(load(enabled=pv["enabled"]), pv["plan"].mode)
        if p.errors:
            raise CoreError("state_errors", "fix these first: " + "; ".join(e.message for e in p.errors))
        if _steps(p) != _steps(pv["plan"]):
            raise CoreError("stale_plan", "the agents' skills folders changed since the preview; preview again")
        existed = f.is_file()
        written = pv["enabled"] != pv["base"]
        if written:
            _write_enabled(pv["enabled"])
        try:
            rec = planmod.apply_locked(p)
        except BaseException:
            if written:
                if existed:
                    _write_enabled(pv["base"])
                else:
                    f.unlink()
            raise
    return {"changes": pv["changes"], "enabled_written": written, "file": str(f), "record": rec}


# ---------------------------------------------------------------- profiles

PROFILE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")


def _profile_file() -> Path:
    return statemod.config_dir() / "profile"


def _check_profile(st: State, name: str):
    if not PROFILE_NAME.match(name) or name.endswith((".txt", ".toml")):
        raise CoreError("bad_profile_name", f"'{name}' isn't a profile name (letters, digits, - _ .)")
    if name not in statemod.profile_names(st.repo):
        have = ", ".join(statemod.profile_names(st.repo)) or "none"
        raise CoreError("unknown_profile", f"no profile '{name}' (profiles/{name}.txt or .toml); have: {have}")


def profiles() -> dict:
    """Every profile in profiles/, its skills and which one this machine uses."""
    st = load()
    rows = []
    for name in statemod.profile_names(st.repo):
        skills = [s for _, s in statemod.profile_skills(st.repo, name, [])]
        rows.append({"name": name, "current": name == st.profile, "skills": skills,
                     **statemod.profile_session(st.repo, name)})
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


def save_profile(name: str) -> dict:
    """Save this machine's active set as profiles/<name>.txt in the repo (commit it to share
    it). A profile is one list for every agent, so it holds every skill active for at least
    one agent; skills on for only some agents are listed in `differs`. Never overwrites."""
    st = load()
    if not PROFILE_NAME.match(name) or name.endswith((".txt", ".toml")):
        raise CoreError("bad_profile_name", f"'{name}' isn't a profile name (letters, digits, - _ .)")
    f = st.repo / "profiles" / f"{name}.txt"
    if f.exists() or name in statemod.profile_names(st.repo):
        raise CoreError("profile_exists", f"profiles/{name}.txt already exists; pick another name")
    if st.errors:
        raise CoreError("state_errors", "fix these first: " + "; ".join(e.message for e in st.errors))
    names = sorted({s.name for skills in st.active.values() for s in skills})
    differs = sorted(n for n in names
                     if not all(any(s.name == n for s in st.active[a])
                                for a in st.agents if st.skills[n].available_to(a)))
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name(f".{f.name}.nak-tmp")
    tmp.write_text(f"# saved by nak from profile '{st.profile}' plus this machine's changes\n"
                   + "".join(n + "\n" for n in names), encoding="utf-8")
    os.replace(tmp, f)
    return {"profile": name, "file": str(f), "skills": names, "differs": differs, "from": st.profile}


# ---------------------------------------------------------------- history

def history() -> dict:
    """The change journal, newest first: what each apply linked and removed, and whether
    `nak undo` would revert it next."""
    recs = planmod.history()
    nxt = next((r["id"] for r in recs if r["status"] in ("applied", "partial") and r["steps"]), None)
    rows = []
    for r in recs:
        ops_ = [o for o in r.get("steps", []) if o.get("op") in ("create", "remove")]
        written = [Path(o["path"]).as_posix() for o in r.get("steps", []) if o.get("op") == "file" and o.get("kind") != "nak"]
        rows.append({"id": r["id"], "when": _when(r["id"]), "status": r["status"],
                     "linked": [Path(o["path"]).name + " → " + Path(o["path"]).parent.as_posix()
                                for o in ops_ if o["op"] == "create"],
                     "removed": [Path(o["path"]).name + " → " + Path(o["path"]).parent.as_posix()
                                 for o in ops_ if o["op"] == "remove"],
                     "files": written,
                     "skipped": len(r.get("skipped", [])), "error": r.get("error"),
                     "undo_next": r["id"] == nxt})
    return {"entries": rows}


def _when(stamp: str) -> str:
    from datetime import datetime, timezone
    try:
        t = datetime.strptime(stamp, "%Y%m%dT%H%M%S%fZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return stamp
    return t.astimezone().strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------- refresh

def fingerprint() -> str:
    """Changes whenever anything nak shows could have changed: the repo's targets, profiles
    and skills, nak's own config, the journal, and the agents' skills folders. Cheap (file
    times and names only), for the TUI to poll."""
    import hashlib
    repo = paths.repo_root().resolve()
    h = hashlib.sha256()

    def add(p: Path):
        try:
            s = os.lstat(p)
            h.update(f"{p}|{s.st_mtime_ns}|{s.st_size}\n".encode())
        except OSError:
            h.update(f"{p}|-\n".encode())

    def walk(d: Path, depth: int, skills: bool = False):
        """depth levels below d. skills: d holds skill folders, maybe in category folders
        at any depth; each skill folder gets 2 levels (SKILL.md, scripts/x)."""
        add(d)
        if depth and d.is_dir() and not d.is_symlink() and not os.path.isjunction(d):
            try:
                kids = sorted(d.iterdir())
            except OSError:
                return
            for c in kids:
                if not c.name.startswith(".") or c.name == ".nak-copy":
                    if skills and c.is_dir() and not (c / "SKILL.md").exists():
                        walk(c, 32, True)       # a category folder
                    else:
                        walk(c, 2 if skills else depth - 1)

    add(repo / "targets.toml")
    walk(repo / "profiles", 1)
    walk(repo / "vendor", 4)                # vendor/<o>/<skill>/scripts/x
    for base in (repo, repo / "deprecated"):
        walk(base / "core", 32, True)
        add(base / "agents")
        if (base / "agents").is_dir():
            for a in sorted((base / "agents").iterdir()):
                walk(a, 32, True)
    walk(repo / "deprecated" / "vendor", 4)
    walk(statemod.config_dir(), 1)
    walk(planmod.journal_dir(), 1)
    try:
        for agent in statemod.load_agents(repo).values():
            walk(agent.skills, 1)
    except CoreError:
        pass                                # broken targets.toml: its own time is in the hash
    return h.hexdigest()


# ---------------------------------------------------------------- audit

def _audit_one(st: State, name: str, folder: Path, entries: dict) -> dict:
    from nak.core import audit as auditmod
    skill = st.skills.get(name) or st.deprecated.get(name)
    expected = None
    extra = []
    if skill is not None and skill.source == "vendor":
        e = entries.get(name)
        if e is None:
            extra.append(auditmod.Finding("block", "not_in_lock",
                                          "vendor skill with no skills.lock entry: it didn't come through nak add"))
        else:
            expected = e.hash
    findings = extra + auditmod.audit_folder(folder, expected)
    counts = auditmod.summary(findings)
    try:
        shown = folder.relative_to(st.repo).as_posix()
    except ValueError:
        shown = str(folder)
    return {"skill": name, "path": shown, "findings": [f.to_dict() for f in findings], "counts": counts,
            "blocked": counts["block"] > 0}


def audit(target: str | None = None, vendor_all: bool = False) -> dict:
    """Security checks (nak/core/audit.py) on one skill (by name, live or deprecated), a
    folder (a path), or every vendor skill. Vendor skills are also checked against their
    skills.lock hash. Reads only."""
    from nak.core import lock as lockmod
    st = load()
    entries = lockmod.read(st.repo)
    reports = []
    if vendor_all:
        for s in sorted([*st.skills.values(), *st.deprecated.values()], key=lambda s: s.name):
            if s.source == "vendor":
                reports.append(_audit_one(st, s.name, s.path, entries))
        for name, e in sorted(entries.items()):
            if name not in st.skills and name not in st.deprecated:
                reports.append({"skill": name, "path": f"vendor/{e.owner}/{name}", "counts": {"block": 1, "confirm": 0, "info": 0},
                                "blocked": True, "findings": [{"level": "block", "code": "missing", "file": "", "line": None, "text": "",
                                                               "message": "in skills.lock but its folder is gone"}]})
    elif target is None:
        raise CoreError("no_target", "name a skill or a folder, or pass --vendor")
    else:
        skill = find_skill(st, target)
        if skill is not None:
            reports.append(_audit_one(st, skill.name, skill.path, entries))
        elif Path(target).is_dir():
            reports.append(_audit_one(st, Path(target).name, Path(target).resolve(), {}))
        else:
            raise CoreError("unknown_skill", f"no skill or folder named '{target}' (see nak list)")
    return {"reports": reports, "blocked": any(r["blocked"] for r in reports)}


# ---------------------------------------------------------------- test

def test_skill(name: str, agent: str | None = None, folder: Path | None = None) -> dict:
    """Run a skill's tests.yaml in the real agents (nak/core/skilltest.py). folder: test
    this copy instead of the repo's (nak update tests the new version before taking it)."""
    from nak.core import skilltest
    st = load()
    skill = find_skill(st, name)
    if folder is None:
        if skill is None:
            raise CoreError("unknown_skill", f"no skill named '{name}' (see nak list)")
        folder = skill.path
    agents = {a: ag for a, ag in st.agents.items() if skill is None or skill.deprecated or skill.available_to(a)}
    if agent is not None and agent in st.agents and agent not in agents:
        raise CoreError("wrong_agent", f"'{name}' is only for {skill.scope}")
    return skilltest.run_tests(name, folder, agents, repo=st.repo, only=agent)


# ---------------------------------------------------------------- vendor (downloaded skills)

def add_check(source: str, skill_path: str, ref: str | None = None, agents: list[str] | None = None,
              owner: str | None = None):
    """Fetch and audit a downloaded skill; writes nothing in the repo. Returns a Candidate
    for add_take (call .discard() to drop it)."""
    from nak.core import vendor
    return vendor.prepare_add(load(), source, skill_path, ref, agents, owner)


def update_check(name: str, ref: str | None = None, run_tests: bool = True):
    """Fetch a vendor skill's new version, reapply its patch, diff and audit it, and run its
    tests.yaml against the new version in the real agents. Writes nothing in the repo."""
    from nak.core import vendor
    c = vendor.prepare_update(load(), name, ref)
    if run_tests and c.note != "up to date" and not c.blocked:
        if (c.folder / "tests.yaml").is_file():
            c.tests = test_skill(name, folder=c.folder)
        else:
            c.tests = {"passed": None, "ran": 0, "failed": 0, "cases": [], "agents": {},
                       "note": "the new version has no tests.yaml"}
    return c


def vendor_take(c, force: bool = False) -> dict:
    """Write a checked add / update into vendor/ and skills.lock and commit them (no push).
    Refuses a blocked audit always, and failing tests unless force."""
    from nak.core import vendor
    if c.tests and c.tests.get("passed") is False and not force:
        raise CoreError("tests_failed", f"the new version of {c.name} failed nak test; nothing changed "
                                        "(--force takes it anyway)")
    r = vendor.take(load(), c)
    if c.kind == "patch":
        vendor.patch_finish(c.name, c.entry.hash)
    return r


def patch_start(name: str) -> dict:
    """Copy a vendor skill to ~/.local/state/nak/patch/<skill>/ for editing."""
    from nak.core import vendor
    return vendor.patch_start(load(), name)


def patch_discard(name: str) -> dict:
    from nak.core import vendor
    return vendor.patch_discard(name)


def patch_check(name: str, remove: bool = False):
    """The edited copy (or, with remove, upstream unchanged) as a patch: diff and audit of the
    result. Writes nothing in the repo; vendor_take saves it."""
    from nak.core import vendor
    return vendor.prepare_patch(load(), name, remove)


def fork_check(name: str, group: str | None = None) -> dict:
    from nak.core import vendor
    return vendor.fork_check(load(), name, group)


def fork(check: dict) -> dict:
    """Move a checked vendor skill into core/ (or agents/<agent>/) and commit (no push)."""
    from nak.core import vendor
    return vendor.fork(load(), check)


# ---------------------------------------------------------------- nak new (scaffolds)

def new_skill(name: str, agent: str | None = None, description: str | None = None,
              group: str | None = None) -> dict:
    """core/[<group>/]<name>/ (or agents/<agent>/[<group>/]<name>/) with SKILL.md + tests.yaml;
    commits nothing."""
    from nak.core import author
    return author.new_skill(load(), name, agent, description, group)


def new_hook(name: str, event: str, lang: str = "py", match: dict | None = None, agents: list[str] | None = None,
             timeout: int | None = None, about: str | None = None) -> dict:
    """hooks/<name>.py|.sh from a template + a hooks.yaml entry, off; commits nothing."""
    from nak.core import author
    return author.new_hook(load(), name, event, lang, match, agents, timeout, about)


def new_mcp(name: str, **kw) -> dict:
    """A new mcp.yaml entry (url, command + args, or script in mcp/); commits nothing."""
    from nak.core import author
    return author.new_mcp(load(), name, **kw)


def set_entry_enabled(kind: str, name: str, on: bool) -> dict:
    """Turn a hooks.yaml ("hook") or mcp.yaml ("mcp") entry on or off; then plan / apply."""
    from nak.core import author
    return author.set_entry_enabled(load(), kind, name, on)


def hook_rows() -> dict:
    """hooks.yaml entries for the TUI: per agent "on", "off" (listed, enabled: false) or
    "-" (the agent doesn't get it: not in agents, or it has no such event)."""
    from nak.core import hooks as hooksmod
    st = load()
    problems: list = []
    rows = []
    for h in hooksmod.load_hooks(st.repo, problems):
        per = {}
        for a, ag in st.agents.items():
            gets = (h.agents is None or a in h.agents) and h.event in (ag.config.get("hook_events") or {})
            per[a] = ("on" if h.enabled else "off") if gets else "-"
        rows.append({"name": h.name, "event": h.event, "script": _rel(st, h.script), "enabled": h.enabled,
                     "agents": per, "match": h.match, "timeout": h.timeout})
    return {"hooks": rows, "problems": [p.message for p in problems]}


def mcp_rows() -> dict:
    """mcp.yaml servers for the TUI: per agent "on", "off" or "-" (not for that agent, or
    an mcp_config.json agent (Antigravity), which can't take a token or env var names)."""
    from nak.core import mcp as mcpmod
    st = load()
    problems: list = []
    rows = []
    for s in mcpmod.load_servers(st.repo, problems):
        per = {}
        for a, ag in st.agents.items():
            how = ag.config.get("mcp") or ""
            gets = (s.agents is None or a in s.agents) and bool(how)
            if how.endswith(".json") and mcpmod.antigravity_json(s) is None:
                gets = False                                # can't take a token or env var names
            per[a] = ("on" if s.enabled else "off") if gets else "-"
        how = s.url or " ".join([s.command or "", *s.args]).strip()
        rows.append({"name": s.name, "how": how, "enabled": s.enabled, "agents": per,
                     "token_env": s.token_env, "env_vars": s.env_vars, "tools": s.tools, "approve": s.approve})
    return {"servers": rows, "problems": [p.message for p in problems]}


def sample_hook_input(agent: str, event: str) -> str:
    """A made-up payload in the agent's own shape, for trying a hook by hand
    (nak hook <name> --agent X --event Y --sample)."""
    import json
    cwd = os.getcwd()
    if agent == "antigravity":
        calls = {"before-shell": {"name": "run_command", "args": {"CommandLine": "echo nak-sample"}},
                 "after-edit": {"name": "write_to_file", "args": {"TargetFile": os.path.join(cwd, "sample.txt")}}}
        raw = {"toolCall": calls[event]} if event in calls else {}
    else:
        tool = {"before-shell": ("Bash", {"command": "echo nak-sample"}),
                "after-edit": ("Edit", {"file_path": os.path.join(cwd, "sample.txt")}),
                "skill-loaded": ("Skill", {"skill": "kit-canary"})}.get(event)
        raw = {"tool_name": tool[0], "tool_input": tool[1]} if tool else {}
    raw["cwd"] = cwd
    raw["hook_event_name"] = event
    return json.dumps(raw)


def outdated() -> dict:
    from nak.core import vendor
    return {"skills": vendor.outdated(load())}


# ---------------------------------------------------------------- doctor / context / project scope

def doctor(mode: str = "full") -> dict:
    """Health checks (nak/core/doctor.py). mode: full | quick | ci."""
    from nak.core import doctor as doctormod
    from nak.core import state as statemod
    try:
        st = load()
    except CoreError as e:
        return {"mode": mode, "ok": False, "errors": 1, "warnings": 0, "snapshot": False,
                "checks": [{"name": "repo", "level": "error", "message": e.message}]}
    return doctormod.run(st, mode)


def project_items(cwd: Path | None = None) -> dict:
    from nak.core import project
    return project.items(cwd or Path.cwd())


def context(cwd: Path | None = None) -> dict:
    """What each agent gets: the kit's skills, roles, hooks, instructions and built-in
    settings, plus the current project's own items (read-only)."""
    from nak.core import hooks as hooksmod
    from nak.core import roles as rolesmod
    from nak.core import wants
    st = load()
    rows = []
    for a in st.agents:
        rows += [{"agent": a, "kind": "skill", "name": s.name, "source": "kit"} for s in st.active[a]]
    for r in rolesmod.load_roles(st, []):
        for a in st.agents:
            if r.agents is None or a in r.agents:
                rows.append({"agent": a, "kind": "role", "name": r.name, "source": "kit"})
    for h in hooksmod.load_hooks(st.repo, []):
        if not h.enabled:
            continue
        for a, agent in st.agents.items():
            if (h.agents is None or a in h.agents) and h.event in (agent.config.get("hook_events") or {}):
                rows.append({"agent": a, "kind": "hook", "name": f"{h.name} ({h.event})", "source": "kit"})
    g = st.repo / "instructions" / "global.md"
    if g.is_file() and g.read_text(encoding="utf-8").strip():
        for a, agent in st.agents.items():
            if agent.config.get("import"):
                rows.append({"agent": a, "kind": "instructions", "name": "instructions/global.md", "source": "kit"})
    from nak.core import mcp as mcpmod
    for s in mcpmod.load_servers(st.repo, []):
        if not s.enabled:
            continue
        for a, agent in st.agents.items():
            if (s.agents is None or a in s.agents) and agent.config.get("mcp"):
                rows.append({"agent": a, "kind": "mcp", "name": s.name, "source": "kit"})
    for a, pol in wants.builtins_policy(st, []).items():
        for n, v in sorted((pol.get("overrides") or {}).items()):
            rows.append({"agent": a, "kind": "built-in", "name": f"{n} = {v}", "source": "kit"})
        for n in pol.get("disable") or []:
            rows.append({"agent": a, "kind": "built-in", "name": f"{n} = off", "source": "kit"})
    proj = project_items(cwd)
    for i in proj["items"]:
        for a in i["agents"]:
            rows.append({"agent": a, "kind": i["kind"], "name": i["name"], "source": "project"})
    rows.sort(key=lambda r: (r["agent"], r["source"], r["kind"], r["name"]))
    return {"rows": rows, "project_root": proj["root"]}


# ---------------------------------------------------------------- deprecate / restore

def deprecate(name: str, reason: str, replaced_by: str | None = None) -> dict:
    from nak.core import retire
    return retire.deprecate(load(), name, reason, replaced_by)


def restore(name: str) -> dict:
    from nak.core import retire
    return retire.restore(load(), name)


def deprecate_agent(agent: str, reason: str | None = None) -> dict:
    from nak.core import retire
    return retire.deprecate_agent(load(), agent, reason)


def restore_agent(agent: str) -> dict:
    from nak.core import retire
    return retire.restore_agent(load(), agent)


# ---------------------------------------------------------------- built-in skills

def builtins() -> dict:
    """builtins.toml per agent, each setting marked applied or pending (from the agent's
    settings file as it is now)."""
    import json as _json
    import tomllib as _tomllib
    from nak.core import wants
    st = load()
    problems = []
    pol = wants.builtins_policy(st, problems)
    rows = []
    for agent, p in pol.items():
        f = st.agents[agent].paths["settings"]
        if p["how"] == "skill-overrides":
            try:
                cur = _json.loads(f.read_text(encoding="utf-8-sig")) if f.is_file() else {}
            except ValueError:
                cur = {}
            ov = cur.get("skillOverrides") or {}
            for n, v in sorted((p.get("overrides") or {}).items()):
                rows.append({"agent": agent, "skill": n, "setting": v, "status": "applied" if ov.get(n) == v else "pending"})
            if p.get("disable_bundled"):
                rows.append({"agent": agent, "skill": "(all bundled)", "setting": "off",
                             "status": "applied" if cur.get("disableBundledSkills") is True else "pending"})
        else:
            try:
                cur = _tomllib.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}
            except _tomllib.TOMLDecodeError:
                cur = {}
            sk = cur.get("skills") or {}
            off = {c.get("name") for c in (sk.get("config") or []) if c.get("enabled") is False}
            for n in p.get("disable") or []:
                rows.append({"agent": agent, "skill": n, "setting": "off", "status": "applied" if n in off else "pending"})
            if p.get("bundled") is False:
                rows.append({"agent": agent, "skill": "(all bundled)", "setting": "off",
                             "status": "applied" if (sk.get("bundled") or {}).get("enabled") is False else "pending"})
    unsupported = sorted(a for a, ag in st.agents.items() if not ag.config.get("builtins"))
    return {"builtins": rows, "unsupported": unsupported,
            "problems": [{"level": p.level, "code": p.code, "message": p.message} for p in problems]}


# ---------------------------------------------------------------- roles / plugins (read-only views)

def roles() -> dict:
    """Each role in roles/ and, per agent it goes to, the file nak writes, the tools that
    file gets, whether the agent enforces them, and whether that file is applied yet."""
    from nak.core import roles as rolesmod
    st = load()
    problems = []
    out = []
    for r in rolesmod.load_roles(st, problems):
        per = []
        for a, agent in st.agents.items():
            if r.agents is not None and a not in r.agents:
                continue
            folder, fmt = agent.paths.get("agents"), agent.config.get("agent_format")
            if folder is None or fmt not in ("md", "toml"):
                per.append({"agent": a, "file": None, "tools": [], "enforced": False, "notes": ["no roles for this agent"],
                            "status": "unsupported", "text": ""})
                continue
            fname, text, notes = rolesmod.render(r, a, agent.config)
            f = folder / fname
            try:
                now = f.read_text(encoding="utf-8") if f.is_file() else None
            except OSError:
                now = None
            status = "applied" if now == text else "pending" if now is None else "changed"
            enforced = r.tools is not None and agent.config.get("tool_limits") != "none"
            per.append({"agent": a, "file": str(f), "tools": rolesmod._mapped_tools(agent.config, r.tools),
                        "enforced": enforced, "notes": notes, "status": status, "text": text})
        out.append({"name": r.name, "description": r.description, "tools": r.tools, "model": r.model,
                    "skills": r.skills, "agents": r.agents, "path": _rel(st, r.path),
                    "source": r.path.read_text(encoding="utf-8"), "per_agent": per})
    return {"roles": out, "problems": [{"level": p.level, "code": p.code, "message": p.message} for p in problems]}


def plugins() -> dict:
    """plugins.toml per agent: each marketplace and plugin, installed / pending / unknown
    (can't read what's installed) / blocked (its CLI can't be kept out of the real home),
    plus plugins installed but not declared (extra; nak never removes those)."""
    from nak.core import commands, plugins as pluginsmod
    st = load()
    problems: list = []
    out = {"cmd_wants": []}
    pluginsmod.plugin_wants(st, problems, out)
    rows, seen, cache = [], {}, {}
    for w in out["cmd_wants"]:
        key = (w.agent, w.kind)
        if key not in cache:
            cache[key] = pluginsmod.present(w.agent, w.kind)
        now = cache[key]
        if not commands.redirected(w.env):
            status = "blocked"
        elif now is None:
            status = "unknown"
        else:
            status = "installed" if w.name in now else "pending"
        seen.setdefault(key, set()).add(w.name)
        rows.append({"agent": w.agent, "kind": w.kind, "name": w.name, "status": status,
                     "add": [" ".join(c) for c in w.add], "remove": [" ".join(c) for c in w.remove]})
    for a, agent in st.agents.items():
        if agent.config.get("plugins") not in pluginsmod.KINDS:
            continue
        key = (a, "plugin")
        if key not in cache:
            cache[key] = pluginsmod.present(a, "plugin")
        for n in sorted((cache[key] or set()) - seen.get(key, set())):
            rows.append({"agent": a, "kind": "plugin", "name": n, "status": "extra", "add": [], "remove": []})
    rows.sort(key=lambda r: (r["agent"], r["kind"] != "marketplace", r["name"]))
    return {"plugins": rows, "problems": [{"level": p.level, "code": p.code, "message": p.message} for p in problems]}


# ---------------------------------------------------------------- run

CUSTOM = "custom"


def _one_off(target: State, agent: str, with_: list[str], without: list[str]) -> State:
    """target with skills added (with_) and removed (without) for one session."""
    import dataclasses
    for n in [*with_, *without]:
        if n in target.deprecated:
            raise CoreError("deprecated_skill", f"'{n}' is deprecated; nak restore {n} first")
        if n not in target.skills:
            raise CoreError("unknown_skill", f"no skill named '{n}' (see nak list)")
    both = sorted(set(with_) & set(without))
    if both:
        raise CoreError("with_and_without", f"both --with and --without name {', '.join(both)}")
    for n in with_:
        if agent in target.agents and not target.skills[n].available_to(agent):
            raise CoreError("wrong_agent", f"'{n}' is only for {target.skills[n].scope}")
    if agent not in target.active:
        return target                                   # session.build says unknown_agent
    names = {s.name for s in target.active[agent]} | set(with_)
    active = {**target.active,
              agent: sorted((target.skills[n] for n in names - set(without)), key=lambda s: s.name)}
    return dataclasses.replace(target, profile=CUSTOM, active=active)


def author(topic: str, name: str | None = None, agent: str = "claude", brief: str | None = None,
           dry_run: bool = False) -> dict:
    """Start an agent in the kit repo to write something with the user (nak author): the
    machine's skill set plus the skill nak ships for that topic (nak-author or
    skill-scout), and an opening prompt. Where the agent can't add a skill for one session
    (session_add in targets.toml), the prompt tells it to run `nak guide ...` instead.
    The agent's skills folder is never touched."""
    import dataclasses
    from nak.core import author as authormod
    from nak.core import bundled
    from nak.core import session as sessmod
    now = load()
    if agent not in now.agents:
        raise CoreError("unknown_agent", f"no agent '{agent}' in targets.toml ({', '.join(now.agents)})")
    skill_name = authormod.TOPICS.get(topic, (None,))[0]
    a = now.agents[agent]
    loaded = a.config.get("session_add") in sessmod.ADD_KINDS
    prompt = authormod.author_prompt(topic, name, brief, loaded)
    # The session keeps exactly what's linked now (not a pending profile) and adds only the
    # shipped skill. An agent that can't add one gets a plain session and the prompt.
    owned, _ = sessmod._present(a, now.repo)
    linked = [now.skills[n] for n in sorted(owned) if n in now.skills]
    if loaded:
        skill = bundled.bundled_skills()[skill_name]
        target = dataclasses.replace(now, profile=CUSTOM, active={**now.active, agent: [*linked, skill]})
        s = sessmod.build(now, target, agent)          # links left for deleted skills get hidden; harmless
    else:
        s = sessmod.Session(agent, now.profile, add=[], remove=[], keep=sorted(owned), flags=[])
    flag = a.config.get("prompt_flag")
    extra = [flag, prompt] if flag else [prompt]
    out = {**s.to_dict(), "topic": topic, "name": name, "skill": skill_name, "skill_loaded": loaded,
           "prompt": prompt, "cwd": str(now.repo), "command": sessmod.display(a, s, extra),
           "dry_run": dry_run, "exit_code": None}
    if dry_run:
        return out
    cmd = sessmod.command(a, s, extra)
    sessmod.prepare(s, a, now.repo)
    with planmod.lock():
        out["pruned"] = [str(p) for p in sessmod.prune(agent, now.repo, keep=s.session_dir)]
    out["exit_code"] = subprocess.run(cmd, cwd=now.repo).returncode     # the agent gets this terminal, in the kit
    return out


def session_contents(agent: str, profile: str | None = None) -> dict:
    """Everything a session with this profile would have, as the agent itself lists it
    (nak/core/contents.py). Takes a few seconds; no model call. Like nak run, it writes only
    nak's own session folder."""
    from nak.core import contents
    from nak.core import session as sessmod
    now = load()
    if profile is not None:
        _check_profile(now, profile)
    s = sessmod.build(now, load(profile=profile or now.profile), agent)
    sessmod.prepare(s, now.agents[agent], now.repo)
    return contents.read(now, s, Path.cwd())


def run(agent: str, profile: str | None = None, extra: list[str] | None = None,
        dry_run: bool = False, with_: list[str] | None = None, without: list[str] | None = None) -> dict:
    """Start an agent with a profile's skill set for that session only (nak/core/session.py).
    with_ / without: a one-off set, the profile's (or the machine's) set plus / minus these
    skills; the session is then shown as profile "custom". The agent's skills folder is
    never touched. dry_run: work out the command, write nothing."""
    from nak.core import session as sessmod
    extra = list(extra or [])
    with_, without = list(with_ or []), list(without or [])
    now = load()
    if profile is not None:
        _check_profile(now, profile)
    base = profile or now.profile
    target = load(profile=base)
    fix = None
    if with_ or without:                                # a broken profile is refused by session.build
        target = _one_off(target, agent, with_, without)
        fix = "Drop them from --with / --without"
    s = sessmod.build(now, target, agent, fix=fix)
    a = now.agents[agent]
    out = {**s.to_dict(), "base_profile": base, "with": with_, "without": without,
           "command": sessmod.display(a, s, extra), "dry_run": dry_run, "exit_code": None}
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

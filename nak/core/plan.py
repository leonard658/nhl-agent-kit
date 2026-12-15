"""Compare what should be linked with what is linked, then apply or undo the difference.

    st = state.load()
    p = plan.build(st)            # read-only: what would change
    record = plan.apply(p)        # writes, journaled; refuses if st has errors
    plan.undo()                   # reverts the last apply that hasn't been undone

What nak owns in an agent's skills folder, and so is the only thing it ever
changes or removes:
  - a symlink or Windows junction whose target is inside this repo
  - a copied folder holding a .nak-copy marker whose source is inside this repo
Anything else (the agent's own installs, ~/.claude/skills/synced, a folder of
the same name) is left alone; if it blocks a wanted skill the plan lists a conflict.

Link modes: "symlink" (needs Developer Mode on Windows), "junction" (Windows,
directories only, no special rights) and "copy" (a copy plus a marker, updated
when the source changes). "auto" picks the first that works on this machine.

Besides links, a plan holds file steps (nak/core/files.py): nak's own keys, blocks,
generated files and lines in the agents' settings and config files, worked out from the
repo by nak/core/wants.py. They are applied after the links, backed up first, and undone
the same way.

Every apply holds a lock, writes a journal step by step under
~/.local/state/nak/journal/, and moves anything it removes that can't be
recreated (copies) into ~/.local/state/nak/backups/<id>/, so `undo` can revert
even a half-finished apply. Journals and backups older than 30 days are pruned.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from nak.core import paths
from nak.core.errors import CoreError
from nak.core.state import State

MARKER = ".nak-copy"
MODES = ("auto", "symlink", "junction", "copy")
LINK_KINDS = ("symlink", "junction")
KEEP_DAYS = 30


class PlanError(CoreError):
    pass


# ---------------------------------------------------------------- where nak keeps its own records

def state_dir() -> Path:
    return paths.home() / ".local" / "state" / "nak"


def journal_dir() -> Path:
    return state_dir() / "journal"


def backup_dir() -> Path:
    return state_dir() / "backups"


def folders_file() -> Path:
    """Every skills folder nak has ever created an entry in, so --prune can find
    folders of agents that were later dropped from targets.toml."""
    return state_dir() / "folders.json"


def known_folders() -> set[Path]:
    try:
        return {Path(p) for p in json.loads(folders_file().read_text(encoding="utf-8"))}
    except (OSError, ValueError, TypeError):
        return set()


def _remember_folders(folders: set[Path]):
    allf = known_folders() | folders
    folders_file().parent.mkdir(parents=True, exist_ok=True)
    tmp = folders_file().with_suffix(".tmp")
    tmp.write_text(json.dumps(sorted(str(f) for f in allf), indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, folders_file())


# ---------------------------------------------------------------- reading what is on disk

@dataclass(frozen=True)
class Entry:
    """What is at one path in an agent's skills folder."""
    kind: str                       # "missing" | "symlink" | "junction" | "copy" | "other"
    target: Path | None = None      # link target, or a copy's source
    hash: str | None = None         # for copies: the source hash recorded at copy time
    owned: bool = False             # True only for nak's own links and copies

    def to_dict(self) -> dict:
        return {"kind": self.kind, "target": str(self.target) if self.target else None,
                "hash": self.hash, "owned": self.owned}


def _readlink(p: Path) -> Path:
    t = os.readlink(p)
    if t.startswith("\\\\?\\"):     # Windows junctions come back as \\?\C:\...
        t = t[4:]
    t = Path(t)
    return t if t.is_absolute() else (p.parent / t)


def _inside(p: Path, root: Path) -> bool:
    try:
        return Path(os.path.abspath(p)).resolve().is_relative_to(root.resolve())
    except OSError:
        return False


def read_entry(path: Path, repo: Path) -> Entry:
    if path.is_symlink():
        t = _readlink(path)
        return Entry("symlink", t, owned=_inside(t, repo))
    if os.path.isjunction(path):
        t = _readlink(path)
        return Entry("junction", t, owned=_inside(t, repo))
    if not os.path.lexists(path):
        return Entry("missing")
    marker = path / MARKER
    if path.is_dir() and marker.is_file():
        try:
            m = json.loads(marker.read_text(encoding="utf-8"))
            src = Path(m["source"])
            return Entry("copy", src, m["hash"], owned=_inside(src, repo))
        except (ValueError, KeyError, TypeError):
            pass
    return Entry("other")


def tree_hash(folder: Path) -> str:
    """Content hash of a skill folder (names + bytes), ignoring the copy marker."""
    h = hashlib.sha256()
    for root, dirs, files in os.walk(folder):
        dirs.sort()
        for name in sorted(files):
            p = Path(root, name)
            rel = p.relative_to(folder).as_posix()
            if rel == MARKER:
                continue
            h.update(rel.encode() + b"\0" + p.read_bytes() + b"\0")
    return h.hexdigest()


# ---------------------------------------------------------------- link mode

_mode_cache: dict[str, str] = {}


def _probe(kind: str) -> bool:
    d = Path(tempfile.mkdtemp(prefix="nak-probe-"))
    try:
        (d / "t").mkdir()
        _make_link(kind, d / "t", d / "l")
        return (d / "l").is_dir()
    except (OSError, NotImplementedError):
        return False
    finally:
        with contextlib.suppress(OSError):
            if os.path.lexists(d / "l"):
                _remove_link(d / "l")
        shutil.rmtree(d, ignore_errors=True)


def resolve_mode(requested: str = "auto") -> str:
    if requested not in MODES:
        raise PlanError("bad_mode", f"link mode must be one of {', '.join(MODES)}")
    if requested == "copy":
        return "copy"
    if requested != "auto":
        if requested not in _mode_cache:
            _mode_cache[requested] = requested if _probe(requested) else ""
        if not _mode_cache[requested]:
            raise PlanError("mode_unavailable", f"{requested} links can't be made on this machine")
        return requested
    if "auto" not in _mode_cache:
        _mode_cache["auto"] = next((k for k in LINK_KINDS if _probe(k)), "copy")
    return _mode_cache["auto"]


# ---------------------------------------------------------------- the plan

@dataclass(frozen=True)
class Step:
    action: str                     # "create" | "update" | "remove" | "conflict"
    folder: Path                    # the agent skills folder
    agents: tuple[str, ...]         # agents that read this folder
    name: str
    current: Entry
    source: Path | None = None      # the repo skill folder (create / update / conflict)
    reason: str = ""
    kind: str = ""                  # what create / update makes: "symlink" | "junction" | "copy"

    @property
    def path(self) -> Path:
        return self.folder / self.name

    def to_dict(self) -> dict:
        return {"action": self.action, "agents": list(self.agents), "skill": self.name,
                "path": str(self.path), "source": str(self.source) if self.source else None,
                "current": self.current.to_dict(), "reason": self.reason, "kind": self.kind}


@dataclass
class Plan:
    repo: Path
    mode: str
    steps: list[Step]               # every change, plus conflicts (which apply skips)
    unchanged: list[Step]           # wanted and already correct
    errors: list = field(default_factory=list)      # state errors: apply refuses
    hashes: dict = field(default_factory=dict)      # source folder -> tree_hash, copy mode only
    orphans: list = field(default_factory=list)     # (folder, [names]) left by dropped agents; --prune removes
    files: list = field(default_factory=list)       # files.FileStep: changes to agents' own files
    file_conflicts: list = field(default_factory=list)
    warnings: list = field(default_factory=list)    # state.Problem from wants (shown, not blocking)
    commands: list = field(default_factory=list)    # commands.CmdStep: changes through agents' own CLIs
    cmd_conflicts: list = field(default_factory=list)
    cmd_record: object = None                       # files.FileStep for owned-commands.json (written last)

    @property
    def changes(self) -> list[Step]:
        """Link changes (file changes are in .files)."""
        return [s for s in self.steps if s.action != "conflict"]

    @property
    def empty(self) -> bool:
        return not self.changes and not self.files and not self.commands and self.cmd_record is None

    @property
    def count(self) -> int:
        """Changes a person sees: links, agents' files and commands (not nak's own records)."""
        return len(self.changes) + sum(1 for f in self.files if f.kind != "nak") + len(self.commands)

    @property
    def conflicts(self) -> list[Step]:
        return [s for s in self.steps if s.action == "conflict"]

    def to_dict(self) -> dict:
        return {"repo": str(self.repo), "mode": self.mode,
                "changes": [s.to_dict() for s in self.changes],
                "conflicts": [s.to_dict() for s in self.conflicts],
                "unchanged": [s.to_dict() for s in self.unchanged],
                "orphans": [{"folder": str(f), "skills": n} for f, n in self.orphans],
                "files": [f.to_dict() for f in self.files],
                "file_conflicts": [c.to_dict() for c in self.file_conflicts],
                "warnings": [{"code": w.code, "message": w.message} for w in self.warnings],
                "commands": [c.to_dict() for c in self.commands],
                "cmd_conflicts": [c.to_dict() for c in self.cmd_conflicts],
                "errors": [{"code": e.code, "message": e.message} for e in self.errors]}


def _folders(st: State) -> dict[Path, tuple[tuple[str, ...], set[str]]]:
    """skills folder -> (agents reading it, wanted skill names). Agents can share a folder."""
    out: dict[Path, tuple[list[str], set[str]]] = {}
    for agent_id, agent in st.agents.items():
        agents, wanted = out.setdefault(agent.skills, ([], set()))
        agents.append(agent_id)
        wanted.update(s.name for s in st.active[agent_id])
    return {f: (tuple(a), w) for f, (a, w) in out.items()}


def folder_mode(st: State, agents: tuple[str, ...], mode: str) -> str:
    """Junctions only where every agent reading the folder discovers skills through them.
    targets.toml `junctions = false` marks an agent whose skill discovery skips junctions."""
    if mode == "junction" and any(st.agents[a].config.get("junctions", True) is False for a in agents):
        return "copy"
    return mode


def build(st: State, mode: str = "auto", prune: bool = False) -> Plan:
    """Read-only. Never writes to the agent folders, the repo or the state dir.

    prune: also remove nak's own entries from skills folders that no agent in
    targets.toml reads any more. Without it they are only reported as orphans.
    """
    mode = resolve_mode(mode)
    repo = st.repo
    steps, unchanged, hashes = [], [], {}

    def source_hash(src: Path) -> str:
        if src not in hashes:
            hashes[src] = tree_hash(src)
        return hashes[src]

    for folder, (agents, wanted) in sorted(_folders(st).items()):
        fmode = folder_mode(st, agents, mode)
        for name in sorted(wanted):
            src = st.skills[name].path
            cur = read_entry(folder / name, repo)
            if cur.kind == "missing":
                steps.append(Step("create", folder, agents, name, cur, src, kind=fmode))
            elif not cur.owned:
                why = "something not made by nak is already there" if cur.kind == "other" \
                    else f"a {cur.kind} to {cur.target}, outside this repo, is already there"
                steps.append(Step("conflict", folder, agents, name, cur, src, why))
            elif fmode == "copy":
                if cur.kind != "copy":
                    steps.append(Step("update", folder, agents, name, cur, src, f"{cur.kind} -> copy", fmode))
                elif not _same(cur.target, src):
                    steps.append(Step("update", folder, agents, name, cur, src, "copied from another folder", fmode))
                elif cur.hash != source_hash(src):
                    steps.append(Step("update", folder, agents, name, cur, src, "the skill changed since it was copied", fmode))
                else:
                    unchanged.append(Step("ok", folder, agents, name, cur, src))
            else:
                if cur.kind == "copy":
                    steps.append(Step("update", folder, agents, name, cur, src, f"copy -> {fmode}", fmode))
                elif not _same(cur.target, src):
                    steps.append(Step("update", folder, agents, name, cur, src, f"points at {cur.target}", fmode))
                else:
                    unchanged.append(Step("ok", folder, agents, name, cur, src))

        if folder.is_dir():
            for child in sorted(folder.iterdir(), key=lambda c: c.name):
                if child.name in wanted:
                    continue
                cur = read_entry(child, repo)
                if cur.owned:
                    steps.append(Step("remove", folder, agents, child.name, cur, reason="no longer active"))

    orphans = []
    current = set(_folders(st))
    for folder in sorted(known_folders() - current):
        if not folder.is_dir():
            continue
        owned = [c.name for c in sorted(folder.iterdir(), key=lambda c: c.name) if read_entry(c, repo).owned]
        if not owned:
            continue
        if prune:
            for name in owned:
                steps.append(Step("remove", folder, (), name, read_entry(folder / name, repo),
                                  reason="no agent in targets.toml reads this folder any more"))
        else:
            orphans.append((folder, owned))

    order = {"remove": 0, "update": 1, "create": 2, "conflict": 3}
    steps.sort(key=lambda s: (order[s.action], str(s.folder), s.name))
    for s in steps:
        if s.action in ("create", "update") and s.kind == "copy":
            source_hash(s.source)
    from nak.core import commands as cmdmod, files as filesmod, wants as wantsmod
    w, problems = wantsmod.collect(st)
    cmd_wants = w.pop("cmd_wants")
    errors = list(st.errors) + [p for p in problems if p.level == "error"]
    fsteps, fconflicts = filesmod.build(**w) if not errors else ([], [])
    csteps, cconflicts, record = cmdmod.build(cmd_wants, wantsmod.present) if not errors else ([], [], None)
    return Plan(repo, mode, steps, unchanged, errors, hashes, orphans, fsteps, fconflicts,
                [p for p in problems if p.level == "warning"], csteps, cconflicts,
                cmdmod.record_step(record) if record is not None else None)


def _same(a: Path | None, b: Path) -> bool:
    if a is None:
        return False
    try:
        return Path(os.path.abspath(a)).resolve() == b.resolve()
    except OSError:
        return False


# ---------------------------------------------------------------- low-level writes

def _make_link(kind: str, target: Path, link: Path):
    if kind == "symlink":
        os.symlink(target, link, target_is_directory=True)
    elif kind == "junction":
        if sys.platform != "win32":
            raise NotImplementedError("junctions exist only on Windows")
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        raise ValueError(kind)


def _remove_link(link: Path):
    """Remove a symlink or junction itself. Never follows it, never touches the target."""
    if not (link.is_symlink() or os.path.isjunction(link)):
        raise PlanError("not_a_link", f"refusing to remove {link}: it is not a link")
    try:
        os.unlink(link)
    except (IsADirectoryError, PermissionError):
        os.rmdir(link)              # directory symlinks on some Windows setups


def _make_copy(src: Path, dest: Path, source_hash: str):
    tmp = dest.with_name(f".{dest.name}.nak-tmp")
    if os.path.lexists(tmp):
        shutil.rmtree(tmp)
    shutil.copytree(src, tmp)
    (tmp / MARKER).write_text(json.dumps({"source": str(src), "hash": source_hash}) + "\n", encoding="utf-8")
    os.replace(tmp, dest)


def _create(kind: str, src: Path, dest: Path, source_hash: str | None):
    if kind == "copy":
        _make_copy(src, dest, source_hash or tree_hash(src))
    else:
        _make_link(kind, src, dest)


def _matches(path: Path, repo: Path, expected: Entry) -> bool:
    now = read_entry(path, repo)
    if now.kind != expected.kind:
        return False
    if now.kind in ("missing", "other"):
        return now.kind == expected.kind and expected.kind == "missing"
    return _same(now.target, expected.target) and now.hash == expected.hash


# ---------------------------------------------------------------- lock

@contextlib.contextmanager
def lock():
    """One writer at a time (CLI and TUI). The OS releases it if the process dies."""
    state_dir().mkdir(parents=True, exist_ok=True)
    f = open(state_dir() / "lock", "a+")
    try:
        try:
            if sys.platform == "win32":
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise PlanError("locked", "another nak command is changing things right now; try again") from None
        try:
            yield
        finally:
            if sys.platform == "win32":
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)
    finally:
        f.close()


# ---------------------------------------------------------------- journal

def _new_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


def _write_journal(rec: dict):
    journal_dir().mkdir(parents=True, exist_ok=True)
    f = journal_dir() / f"{rec['id']}.json"
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(rec, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, f)


def history() -> list[dict]:
    """Every journal, newest first."""
    d = journal_dir()
    if not d.is_dir():
        return []
    recs = []
    for f in d.glob("*.json"):
        try:
            r = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(r, dict) and isinstance(r.get("id"), str) and f.stem == r["id"]:
            recs.append(r)
    return sorted(recs, key=lambda r: r["id"], reverse=True)


def _prune(now: float | None = None):
    cutoff = (now or time.time()) - KEEP_DAYS * 86400
    for d in (journal_dir(), backup_dir()):
        if not d.is_dir():
            continue
        for p in d.iterdir():
            try:
                stamp = datetime.strptime(p.name.split(".")[0], "%Y%m%dT%H%M%S%fZ").replace(tzinfo=timezone.utc)
            except ValueError:
                continue
            if stamp.timestamp() < cutoff:
                shutil.rmtree(p) if p.is_dir() and not p.is_symlink() else p.unlink()


# ---------------------------------------------------------------- apply

def apply(p: Plan) -> dict:
    with lock():
        return apply_locked(p)


def apply_locked(p: Plan) -> dict:
    """apply() for a caller that already holds lock()."""
    if p.errors:
        raise PlanError("state_errors", "fix these first: " + "; ".join(e.message for e in p.errors))
    from nak.core import files as filesmod
    # Nothing may have changed since the plan was built.
    for s in p.changes:
        if not _matches(s.path, p.repo, s.current):
            raise PlanError("stale_plan", f"{s.path} changed since the plan was made; run nak plan again")
    for f in p.files + ([p.cmd_record] if p.cmd_record else []):
        if not filesmod.matches(f):
            raise PlanError("stale_plan", f"{f.path} changed since the plan was made; run nak plan again")
    rec = {"id": _new_id(), "repo": str(p.repo), "mode": p.mode,
           "status": "running", "steps": [], "skipped": [s.to_dict() for s in p.conflicts]
           + [c.to_dict() for c in p.file_conflicts] + [c.to_dict() for c in p.cmd_conflicts]}
    if p.empty:
        rec["status"] = "nothing"
        return rec
    _write_journal(rec)
    created = {s.folder for s in p.changes if s.action in ("create", "update")}
    if created:
        _remember_folders(created)
    where = None
    try:
        for s in p.changes:
            where = s.path
            _apply_step(s, p, rec)
        for f in p.files:
            where = f.path
            filesmod.apply_step(f, rec, backup_dir(), _log)
        from nak.core import commands as cmdmod
        for c in p.commands:
            where = f"{c.kind} {c.name} ({c.agent})"
            cmdmod.apply_step(c, rec, _log)
        if p.cmd_record is not None:
            where = p.cmd_record.path
            filesmod.apply_step(p.cmd_record, rec, backup_dir(), _log)
    except BaseException as e:
        rec["status"] = "partial"
        rec["error"] = f"{type(e).__name__}: {e}"
        _write_journal(rec)
        raise PlanError("apply_failed",
                        f"stopped at {where}: {e}. The steps before it were applied; "
                        "nak undo reverts them") from e
    rec["status"] = "applied"
    _write_journal(rec)
    _prune()
    _snapshot(p.repo)
    return rec


def _snapshot(repo: Path):
    """The local snapshot nak doctor compares with. Never fails an apply or undo."""
    try:
        from nak.core import doctor, state
        doctor.take_snapshot(state.load(repo), with_versions=False)
    except Exception:
        pass


def _log(rec: dict, op: dict):
    rec["steps"].append(op)
    _write_journal(rec)


def _apply_step(s: Step, p: Plan, rec: dict):
    if s.action in ("remove", "update"):
        _remove_owned(s.path, s.current, rec)
    if s.action in ("create", "update"):
        missing = []
        d = s.folder
        while not d.exists():
            missing.append(d)
            d = d.parent
        for d in reversed(missing):
            d.mkdir()
            _log(rec, {"op": "mkdir", "path": str(d)})
        h = p.hashes.get(s.source) if s.kind == "copy" else None
        _create(s.kind, s.source, s.path, h)
        after = read_entry(s.path, p.repo)
        _log(rec, {"op": "create", "path": str(s.path), "entry": after.to_dict()})


def _remove_owned(path: Path, expected: Entry, rec: dict):
    if not expected.owned:
        raise PlanError("not_owned", f"refusing to remove {path}: nak didn't make it")
    op = {"op": "remove", "path": str(path), "entry": expected.to_dict()}
    if expected.kind in LINK_KINDS:
        _remove_link(path)
    elif expected.kind == "copy":
        if not (path / MARKER).is_file() or path.is_symlink() or os.path.isjunction(path):
            raise PlanError("not_owned", f"refusing to remove {path}: its .nak-copy marker is gone")
        dest = backup_dir() / rec["id"] / f"{len(rec['steps']):03d}-{path.name}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(path), str(dest))
        op["backup"] = str(dest)
    else:
        raise PlanError("not_owned", f"refusing to remove {path}: unexpected {expected.kind}")
    _log(rec, op)


# ---------------------------------------------------------------- undo

def _entry_from(d: dict) -> Entry:
    return Entry(d["kind"], Path(d["target"]) if d["target"] else None, d["hash"], d["owned"])


def undo() -> dict:
    """Revert the newest apply that changed something and hasn't been undone."""
    with lock():
        todo = next((r for r in history() if r["status"] in ("applied", "partial") and r["steps"]), None)
        if todo is None:
            raise PlanError("nothing_to_undo", "there is no apply to undo")
        repo = Path(todo["repo"])

        from nak.core import files as filesmod
        # What each path should look like now, from the last thing the apply did to it.
        final: dict[str, dict] = {}
        for op in todo["steps"]:
            final[op["path"]] = op
        for path, op in final.items():
            pth = Path(path)
            if op["op"] == "cmd":
                ok = True                   # the agent's own CLI reports problems when undone
            elif op["op"] == "file":
                ok = filesmod.undo_ready(op)
            elif op["op"] == "create":
                ok = _matches(pth, repo, _entry_from(op["entry"]))
            elif op["op"] == "remove":
                ok = not os.path.lexists(pth)
            else:                   # mkdir
                ok = pth.is_dir() and not pth.is_symlink()
            if not ok:
                raise PlanError("undo_blocked",
                                f"{path} changed after that apply; nothing was undone. Fix it by hand or run nak plan")

        for op in reversed(todo["steps"]):
            pth = Path(op["path"])
            if op["op"] == "cmd":
                from nak.core import commands as cmdmod
                cmdmod.undo_op(op)
            elif op["op"] == "file":
                filesmod.undo_op(op)
            elif op["op"] == "create":
                e = _entry_from(op["entry"])
                if e.kind in LINK_KINDS:
                    _remove_link(pth)
                else:
                    if not (pth / MARKER).is_file():
                        raise PlanError("undo_blocked", f"{pth} lost its .nak-copy marker")
                    shutil.rmtree(pth)
            elif op["op"] == "remove":
                e = _entry_from(op["entry"])
                if e.kind in LINK_KINDS:
                    _make_link(e.kind, e.target, pth)
                else:
                    shutil.move(op["backup"], str(pth))
            elif op["op"] == "mkdir":
                with contextlib.suppress(OSError):
                    pth.rmdir()     # only if empty; something else may have been put there
        todo["status"] = "undone"
        todo["undone_at"] = _new_id()
        _write_journal(todo)
        _snapshot(repo)
        return todo

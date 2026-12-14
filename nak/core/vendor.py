"""Downloaded skills: nak add, nak outdated, nak update. Treated like package dependencies.

    c = vendor.prepare_add(st, "github.com/acme/skills", "skills/fx")   # fetch, audit; writes nothing in the repo
    vendor.take(st, c)                                                  # copy into vendor/, lock, commit

    c = vendor.prepare_update(st, "fx")         # fetch, patch, diff, audit (and the caller runs nak test)
    vendor.take(st, c)

Upstream repos are mirrored under ~/.cache/nak/repos/ (git clone --mirror; `git remote
update` to refresh). A skill is exported from a commit with `git archive` (line endings
as committed upstream), so vendor/ holds exactly upstream's files plus the patch from
patches/<skill>.patch, if the lock names one. The patch is a unified diff with paths
relative to the skill folder (a/SKILL.md), applied with `git apply -p1`.

take() runs under nak's lock, refuses if vendor/ or skills.lock changed since the
candidate was prepared, and commits only the skill's folder and skills.lock. It never
pushes.
"""
from __future__ import annotations

import difflib
import hashlib
import io
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from nak.core import audit as auditmod
from nak.core import lock as lockmod
from nak.core import paths
from nak.core.errors import CoreError
from nak.core.state import State, parse_frontmatter

SAFE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


class VendorError(CoreError):
    pass


# ---------------------------------------------------------------- sources

@dataclass(frozen=True)
class Source:
    source: str         # what goes in the lock
    url: str            # what git fetches
    owner: str          # vendor/<owner>/


def parse_source(text: str, owner: str | None = None) -> Source:
    """github.com/<o>/<r>, <o>/<r> (GitHub), https://host/<o>/<r>[.git], git@host:<o>/<r>.git,
    or a local folder / file:// URL (a local git repo; owner = its folder name)."""
    t = text.strip()
    src = url = own = None
    local = Path(t[7:] if t.startswith("file://") else t)
    if t.startswith("file://") or (local.is_absolute() and local.exists()) or t.startswith((".", "~")):
        p = Path(os.path.abspath(paths.expand(str(local)) if t.startswith("~") else local))
        if not p.is_dir():
            raise VendorError("bad_source", f"{p} is not a folder")
        src, url, own = p.as_posix(), str(p), p.name
    elif m := re.match(r"^(?:https?://)?(github\.com|gitlab\.com|bitbucket\.org|[\w.-]+\.\w+)/([\w.-]+)/([\w.-]+?)(?:\.git)?/?$", t):
        host, o, r = m.groups()
        src, url, own = f"{host}/{o}/{r}", (t if t.startswith("http") else f"https://{host}/{o}/{r}.git"), o
    elif m := re.match(r"^git@([\w.-]+):([\w.-]+)/([\w.-]+?)(?:\.git)?$", t):
        host, o, r = m.groups()
        src, url, own = f"{host}/{o}/{r}", t, o
    elif m := re.match(r"^([\w.-]+)/([\w.-]+)$", t):
        o, r = m.groups()
        src, url, own = f"github.com/{o}/{r}", f"https://github.com/{o}/{r}.git", o
    else:
        raise VendorError("bad_source", f"can't read '{text}' as a repo (github.com/owner/repo, a URL, or a local git folder)")
    own = owner or own
    if not SAFE.match(own):
        raise VendorError("bad_owner", f"'{own}' can't be a folder name under vendor/; pass --owner")
    return Source(src, url, own)


def source_of(entry: lockmod.Entry) -> Source:
    s = entry.source
    if Path(s).is_absolute():
        return Source(s, str(Path(s)), entry.owner)
    return Source(s, parse_source(s, entry.owner).url, entry.owner)


# ---------------------------------------------------------------- git

def cache_dir() -> Path:
    return paths.home() / ".cache" / "nak" / "repos"


def git(*args, cwd: Path | None = None, check=True, binary=False) -> subprocess.CompletedProcess:
    cmd = ["git", "-c", "core.autocrlf=false", "-c", "core.safecrlf=false", *args]
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, stdin=subprocess.DEVNULL,
                           **({} if binary else {"text": True, "encoding": "utf-8", "errors": "replace"}))
    except FileNotFoundError:
        raise VendorError("no_git", "git isn't installed or not on PATH") from None
    if check and r.returncode != 0:
        err = r.stderr.decode("utf-8", "replace") if binary else r.stderr
        raise VendorError("git_failed", f"git {' '.join(args[:3])}: {err.strip() or 'failed'}")
    return r


def fetch(src: Source) -> Path:
    """Mirror of the source repo, brought up to date."""
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", src.source).strip("_")[:80] + "-" + \
        hashlib.sha256(src.url.encode()).hexdigest()[:8]
    d = cache_dir() / slug
    if (d / "HEAD").is_file():
        r = git("-C", str(d), "remote", "update", "--prune", check=False)
        if r.returncode != 0:
            raise VendorError("fetch_failed", f"couldn't fetch {src.source}: {r.stderr.strip()}")
    else:
        d.parent.mkdir(parents=True, exist_ok=True)
        tmp = d.with_name(d.name + ".tmp")
        shutil.rmtree(tmp, ignore_errors=True)
        r = git("clone", "--mirror", "--quiet", src.url, str(tmp), check=False)
        if r.returncode != 0:
            shutil.rmtree(tmp, ignore_errors=True)
            raise VendorError("fetch_failed", f"couldn't fetch {src.source}: {r.stderr.strip()}")
        os.replace(tmp, d)
    return d


def resolve(mirror: Path, ref: str | None, track: str | None = None) -> tuple[str, str | None]:
    """(commit sha, branch it follows or None). ref: a branch, tag or commit; None = the
    tracked branch, or the remote's default branch."""
    want = ref or (f"refs/heads/{track}" if track else "HEAD")
    r = git("-C", str(mirror), "rev-parse", "--verify", "--quiet", f"{want}^{{commit}}", check=False)
    if r.returncode != 0:
        raise VendorError("bad_ref", f"'{ref or track or 'HEAD'}' isn't a branch, tag or commit upstream")
    branch = track
    if ref and git("-C", str(mirror), "show-ref", "--verify", "--quiet", f"refs/heads/{ref}", check=False).returncode == 0:
        branch = ref
    return r.stdout.strip(), branch


def export(mirror: Path, sha: str, path: str, dest: Path):
    """The folder `path` at commit `sha`, written to dest (its files at dest's top)."""
    path = path.strip("/")
    r = git("-C", str(mirror), "archive", "--format=tar", sha, "--", path, check=False, binary=True)
    if r.returncode != 0:
        raise VendorError("path_missing", f"no folder '{path}' at {sha[:12]} upstream")
    dest.mkdir(parents=True)
    prefix = path + "/"
    with tarfile.open(fileobj=io.BytesIO(r.stdout)) as tar:
        members = []
        for m in tar.getmembers():                   # git archive gave only `path` and its parents
            m.name = m.name[len(prefix):]
            if m.name:
                members.append(m)
        tar.extractall(dest, members=members, filter="data")
    if not (dest / "SKILL.md").is_file():
        raise VendorError("not_a_skill", f"'{path}' at {sha[:12]} has no SKILL.md")


# ---------------------------------------------------------------- candidates

@dataclass
class Candidate:
    kind: str                           # "add" | "update"
    name: str
    entry: lockmod.Entry                # the lock entry it would write
    folder: Path                        # the new content (patched), in a temp dir
    work: Path                          # temp root; removed by discard()
    old: lockmod.Entry | None = None
    diff: list[str] = field(default_factory=list)
    findings: list = field(default_factory=list)
    lock_text: str = ""                 # skills.lock when prepared (take() refuses if it changed)
    vendor_hash: str | None = None      # the vendor folder's hash when prepared
    note: str = ""
    tests: dict | None = None           # filled in by the caller (ops) for updates

    @property
    def counts(self) -> dict:
        return auditmod.summary(self.findings)

    @property
    def blocked(self) -> bool:
        return self.counts["block"] > 0

    def to_dict(self) -> dict:
        return {"kind": self.kind, "skill": self.name, "entry": self.entry.to_dict(),
                "old": self.old.to_dict() if self.old else None, "diff": self.diff,
                "findings": [f.to_dict() for f in self.findings], "counts": self.counts,
                "blocked": self.blocked, "note": self.note, "tests": self.tests,
                "dest": f"vendor/{self.entry.owner}/{self.name}"}

    def discard(self):
        shutil.rmtree(self.work, ignore_errors=True)


def _lock_text(repo: Path) -> str:
    f = repo / lockmod.FILE
    return f.read_text(encoding="utf-8") if f.is_file() else ""


def _skill_name(folder: Path) -> str:
    fm = parse_frontmatter((folder / "SKILL.md").read_text(encoding="utf-8", errors="replace")) or {}
    name = (fm.get("name") or "").strip()
    if not name or not fm.get("description", "").strip():
        raise VendorError("bad_skill", "its SKILL.md frontmatter needs name and description")
    if not SAFE.match(name):
        raise VendorError("bad_skill", f"its name '{name}' can't be a folder name")
    return name


def prepare_add(st: State, source: str, skill_path: str, ref: str | None = None,
                agents: list[str] | None = None, owner: str | None = None) -> Candidate:
    src = parse_source(source, owner)
    for a in agents or []:
        if a not in st.agents:
            raise VendorError("unknown_agent", f"no agent '{a}' in targets.toml ({', '.join(st.agents)})")
    mirror = fetch(src)
    sha, branch = resolve(mirror, ref)
    work = Path(tempfile.mkdtemp(prefix="nak-vendor-"))
    try:
        new = work / "new"
        export(mirror, sha, skill_path, new)
        name = _skill_name(new)
        entries = lockmod.read(st.repo)
        if name in st.skills or name in st.deprecated or name in entries:
            where = st.skills.get(name) or st.deprecated.get(name)
            at = where.path.relative_to(st.repo).as_posix() if where else "skills.lock"
            raise VendorError("name_taken", f"a skill named '{name}' already exists ({at}); names are unique across the repo")
        entry = lockmod.Entry(name, src.source, skill_path.strip("/"), sha, lockmod.content_hash(new), src.owner,
                              branch, None, list(agents) if agents else None)
        c = Candidate("add", name, entry, new, work, lock_text=_lock_text(st.repo))
        c.diff = _diff(None, new)
        c.findings = auditmod.audit_folder(new)
        if (st.repo / "vendor" / src.owner / name).exists():
            raise VendorError("exists", f"vendor/{src.owner}/{name} already exists")
        return c
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise


def prepare_update(st: State, name: str, ref: str | None = None) -> Candidate:
    entries = lockmod.read(st.repo)
    if name not in entries:
        if name in st.skills or name in st.deprecated:
            raise VendorError("not_vendor", f"'{name}' isn't a downloaded skill (no skills.lock entry)")
        raise VendorError("unknown_skill", f"no skill named '{name}' in skills.lock")
    old = entries[name]
    if name in st.deprecated:
        raise VendorError("deprecated_skill", f"'{name}' is deprecated; nak restore {name} first")
    folder = old.folder(st.repo)
    if not folder.is_dir():
        raise VendorError("missing", f"{folder.relative_to(st.repo).as_posix()} is gone; it's still in skills.lock")
    have = lockmod.content_hash(folder)
    if have != old.hash:
        raise VendorError("hash_mismatch", f"vendor/{old.owner}/{name} was edited by hand (doesn't match skills.lock); "
                                           "nak audit shows it. Put it back (git checkout) or fork it into core/")
    src = source_of(old)
    mirror = fetch(src)
    sha, branch = resolve(mirror, ref, old.track)
    work = Path(tempfile.mkdtemp(prefix="nak-vendor-"))
    try:
        new = work / "new"
        export(mirror, sha, old.path, new)
        got = _skill_name(new)
        if got != name:
            raise VendorError("renamed", f"upstream renamed the skill to '{got}'; nak deprecate {name} and nak add it again")
        if old.patch:
            _apply_patch(st.repo / old.patch, new)
        entry = lockmod.Entry(name, old.source, old.path, sha, lockmod.content_hash(new), old.owner,
                              branch if ref else old.track, old.patch, old.agents, dict(old.extra))
        c = Candidate("update", name, entry, new, work, old, lock_text=_lock_text(st.repo), vendor_hash=have)
        c.diff = _diff(folder, new)
        c.findings = auditmod.audit_folder(new)
        if entry.hash == old.hash:
            c.note = "up to date" if sha == old.ref else "nothing changed in the skill; only the pinned commit moves"
        return c
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise


def _apply_patch(patch: Path, folder: Path):
    if not patch.is_file():
        raise VendorError("patch_missing", f"{patch} (named in skills.lock) doesn't exist")
    r = git("apply", "-p1", "--whitespace=nowarn", str(patch.resolve()), cwd=folder, check=False)
    if r.returncode != 0:
        raise VendorError("patch_failed", f"{patch.name} no longer applies to the new version; nothing changed. "
                                          f"Fix the patch or fork the skill into core/.\n{r.stderr.strip()}")


# ---------------------------------------------------------------- diff

def _files(folder: Path | None) -> dict[str, Path]:
    if folder is None or not folder.is_dir():
        return {}
    return {p.relative_to(folder).as_posix(): p for p in sorted(folder.rglob("*")) if p.is_file()}


def _diff(old: Path | None, new: Path) -> list[str]:
    a, b = _files(old), _files(new)
    out = []
    for rel in sorted(set(a) | set(b)):
        da = a[rel].read_bytes() if rel in a else None
        db = b[rel].read_bytes() if rel in b else None
        if da is not None and db is not None and da.replace(b"\r\n", b"\n") == db.replace(b"\r\n", b"\n"):
            continue
        if (da and b"\0" in da[:8192]) or (db and b"\0" in db[:8192]):
            out.append(f"binary {rel}: {'added' if da is None else 'removed' if db is None else 'changed'}")
            continue
        ta = da.decode("utf-8", "replace").replace("\r\n", "\n").splitlines(keepends=True) if da is not None else []
        tb = db.decode("utf-8", "replace").replace("\r\n", "\n").splitlines(keepends=True) if db is not None else []
        out.extend(l.rstrip("\n") for l in difflib.unified_diff(
            ta, tb, f"a/{rel}" if da is not None else "/dev/null", f"b/{rel}" if db is not None else "/dev/null"))
    return [auditmod.visible(l) for l in out]


# ---------------------------------------------------------------- take

def take(st: State, c: Candidate, commit: bool = True) -> dict:
    """Write a prepared candidate into vendor/ and skills.lock, then commit those two paths."""
    from nak.core import plan as planmod
    if c.blocked:
        raise VendorError("audit_blocked", "the audit blocked this; nothing changed (nak audit shows why)")
    dest = st.repo / "vendor" / c.entry.owner / c.name
    rel = dest.relative_to(st.repo).as_posix()
    with planmod.lock():
        if _lock_text(st.repo) != c.lock_text:
            raise VendorError("stale", "skills.lock changed since this was checked; run it again")
        if c.kind == "add" and dest.exists():
            raise VendorError("exists", f"{rel} appeared since this was checked")
        if c.kind == "update" and lockmod.content_hash(dest) != c.vendor_hash:
            raise VendorError("stale", f"{rel} changed since this was checked; run it again")
        backup = None
        if dest.exists():
            backup = c.work / "old"
            shutil.move(str(dest), str(backup))
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(c.folder, dest)
            entries = lockmod.read(st.repo)
            entries[c.name] = c.entry
            lockmod.write(st.repo, entries)
        except BaseException:
            shutil.rmtree(dest, ignore_errors=True)
            if backup is not None:
                shutil.move(str(backup), str(dest))
            if c.lock_text:
                (st.repo / lockmod.FILE).write_text(c.lock_text, encoding="utf-8", newline="\n")
            else:
                (st.repo / lockmod.FILE).unlink(missing_ok=True)
            raise
    out = {"skill": c.name, "dest": rel, "ref": c.entry.ref, "committed": None, "commit_note": ""}
    if commit:
        out["committed"], out["commit_note"] = _commit(st.repo, [rel, lockmod.FILE], _message(c))
    c.discard()
    return out


def _message(c: Candidate) -> str:
    short = c.entry.ref[:12]
    if c.kind == "add":
        return f"vendor: add {c.name} from {c.entry.source} at {short}"
    return f"vendor: update {c.name} to {short} (was {c.old.ref[:12]})"


def _commit(repo: Path, rels: list[str], message: str) -> tuple[str | None, str]:
    inside = git("-C", str(repo), "rev-parse", "--is-inside-work-tree", check=False)
    if inside.returncode != 0 or inside.stdout.strip() != "true":
        return None, "not a git checkout; nothing committed"
    git("-C", str(repo), "add", "-A", "--", *rels)
    r = git("-C", str(repo), "commit", "--quiet", "-m", message, "--", *rels, check=False)
    if r.returncode != 0:
        return None, f"files are in place but the commit failed; commit them yourself: {(r.stderr or r.stdout).strip()}"
    sha = git("-C", str(repo), "rev-parse", "HEAD").stdout.strip()
    return sha, f"committed {sha[:12]} (not pushed)"


# ---------------------------------------------------------------- outdated

def outdated(st: State) -> list[dict]:
    """Each locked skill: up to date, behind (with how many commits), or its source / path gone."""
    rows = []
    mirrors: dict[str, Path | VendorError] = {}
    for name, e in sorted(lockmod.read(st.repo).items()):
        row = {"skill": name, "source": e.source, "ref": e.ref, "track": e.track, "status": "", "latest": None,
               "behind": None, "detail": "", "deprecated": name in st.deprecated}
        src = source_of(e)
        if src.url not in mirrors:
            try:
                mirrors[src.url] = fetch(src)
            except VendorError as err:
                mirrors[src.url] = err
        m = mirrors[src.url]
        if isinstance(m, VendorError):
            row.update(status="source_gone", detail=m.message)
            rows.append(row)
            continue
        try:
            sha, _ = resolve(m, None, e.track)
        except VendorError as err:
            row.update(status="source_gone", detail=f"branch '{e.track}' is gone upstream" if e.track else err.message)
            rows.append(row)
            continue
        row["latest"] = sha
        if git("-C", str(m), "cat-file", "-e", f"{sha}:{e.path}/SKILL.md", check=False).returncode != 0:
            row.update(status="path_gone", detail=f"upstream no longer has {e.path}/SKILL.md; consider nak deprecate {name}")
        elif sha == e.ref:
            row.update(status="current")
        else:
            n = git("-C", str(m), "rev-list", "--count", f"{e.ref}..{sha}", "--", e.path, check=False)
            known = git("-C", str(m), "cat-file", "-e", f"{e.ref}^{{commit}}", check=False).returncode == 0
            if not known:
                row.update(status="behind", detail="the pinned commit is gone upstream (history rewritten)")
            elif n.returncode == 0 and n.stdout.strip() == "0":
                row.update(status="current", detail="upstream moved, but nothing changed in this skill's folder")
            else:
                row.update(status="behind", behind=int(n.stdout.strip()) if n.returncode == 0 else None,
                           detail=f"{n.stdout.strip()} commit(s) touch this skill")
        rows.append(row)
    return rows

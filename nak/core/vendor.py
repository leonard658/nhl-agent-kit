"""Downloaded skills: nak add, outdated, update, patch and fork. Treated like package dependencies.

    c = vendor.prepare_add(st, "github.com/acme/skills", "skills/fx")   # fetch, audit; writes nothing in the repo
    vendor.take(st, c)                                                  # copy into vendor/, lock, commit

    c = vendor.prepare_update(st, "fx")         # fetch, patch, diff, audit (and the caller runs nak test)
    vendor.take(st, c)

    vendor.patch_start(st, "fx"); c = vendor.prepare_patch(st, "fx"); vendor.take(st, c)
    vendor.fork(st, vendor.fork_check(st, "fx"))      # vendor/<o>/fx -> core/fx, lock entry gone

Upstream repos are mirrored under ~/.cache/nak/repos/ (git clone --mirror; `git remote
update` to refresh). A skill is exported from a commit with `git archive` (line endings
as committed upstream), so vendor/ holds exactly upstream's files plus the patch from
patches/<skill>.patch, if the lock names one. The patch is a unified diff with paths
relative to the skill folder (a/SKILL.md), applied with `git apply -p1`.

take() runs under nak's lock, refuses if vendor/ or skills.lock changed since the
candidate was prepared, and commits only the skill's folder and skills.lock (plus the
patch file, for a patch). It never pushes. fork() moves a vendor skill into core/ (or
agents/<agent>/ for a single-agent scope) and drops its lock entry and patch.
"""
from __future__ import annotations

import difflib
import hashlib
import io
import json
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


def _mirror_path(src: Source) -> Path:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", src.source).strip("_")[:80] + "-" + \
        hashlib.sha256(src.url.encode()).hexdigest()[:8]
    return cache_dir() / slug


def mirror_with(src: Source, sha: str) -> Path:
    """A mirror that holds commit sha: the cached one if it already has it (no network), else fetched."""
    d = _mirror_path(src)
    if (d / "HEAD").is_file() and git("-C", str(d), "cat-file", "-e", f"{sha}^{{commit}}", check=False).returncode == 0:
        return d
    d = fetch(src)
    if git("-C", str(d), "cat-file", "-e", f"{sha}^{{commit}}", check=False).returncode != 0:
        raise VendorError("ref_gone", f"the pinned commit {sha[:12]} is gone upstream (history rewritten); "
                                      "nak update takes a new one")
    return d


def fetch(src: Source) -> Path:
    """Mirror of the source repo, brought up to date."""
    d = _mirror_path(src)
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
    kind: str                           # "add" | "update" | "patch"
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
    patch_bytes: bytes | None = None    # kind "patch": the new patch file's content (b"" = remove it)
    patch_rel: str = ""                 # kind "patch": that file, relative to the repo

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
                "dest": f"vendor/{self.entry.owner}/{self.name}",
                **({"patch": self.patch_rel, "patch_text": self.patch_bytes.decode("utf-8", "replace")}
                   if self.kind == "patch" else {})}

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
        from nak.core import bundled
        if name in st.skills or name in st.deprecated or name in entries or name in bundled.names():
            where = st.skills.get(name) or st.deprecated.get(name)
            at = (where.path.relative_to(st.repo).as_posix() if where
                  else "skills.lock" if name in entries else "nak/skills, shipped with nak")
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
        if c.kind in ("update", "patch") and lockmod.content_hash(dest) != c.vendor_hash:
            raise VendorError("stale", f"{rel} changed since this was checked; run it again")
        patch_file = st.repo / c.patch_rel if c.kind == "patch" else None
        old_patch = patch_file.read_bytes() if patch_file is not None and patch_file.is_file() else None
        backup = None
        if dest.exists():
            backup = c.work / "old"
            shutil.move(str(dest), str(backup))
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(c.folder, dest)
            if patch_file is not None:
                if c.patch_bytes:
                    patch_file.parent.mkdir(exist_ok=True)
                    patch_file.write_bytes(c.patch_bytes)
                else:
                    patch_file.unlink(missing_ok=True)
            entries = lockmod.read(st.repo)
            entries[c.name] = c.entry
            lockmod.write(st.repo, entries)
        except BaseException:
            shutil.rmtree(dest, ignore_errors=True)
            if backup is not None:
                shutil.move(str(backup), str(dest))
            if patch_file is not None:
                if old_patch is None:
                    patch_file.unlink(missing_ok=True)
                else:
                    patch_file.write_bytes(old_patch)
            if c.lock_text:
                (st.repo / lockmod.FILE).write_text(c.lock_text, encoding="utf-8", newline="\n")
            else:
                (st.repo / lockmod.FILE).unlink(missing_ok=True)
            raise
    out = {"skill": c.name, "dest": rel, "ref": c.entry.ref, "committed": None, "commit_note": ""}
    if commit:
        rels = [rel, lockmod.FILE]
        if patch_file is not None:
            rels.append(patch_file.relative_to(st.repo).as_posix())
        out["committed"], out["commit_note"] = _commit(st.repo, rels, _message(c))
    c.discard()
    return out


def _message(c: Candidate) -> str:
    short = c.entry.ref[:12]
    if c.kind == "add":
        return f"vendor: add {c.name} from {c.entry.source} at {short}"
    if c.kind == "patch":
        return f"patches: {'update' if c.patch_bytes else 'remove'} {c.name}.patch"
    return f"vendor: update {c.name} to {short} (was {c.old.ref[:12]})"


def _commit(repo: Path, rels: list[str], message: str) -> tuple[str | None, str]:
    inside = git("-C", str(repo), "rev-parse", "--is-inside-work-tree", check=False)
    if inside.returncode != 0 or inside.stdout.strip() != "true":
        return None, "not a git checkout; nothing committed"
    # a path that's gone now and was never tracked can't be staged (git: pathspec did not match)
    rels = [r for r in rels if (repo / r).exists() or git("-C", str(repo), "ls-files", "--", r).stdout.strip()]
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


# ---------------------------------------------------------------- patch (small local edits)
#
#   vendor.patch_start(st, "fx")            # editable copy at ~/.local/state/nak/patch/fx/
#   c = vendor.prepare_patch(st, "fx")      # diff the copy against upstream -> a Candidate
#   vendor.take(st, c)                      # writes patches/fx.patch, vendor/, skills.lock; commits
#
# The patch is always computed against upstream's own files at the pinned commit, so it
# holds every local change (old and new), and `nak update` can reapply it.

def patch_dir() -> Path:
    from nak.core.plan import state_dir
    return state_dir() / "patch"


def _locked(st: State, name: str) -> lockmod.Entry:
    entries = lockmod.read(st.repo)
    if name not in entries:
        if name in st.skills or name in st.deprecated:
            raise VendorError("not_vendor", f"'{name}' isn't a downloaded skill (no skills.lock entry); "
                                            "edit it in place")
        raise VendorError("unknown_skill", f"no skill named '{name}' in skills.lock")
    if name in st.deprecated:
        raise VendorError("deprecated_skill", f"'{name}' is deprecated; nak restore {name} first")
    e = entries[name]
    if not e.folder(st.repo).is_dir():
        raise VendorError("missing", f"vendor/{e.owner}/{name} is gone; it's still in skills.lock")
    return e


def _meta(name: str) -> Path:
    return patch_dir() / f"{name}.json"


def patch_start(st: State, name: str) -> dict:
    """Copy the vendor skill (with its current patch) to a folder you edit freely."""
    e = _locked(st, name)
    work = patch_dir() / name
    if work.exists():
        raise VendorError("editing", f"{name} is already being edited in {work}; "
                                     f"nak patch {name} --save or --discard")
    folder = e.folder(st.repo)
    have = lockmod.content_hash(folder)
    work.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(folder, work)
    _meta(name).write_text(json.dumps({"ref": e.ref, "vendor_hash": have}), encoding="utf-8")
    note = ""
    if have != e.hash:
        note = (f"vendor/{e.owner}/{name} was edited by hand; the copy keeps those edits, "
                "and saving turns them into the patch")
    return {"skill": name, "path": str(work), "patch": e.patch, "note": note}


def patch_discard(name: str) -> dict:
    work, meta = patch_dir() / name, _meta(name)
    if not work.exists() and not meta.exists():
        raise VendorError("not_editing", f"{name} isn't being edited (nak patch {name} starts)")
    shutil.rmtree(work, ignore_errors=True)
    meta.unlink(missing_ok=True)
    return {"skill": name, "discarded": str(work)}


def patch_finish(name: str, saved_hash: str):
    """After a saved patch: drop the editable copy if it's what was saved (not after --remove)."""
    work = patch_dir() / name
    if work.is_dir() and lockmod.content_hash(work) == saved_hash:
        shutil.rmtree(work, ignore_errors=True)
        _meta(name).unlink(missing_ok=True)


def _tree(folder: Path) -> str:
    git("add", "-A", cwd=folder)
    return git("write-tree", cwd=folder).stdout.strip()


def _make_patch(upstream: Path, edited: Path, scratch: Path) -> bytes:
    """A git-apply -p1 patch (a/<file>, b/<file>) turning upstream into edited. b"" if equal."""
    shutil.copytree(upstream, scratch)
    git("init", "-q", cwd=scratch)
    before = _tree(scratch)
    for p in scratch.iterdir():
        if p.name != ".git":
            shutil.rmtree(p) if p.is_dir() and not p.is_symlink() else p.unlink()
    for p in edited.iterdir():
        if p.name == ".git":
            continue
        (shutil.copytree if p.is_dir() and not p.is_symlink() else shutil.copy2)(p, scratch / p.name)
    after = _tree(scratch)
    r = git("diff", "--binary", "--full-index", "--no-color", "--no-ext-diff", "--no-renames",
            "--src-prefix=a/", "--dst-prefix=b/", before, after, cwd=scratch, binary=True)
    return r.stdout


def prepare_patch(st: State, name: str, remove: bool = False) -> Candidate:
    """Diff the edited copy (or, with remove, upstream itself) against upstream's files at the
    pinned commit, check the patch rebuilds the copy, and audit the result. Writes nothing in
    the repo."""
    e = _locked(st, name)
    work_copy = patch_dir() / name
    started = None
    if not remove:
        if not work_copy.is_dir():
            raise VendorError("not_editing", f"{name} isn't being edited; nak patch {name} makes a copy to edit")
        try:
            started = json.loads(_meta(name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise VendorError("not_editing", f"{work_copy} has no record of when it started; "
                                             f"nak patch {name} --discard and start again") from None
    folder = e.folder(st.repo)
    have = lockmod.content_hash(folder)
    if started and (started.get("ref") != e.ref or started.get("vendor_hash") != have):
        raise VendorError("stale", f"vendor/{e.owner}/{name} changed since you started editing (an update?); "
                                   f"saving would undo that. Copy your edits aside, nak patch {name} --discard, "
                                   "and start again")
    mirror = mirror_with(source_of(e), e.ref)
    tmp = Path(tempfile.mkdtemp(prefix="nak-patch-"))
    try:
        upstream = tmp / "upstream"
        export(mirror, e.ref, e.path, upstream)
        edited = upstream if remove else work_copy
        if not (edited / "SKILL.md").is_file():
            raise VendorError("not_a_skill", f"{edited} has no SKILL.md")
        if _skill_name(edited) != name:
            raise VendorError("renamed", f"the copy's SKILL.md renames the skill; a patch can't rename. "
                                         f"Fork it instead (nak fork {name})")
        text = _make_patch(upstream, edited, tmp / "scratch")
        new = tmp / "new"
        export(mirror, e.ref, e.path, new)
        rel = e.patch or f"patches/{name}.patch"
        if text:
            (tmp / "p.patch").write_bytes(text)
            _apply_patch(tmp / "p.patch", new)
            if lockmod.content_hash(new) != lockmod.content_hash(edited):
                raise VendorError("patch_roundtrip", "the patch doesn't rebuild your copy exactly "
                                                     "(empty folders or symlinks?); nothing changed")
        entry = lockmod.Entry(name, e.source, e.path, e.ref, lockmod.content_hash(new), e.owner, e.track,
                              rel if text else None, e.agents, dict(e.extra))
        c = Candidate("patch", name, entry, new, tmp, e, lock_text=_lock_text(st.repo), vendor_hash=have,
                      patch_bytes=text, patch_rel=rel)
        c.diff = _diff(folder, new)
        c.findings = auditmod.audit_folder(new)
        same_file = (st.repo / rel).read_bytes() == text if (st.repo / rel).is_file() else not text
        if entry.hash == have and entry.patch == e.patch and same_file:
            c.note = "no changes"
        return c
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise


# ---------------------------------------------------------------- fork (make it your own)

def fork_check(st: State, name: str, group: str | None = None) -> dict:
    """Where a vendor skill would move (core/[<group>/]<name>, or agents/<a>/[<group>/]<name>
    for a skill locked to one agent) and what goes with it. Writes nothing."""
    from nak.core.author import check_group
    e = _locked(st, name)
    if e.agents and len(e.agents) > 1:
        raise VendorError("fork_scoped", f"{name} is limited to {', '.join(e.agents)} in skills.lock; a skill of "
                                         "your own goes to every agent (core/) or to one (agents/<agent>/)")
    root = f"agents/{e.agents[0]}" if e.agents else "core"
    group = check_group(st, group, st.repo / root)
    dest = f"{root}/{group}/{name}" if group else f"{root}/{name}"
    if (st.repo / dest).exists():
        raise VendorError("exists", f"{dest} already exists")
    folder = e.folder(st.repo)
    have = lockmod.content_hash(folder)
    notes = []
    if have != e.hash:
        notes.append("the vendor folder was edited by hand; the fork keeps those edits")
    if e.patch:
        notes.append(f"its patch is already in the files; {e.patch} is removed")
    if not (folder / "tests.yaml").is_file():
        notes.append("it has no tests.yaml; add one and run nak test")
    findings = auditmod.audit_folder(folder)
    counts = auditmod.summary(findings)
    return {"skill": name, "from": f"vendor/{e.owner}/{name}", "to": dest, "source": e.source, "ref": e.ref,
            "patch": e.patch, "notes": notes, "findings": [f.to_dict() for f in findings],
            "counts": counts, "blocked": counts["block"] > 0,
            "lock_text": _lock_text(st.repo), "vendor_hash": have}


def fork(st: State, check: dict, commit: bool = True) -> dict:
    """Move a checked vendor skill into core/ (or agents/<agent>/), drop its lock entry and
    patch, and commit. The name stays, so profiles and enabled lists keep working."""
    from nak.core import plan as planmod
    if check["blocked"]:
        raise VendorError("audit_blocked", "the audit blocked this; nothing changed (nak audit shows why)")
    name = check["skill"]
    src, dest = st.repo / check["from"], st.repo / check["to"]
    with planmod.lock():
        if _lock_text(st.repo) != check["lock_text"] or not src.is_dir() or \
                lockmod.content_hash(src) != check["vendor_hash"]:
            raise VendorError("stale", f"{check['from']} or skills.lock changed since this was checked; run it again")
        if dest.exists():
            raise VendorError("exists", f"{check['to']} appeared since this was checked")
        patch = st.repo / check["patch"] if check["patch"] else None
        old_patch = patch.read_bytes() if patch is not None and patch.is_file() else None
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dest))
        try:
            entries = lockmod.read(st.repo)
            entries.pop(name, None)
            lockmod.write(st.repo, entries)
            if patch is not None:
                patch.unlink(missing_ok=True)
        except BaseException:
            shutil.move(str(dest), str(src))
            (st.repo / lockmod.FILE).write_text(check["lock_text"], encoding="utf-8", newline="\n")
            if old_patch is not None:
                patch.write_bytes(old_patch)
            raise
        if src.parent.is_dir() and not any(src.parent.iterdir()):
            src.parent.rmdir()
    out = {"skill": name, "from": check["from"], "to": check["to"], "committed": None, "commit_note": ""}
    if commit:
        rels = [check["from"], check["to"], lockmod.FILE] + ([check["patch"]] if check["patch"] else [])
        area = check["to"].split("/")[0]
        out["committed"], out["commit_note"] = _commit(
            st.repo, rels, f"{area}: fork {name} from {check['source']} at {check['ref'][:12]} "
                           f"(was {check['from']})")
    return out

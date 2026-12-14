"""skills.lock: where each downloaded (vendor) skill came from, pinned, with a content hash.

    entries = lock.read(repo)              # {name: Entry}
    lock.write(repo, entries)              # rewrites the whole file, sorted by name
    lock.content_hash(folder)              # "sha256:<hex>", line endings normalized

    [frontend-design]
    source = "github.com/vercel-labs/agent-skills"   # what `nak add` was given (normalized)
    path   = "skills/frontend-design"                 # folder inside the source repo
    ref    = "<full commit sha>"                       # what vendor/ holds
    hash   = "sha256:..."                              # content of vendor/<owner>/<name>/
    owner  = "vercel-labs"                             # vendor/<owner>/<name>/
    track  = "main"                                    # optional: branch `nak outdated` follows
    patch  = "patches/frontend-design.patch"           # optional
    agents = ["claude"]                                # optional: only these agents

The hash covers file names and bytes with CRLF turned into LF in text files, so a
Windows checkout (core.autocrlf) and a Linux one hash the same.
"""
from __future__ import annotations

import hashlib
import json
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from nak.core.errors import CoreError

FILE = "skills.lock"
HEADER = ("# skills.lock: written by nak add / nak update. Don't edit by hand.\n"
          "# One section per vendor skill: source, path, pinned commit, content hash (README \"Downloaded skills\").\n")
FIELDS = ("source", "path", "ref", "hash", "owner", "track", "patch", "agents")


class LockError(CoreError):
    pass


@dataclass
class Entry:
    name: str
    source: str
    path: str
    ref: str
    hash: str
    owner: str
    track: str | None = None
    patch: str | None = None
    agents: list[str] | None = None
    extra: dict = field(default_factory=dict)       # unknown keys, kept as they are

    def folder(self, repo: Path) -> Path:
        return repo / "vendor" / self.owner / self.name

    def to_dict(self) -> dict:
        d = {k: getattr(self, k) for k in FIELDS if getattr(self, k) is not None}
        return {"name": self.name, **d, **self.extra}


def read(repo: Path) -> dict[str, Entry]:
    f = repo / FILE
    if not f.is_file():
        return {}
    try:
        data = tomllib.loads(f.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise LockError("bad_lock", f"{f}: {e}") from None
    out = {}
    for name, d in data.items():
        if not isinstance(d, dict):
            raise LockError("bad_lock", f"{f}: '{name}' must be a [section]")
        missing = [k for k in ("source", "path", "ref", "hash", "owner") if not isinstance(d.get(k), str) or not d[k]]
        if missing:
            raise LockError("bad_lock", f"{f}: [{name}] is missing {', '.join(missing)}")
        agents = d.get("agents")
        if agents is not None and (not isinstance(agents, list) or not all(isinstance(a, str) for a in agents)):
            raise LockError("bad_lock", f"{f}: [{name}] agents must be a list of agent ids")
        out[name] = Entry(name, d["source"], d["path"], d["ref"], d["hash"], d["owner"], d.get("track"),
                          d.get("patch"), agents, {k: v for k, v in d.items() if k not in FIELDS})
    return out


def _value(v) -> str:
    if isinstance(v, list):
        return "[" + ", ".join(_value(x) for x in v) + "]"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    return json.dumps(str(v), ensure_ascii=False)       # a valid TOML basic string


def dumps(entries: dict[str, Entry]) -> str:
    parts = [HEADER]
    for name in sorted(entries):
        e = entries[name]
        key = name if all(c.isalnum() or c in "-_" for c in name) else json.dumps(name)
        lines = [f"[{key}]"]
        for k, v in list(e.to_dict().items())[1:]:
            lines.append(f"{k:<6} = {_value(v)}")
        parts.append("\n".join(lines) + "\n")
    return "\n".join(parts)


def write(repo: Path, entries: dict[str, Entry]):
    f = repo / FILE
    text = dumps(entries)
    tomllib.loads(text)                                  # never write a file nak can't read back
    tmp = f.with_name(f".{FILE}.nak-tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, f)


def _is_text(data: bytes) -> bool:
    return b"\0" not in data[:8192]


def content_hash(folder: Path) -> str:
    """sha256 over (relative path, bytes) of every file, sorted; CRLF -> LF in text files.
    Symlinks inside the folder are hashed by their target text, never followed."""
    h = hashlib.sha256()
    for root, dirs, files in os.walk(folder):
        dirs.sort()
        for name in sorted(files + [d for d in dirs if Path(root, d).is_symlink()]):
            p = Path(root, name)
            rel = p.relative_to(folder).as_posix()
            if p.is_symlink():
                data = b"symlink:" + os.readlink(p).encode()
            else:
                data = p.read_bytes()
                if _is_text(data):
                    data = data.replace(b"\r\n", b"\n")
            h.update(rel.encode() + b"\0" + data + b"\0")
    return "sha256:" + h.hexdigest()

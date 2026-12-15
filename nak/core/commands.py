"""Command steps: changes nak makes through an agent's own CLI instead of editing a file.

Used where the file is the agent's busy state file (Claude Code keeps MCP servers in
~/.claude.json, which it rewrites all the time, so a backed-up edit could never be
undone) or where the agent manages installs itself (plugins and marketplaces).

    want = CmdWant("claude", "mcp", "kit-echo", spec, add=[...], remove=[...], env={...})
    steps, conflicts, record = commands.build(wants, present)   # present: (agent, kind) -> set of names
    commands.apply_step(step, rec, log)                         # runs the command(s), journals the undo

What nak added is recorded in ~/.local/state/nak/owned-commands.json (written as a file
step, so undo restores it): the spec's hash and the commands that add and remove it.
nak changes or removes only what it added. Something of the same name that nak didn't
add is a conflict and is left alone. A changed spec is removed and added again.

With NAK_HOME set (tests, dry runs, --home), a command runs only if its env points the CLI
into that home (Claude Code's CLAUDE_CONFIG_DIR, Codex's CODEX_HOME). A CLI that can't be
redirected (Antigravity's `agy plugin`, which always writes the real ~/.gemini) is a
conflict in the plan and is never run, so a scratch apply can't reach the real home.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from nak.core import paths
from nak.core.errors import CoreError


class CommandError(CoreError):
    pass


def owned_file() -> Path:
    return paths.home() / ".local" / "state" / "nak" / "owned-commands.json"


def read_owned() -> dict:
    try:
        d = json.loads(owned_file().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def redirected(env: dict) -> bool:
    """True if a command with this env stays out of the real home: always without NAK_HOME;
    with it, only if env names at least one folder and every one is inside NAK_HOME."""
    if not os.environ.get("NAK_HOME"):
        return True
    home = paths.home()
    return bool(env) and all(Path(v).resolve().is_relative_to(home) for v in env.values())


def _not_redirected(agent: str) -> str:
    return (f"{agent}'s CLI can't be pointed at NAK_HOME ({paths.home()}); skipped so it never "
            "writes the real home")


def spec_hash(spec) -> str:
    return hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()[:16]


@dataclass
class CmdWant:
    agent: str
    kind: str                       # "mcp" | "marketplace" | "plugin"
    name: str
    spec: dict                      # what is wanted (hashed to notice changes)
    add: list[list[str]]            # commands that add it
    remove: list[list[str]]         # commands that remove it
    env: dict = field(default_factory=dict)
    note: str = ""

    @property
    def key(self) -> str:
        return f"{self.agent}:{self.kind}:{self.name}"


@dataclass
class CmdStep:
    agent: str
    kind: str
    name: str
    action: str                     # "add" | "remove" | "replace"
    run: list[list[str]]            # commands to run, in order
    undo: list[list[str]]           # commands that put it back as it was
    env: dict = field(default_factory=dict)
    summary: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"agent": self.agent, "kind": self.kind, "name": self.name, "action": self.action,
                "run": self.run, "undo": self.undo, "summary": self.summary}


@dataclass
class CmdConflict:
    agent: str
    kind: str
    name: str
    message: str

    def to_dict(self) -> dict:
        return {"agent": self.agent, "kind": self.kind, "name": self.name, "message": self.message}


def build(wants: list[CmdWant], present) -> tuple[list[CmdStep], list[CmdConflict], dict]:
    """present(agent, kind) -> set of names there now (None: can't tell, e.g. CLI missing).
    Returns the steps, the conflicts, and the ownership record after them."""
    owned = read_owned()
    new = dict(owned)
    steps, conflicts = [], []
    cache: dict = {}

    def there(agent, kind):
        if (agent, kind) not in cache:
            cache[(agent, kind)] = present(agent, kind)
        return cache[(agent, kind)]

    wanted_keys = set()
    for w in wants:
        wanted_keys.add(w.key)
        now = there(w.agent, w.kind)
        rec = owned.get(w.key)
        h = spec_hash(w.spec)
        if not redirected(w.env):
            conflicts.append(CmdConflict(w.agent, w.kind, w.name, _not_redirected(w.agent)))
            continue
        if now is None:
            conflicts.append(CmdConflict(w.agent, w.kind, w.name, "can't see what's installed (is its CLI on PATH?); skipped"))
            continue
        label = f"{w.kind} {w.name}"
        if w.name not in now:
            steps.append(CmdStep(w.agent, w.kind, w.name, "add", w.add, w.remove, w.env,
                                 [f"+ {label}"] + ([f"note: {w.note}"] if w.note else [])))
        elif rec is None:
            conflicts.append(CmdConflict(w.agent, w.kind, w.name, f"a {w.kind} named {w.name} is already there and "
                                                                  "nak didn't add it; left alone"))
            continue
        elif rec.get("hash") != h:
            steps.append(CmdStep(w.agent, w.kind, w.name, "replace", rec["remove"] + w.add, w.remove + rec["add"],
                                 w.env, [f"~ {label} (changed in the repo)"]))
        new[w.key] = {"hash": h, "add": w.add, "remove": w.remove, "env": w.env}
    for key, rec in owned.items():
        if key in wanted_keys:
            continue
        agent, kind, name = key.split(":", 2)
        if not redirected(rec.get("env") or {}):
            conflicts.append(CmdConflict(agent, kind, name, _not_redirected(agent)))
            continue
        now = there(agent, kind)
        if now is not None and name in now:
            steps.append(CmdStep(agent, kind, name, "remove", rec["remove"], rec["add"], rec.get("env") or {},
                                 [f"- {kind} {name} (no longer in the repo)"]))
        new.pop(key, None)
    return steps, conflicts, new


def record_step(new: dict):
    """The file step that writes the ownership record (None if unchanged)."""
    from nak.core.files import FileStep, _read
    f = owned_file()
    before = _read(f)
    after = (json.dumps(new, indent=2, sort_keys=True) + "\n").encode("utf-8") if new else None
    if after == before:
        return None
    return FileStep(f, (), "nak", before, after, ["nak's record of what it added through agents' CLIs"], restart=False)


def run_argv(argv: list[str], env: dict) -> subprocess.CompletedProcess:
    """Run one agent command. Replaced in fast tests (they never start a real agent CLI)."""
    import shutil
    exe = shutil.which(argv[0])
    if exe is None:
        raise CommandError("not_installed", f"{argv[0]} isn't on PATH")
    return subprocess.run([exe, *argv[1:]], env={**os.environ, **env}, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=300)


def _run_all(cmds: list[list[str]], env: dict):
    if cmds and not redirected(env):        # last guard: build() already skips these
        raise CommandError("real_home", f"refusing `{' '.join(cmds[0])}`: with NAK_HOME set it would write "
                                        "the real home (its CLI can't be pointed elsewhere)")
    for argv in cmds:
        r = run_argv(argv, env)
        if r.returncode != 0:
            raise CommandError("command_failed", f"`{' '.join(argv)}` failed: {(r.stderr or r.stdout).strip()[:400]}")


def apply_step(s: CmdStep, rec: dict, log):
    _run_all(s.run, s.env)
    log(rec, {"op": "cmd", "path": f"cmd:{s.agent}:{s.kind}:{s.name}", "undo": s.undo, "env": s.env,
              "action": s.action})


def undo_op(op: dict):
    _run_all(op["undo"], op.get("env") or {})

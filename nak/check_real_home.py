"""The phase 1 check on a real machine: python -m nak.check_real_home

  1. git pull, then plan. Refuses unless the plan only creates new links, kit-canary
     among them (no updates, removals or conflicts), so it can't disturb anything already
     there. The default profile's other skills (help) come along and are undone too.
  2. Shows the plan and asks (or --yes), then applies it.
  3. Asks each installed agent for the kit canary check from an empty temp folder and
     proves from its event stream that the skill came from its user-scope folder
     (rules in nak/liveproof.py).
  4. Always runs nak undo, then checks no agent sees the skill any more and the agent
     skills folders match the snapshot taken before apply (names, link targets, contents).

Signing in is optional: agents that aren't installed or signed in (per their `auth`
command in targets.toml) are skipped, and the check passes if every agent it could run
passed and at least one did. --require-all makes a skipped agent a failure.

Writes to the real home (that is the point), but only what nak undo removes again.
Agents keep their own sign-in; Codex runs with a scratch CODEX_HOME so ~/.codex isn't
written. Exit code 0 only if every check passed.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import sys
import tempfile
from pathlib import Path

from nak import liveproof
from nak.core import ops, paths
from nak.core import plan as planmod
from nak.core import status as statusmod

SKILL = "kit-canary"
PROMPT = "run the kit canary check"
MARKER = "KIT-CANARY-OK kit-canary v1"


class Checks:
    def __init__(self):
        self.failures = 0

    def __call__(self, ok: bool, label: str, detail="") -> bool:
        self.failures += not ok
        print(f"{'PASS' if ok else 'FAIL'} {label}" + (f"  [{detail}]" if detail != "" else ""), flush=True)
        return ok

    def note(self, label: str):
        print(f"NOTE {label}", flush=True)


def snapshot(folder: Path) -> dict[str, str]:
    """Names, link targets and file contents under folder (not mtimes or folder sizes, which
    change when an entry is added and removed again)."""
    if not os.path.lexists(folder):
        return {".": "missing"}
    out = {}
    for root, dirs, files in os.walk(folder):
        keep = []
        for n in sorted(dirs + files):
            c = Path(root, n)
            rel = str(c.relative_to(folder))
            if c.is_symlink() or os.path.isjunction(c):
                out[rel] = "link:" + os.readlink(c)
            elif c.is_dir():
                out[rel] = "dir"
                keep.append(n)
            else:
                try:
                    out[rel] = "file:" + hashlib.sha256(c.read_bytes()).hexdigest()
                except OSError as e:
                    out[rel] = f"unreadable:{e.strerror}"
        dirs[:] = [d for d in dirs if d in keep]
    return out


def prove(agent_id: str, folder: Path, cwd: Path, repo: Path, installed: bool, check: Checks, logs: Path):
    env = liveproof.agent_env(dict(os.environ), cwd, repo)
    skill_md = folder / SKILL / "SKILL.md"
    tag = f"{agent_id}-{'on' if installed else 'off'}"
    scratch = None
    try:
        if agent_id == "claude":
            ev = liveproof.claude(PROMPT, cwd, env)
        elif agent_id == "antigravity":
            ev = liveproof.antigravity(PROMPT, cwd, env, skill_md)
        elif agent_id == "codex":
            scratch = liveproof.codex_home(paths.home() / ".codex", Path(tempfile.mkdtemp(prefix="nak-codex-home-")))
            ev = liveproof.codex(PROMPT, cwd, {**env, "CODEX_HOME": str(scratch)}, skill_md, folder)
        else:
            check.note(f"{agent_id}: no live proof written for this agent yet; skipped")
            return False
    except liveproof.AgentMissing as e:
        check(False, f"{agent_id}: can't run", e)
        return False
    finally:
        if scratch:
            shutil.rmtree(scratch, ignore_errors=True)       # holds a copy of the sign-in
    (logs / f"{tag}.jsonl").write_text(ev.raw, encoding="utf-8")
    touched = any(liveproof.mentions_repo(args, repo) for _, args in ev.tool_calls)
    if installed:
        if ev.delivered is not None:
            check(ev.delivered, f"{agent_id}: lists {SKILL} from {folder}")
        check(ev.triggered, f"{agent_id}: loaded {SKILL} from its skill folder",
              "" if ev.triggered else [n for n, _ in ev.tool_calls][:5])
        check(not touched, f"{agent_id}: no tool call touched the repo")
        return check(MARKER in ev.reply, f"{agent_id}: replied with the marker", ev.reply.strip()[:60]) \
            and ev.triggered and not touched
    else:
        if ev.delivered is not None:
            check(not ev.delivered, f"{agent_id} after undo: {SKILL} no longer listed")
        check(not ev.triggered, f"{agent_id} after undo: didn't load {SKILL} from a skill folder")
        if MARKER in ev.reply:
            check(touched, f"{agent_id} after undo: printed the marker only by reading the repo itself")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m nak.check_real_home", description=__doc__.split("\n")[0])
    ap.add_argument("--yes", action="store_true", help="apply without asking")
    ap.add_argument("--no-pull", action="store_true", help="skip git pull")
    ap.add_argument("--logs", type=Path, default=None, help="where to save each agent's event stream")
    ap.add_argument("--require-all", action="store_true",
                    help="fail if any agent in targets.toml isn't installed and signed in")
    args = ap.parse_args(argv)
    check = Checks()
    logs = args.logs or Path(tempfile.mkdtemp(prefix="nak-check-logs-"))
    logs.mkdir(parents=True, exist_ok=True)

    repo = paths.repo_root()
    if not args.no_pull:
        pull = ops.git_pull(repo)
        print(f"git: {pull['note'] or 'up to date'}")

    st, p = ops.make_plan()
    folders = {a.id: a.skills for a in st.agents.values()}
    found = statusmod.all_status(st.agents)
    ready = {a: f for a, f in folders.items() if found[a].signed_in}
    for a, s in found.items():
        if s.signed_in:
            print(f"agent {a}: signed in ({s.detail})")
        elif args.require_all:
            check(False, f"{a}: {s.state}", s.detail)
        else:
            check.note(f"{a}: {s.state}, skipped ({s.detail}). Signing in is optional.")
    if not ready:
        check(False, "at least one agent is installed and signed in", {a: s.state for a, s in found.items()})
        return 1
    # Only new links (the default profile's framework skills, such as help, come along), and
    # kit-canary among them, so nothing already there can be disturbed and undo removes it all.
    only_creates = all(s.action == "create" for s in p.steps) and not p.files
    adds_canary = any(s.name == SKILL for s in p.steps)
    if not check(not p.errors and only_creates and adds_canary,
                 f"plan only adds new links, {SKILL} among them",
                 [f"{s.action} {s.name} {s.path}" for s in p.steps if s.action != "create"]
                 or [e.message for e in p.errors]
                 or (f"{SKILL} isn't in the plan; is it installed already?" if not adds_canary else "")):
        print("Refusing to apply. Fix the above (or `nak undo` an earlier apply) and run again.")
        return 1

    from nak.cli import _plan_text
    print(_plan_text(p, st.repo))
    if not args.yes:
        if not sys.stdin.isatty():
            print("Not applying without confirmation; run again with --yes.")
            return 1
        try:
            answer = input(f"Apply {len(p.changes)} change(s) to the real home? [y/N] ")
        except EOFError:                 # Windows reports the NUL device as a terminal
            answer = ""
        if answer.strip().lower() not in ("y", "yes"):
            print("Cancelled; nothing changed.")
            return 1

    before = {f: snapshot(f) for f in set(folders.values())}
    applied = False
    try:
        ops.apply(p)
        applied = True
        check(True, "nak apply")
        for s in p.steps:
            e = planmod.read_entry(s.path, st.repo)
            check(e.owned and e.kind == s.kind, f"{','.join(s.agents)}: {s.path} is a {e.kind}", s.kind)

        with tempfile.TemporaryDirectory(prefix="nak-check-") as t:
            cwd = Path(t)
            proven = [a for a, folder in ready.items() if prove(a, folder, cwd, st.repo, True, check, logs)]
            check(len(proven) >= 1, "at least one agent loaded the skill", proven)
            ops.undo()
            applied = False
            check(True, "nak undo")
            for s in p.steps:
                check(not os.path.lexists(s.path), f"{s.path} gone after undo")
            for agent_id, folder in ready.items():
                prove(agent_id, folder, cwd, st.repo, False, check, logs)
    finally:
        if applied:
            ops.undo()
            print("Undid the apply after an error.")

    for f, snap in before.items():
        check(snapshot(f) == snap, f"{f} identical to before")
    _, again = ops.make_plan()
    check(len(again.steps) == len(p.steps), "plan after undo is the same as before apply")
    print(f"Logs: {logs}")
    print(f"FAILURES: {check.failures}")
    return 1 if check.failures else 0


if __name__ == "__main__":
    sys.exit(main())

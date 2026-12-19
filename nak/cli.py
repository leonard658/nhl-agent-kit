"""nak command line. argparse -> nak.core.ops; no disk access here.

Every command takes --json. Output contract:
  ok:    {"ok": true,  "command": "<name>", "data": ...}
  error: {"ok": false, "command": "<name>", "error": {"code": "...", "message": "..."}}
Exit codes: 0 ok, 1 error, 2 bad usage (argparse), 3 command not built yet.
"""
import argparse
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path

from nak import __version__
from nak.core.errors import CoreError

EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_NOT_BUILT = 0, 1, 2, 3


class NakError(Exception):
    def __init__(self, code: str, message: str, exit_code: int = EXIT_ERROR):
        super().__init__(message)
        self.code, self.message, self.exit_code = code, message, exit_code


def not_built(args):
    raise NakError("not_built", f"`nak {args.command}` is not built yet", EXIT_NOT_BUILT)


@dataclass
class Result:
    data: object                 # what --json prints
    text: str | None = None      # what a person sees
    code: int = 0                # exit code (nak run passes on the agent's)


# ---------------------------------------------------------------- text helpers

def _tilde(p) -> str:
    from nak.core import paths
    p, home = Path(p), paths.home()
    try:
        return "~/" + p.relative_to(home).as_posix()
    except ValueError:
        return str(p)


def _problems_text(problems) -> None:
    for pr in problems:
        level = pr["level"] if isinstance(pr, dict) else pr.level
        message = pr["message"] if isinstance(pr, dict) else pr.message
        print(f"{level}: {message}", file=sys.stderr)


SYMBOL = {"create": "+", "update": "~", "remove": "-", "conflict": "!"}
FILE_SYMBOL = {"create": "+", "update": "~", "delete": "-"}


def _plan_text(p, repo: Path) -> str:
    out = [f"Plan (link mode: {p.mode})"]
    for s in p.steps:
        who = ",".join(s.agents) or "dropped agent"
        line = f"  {SYMBOL[s.action]} {s.action:<8} {s.name:<24} {_tilde(s.path)}"
        if s.source and s.action != "conflict":
            line += f" -> {s.source.relative_to(repo).as_posix()}"
        line += f"  [{who}]"
        if s.kind and s.kind != p.mode:
            line += f"  ({s.kind})"
        if s.reason:
            line += f"  ({s.reason})"
        out.append(line)
    if not p.steps and not [f for f in p.files if f.kind != "nak"] and not p.file_conflicts and not p.commands \
            and not p.cmd_conflicts:
        out.append("  nothing to change")
    shown = [f for f in p.files if f.kind != "nak"]
    if shown:
        out.append("Agents' files (take effect in new sessions):")
    for f in shown:
        who = ",".join(f.agents)
        out.append(f"  {FILE_SYMBOL[f.action]} {f.action:<8} {_tilde(f.path)}  [{who}]")
        out += [f"      {line}" for line in f.summary]
    for c in p.file_conflicts:
        out.append(f"  ! conflict {_tilde(c.path)}  [{','.join(c.agents)}]  {c.message}")
    if p.commands:
        out.append("Through the agents' own CLIs:")
    for c in p.commands:
        out.append(f"  {FILE_SYMBOL.get({'add': 'create', 'remove': 'delete', 'replace': 'update'}[c.action])} "
                   f"{c.action:<8} {c.kind} {c.name}  [{c.agent}]")
        out += [f"      $ {' '.join(a if len(a) < 120 else a[:117] + '...' for a in argv)}" for argv in c.run]
        out += [f"      {line}" for line in c.summary if line.startswith("note:")]
    for c in p.cmd_conflicts:
        out.append(f"  ! conflict {c.kind} {c.name}  [{c.agent}]  {c.message}")
    for folder, names in p.orphans:
        out.append(f"  note: {_tilde(folder)} is no longer read by any agent but still has "
                   f"{', '.join(names)}; nak sync --prune removes them")
    out.append(f"{p.count} to change, {len(p.conflicts) + len(p.file_conflicts) + len(p.cmd_conflicts)} conflict(s) skipped, "
               f"{len(p.unchanged)} already correct")
    return "\n".join(out)


def _confirm(args, n: int, question: str | None = None) -> bool:
    if getattr(args, "yes", False):
        return True
    if args.json or not sys.stdin.isatty():
        raise NakError("needs_yes", "not going ahead without confirmation; review the output above, then add --yes")
    try:
        answer = input(f"{question or f'Apply {n} change(s)?'} [y/N] ")
    except EOFError:                     # Windows reports the NUL device as a terminal
        answer = ""
    return answer.strip().lower() in ("y", "yes")


# ---------------------------------------------------------------- commands

def cmd_list(args):
    from nak.core import ops
    which = next((w for w in ("enabled", "library", "builtin", "deprecated") if getattr(args, w)), None)
    if which == "builtin":
        d = ops.builtins()
        if not args.json:
            _problems_text(d["problems"])
        rows = [(r["agent"], r["skill"], r["setting"], r["status"]) for r in d["builtins"]]
        heads = ("AGENT", "BUILT-IN", "SETTING", "STATUS")
        w = [max([len(h)] + [len(r[i]) for r in rows]) for i, h in enumerate(heads)]
        fmt = "  ".join(f"{{:<{x}}}" for x in w)
        lines = [fmt.format(*heads).rstrip()] + [fmt.format(*r).rstrip() for r in rows] if rows else \
            ["no built-in skill settings (builtins.toml)"]
        if d["unsupported"]:
            lines.append(f"no control for built-in skills: {', '.join(d['unsupported'])}")
        if any(r["status"] != "applied" for r in d["builtins"]):
            lines.append("pending ones take effect after nak apply, in new sessions")
        return Result(d, "\n".join(lines))
    if which == "builtin" and args.group:
        raise NakError("bad_usage", "--group is for skills, not built-ins", EXIT_USAGE)
    d = ops.list_skills(which, args.group)
    if not args.json:
        _problems_text(d["problems"])
    if which == "library":
        # what the help skill reads: one line per skill; [group] if it's in one;
        # agent-only skills say which agent
        def line(r):
            group = f" [{r['group']}]" if r.get("group") else ""
            only = f" ({r['agent']} only)" if r["agent"] else ""
            return f"{r['name']}{group}{only}: {r['description']}"
        text = "\n".join(line(r) for r in d["skills"]) or "(no library skills)"
    elif which == "deprecated":
        rows = [(r["name"], (r.get("deprecated") or {}).get("date") or "-",
                 (r.get("deprecated") or {}).get("replaced_by") or "-",
                 (r.get("deprecated") or {}).get("reason") or "-") for r in d["skills"]]
        heads = ("SKILL", "RETIRED", "REPLACED BY", "REASON")
        w = [max([len(h)] + [len(r[i]) for r in rows]) for i, h in enumerate(heads)]
        fmt = "  ".join(f"{{:<{x}}}" for x in w)
        text = "\n".join([fmt.format(*heads).rstrip()] + [fmt.format(*r).rstrip() for r in rows]) \
            if rows else "(no deprecated skills)"
    else:
        rows = [(r["name"], r.get("group") or "-", r["status"],
                 ",".join(r["active_for"]) if r["active_for"] else (f"{r['agent']} only" if r["agent"] else "-"),
                 r["path"]) for r in d["skills"]]
        heads = ("SKILL", "GROUP", "STATUS", "AGENTS", "PATH")
        if not any(r.get("group") for r in d["skills"]):        # no categories: no GROUP column
            rows, heads = [r[:1] + r[2:] for r in rows], heads[:1] + heads[2:]
        w =[max([len(h)] + [len(r[i]) for r in rows]) for i, h in enumerate(heads)]
        fmt = "  ".join(f"{{:<{x}}}" for x in w)
        text = "\n".join([f"profile: {d['profile']}", fmt.format(*heads).rstrip()]
                         + [fmt.format(*r).rstrip() for r in rows])
        if d.get("project"):
            text += f"\n[project] {d['project_root']} (the project's own; nak never changes them):"
            text += "".join(f"\n  {i['name']:<24} {','.join(i['agents']):<20} {i['path']}" for i in d["project"])
    return Result(d, text)


def cmd_agents(args):
    from nak.core import ops
    d = ops.agents()
    if not args.json:
        _problems_text(d["problems"])
    rows = [(r["id"], r["state"], f"{r['linked']}/{r['active']}", _tilde(r["skills_folder"]), r["detail"])
            for r in d["agents"]]
    heads = ("AGENT", "STATUS", "LINKED", "SKILLS FOLDER", "DETAIL")
    w = [max([len(h)] + [len(r[i]) for r in rows]) for i, h in enumerate(heads)]
    fmt = "  ".join(f"{{:<{x}}}" for x in w)
    lines = [fmt.format(*heads).rstrip()] + [fmt.format(*r).rstrip() for r in rows]
    if any(r["state"] != "signed in" for r in d["agents"]):
        lines.append("Signing in is optional; skills are linked for every agent either way.")
    return Result(d, "\n".join(lines))


def cmd_show(args):
    from nak.core import ops
    d = ops.show(args.skill)
    if d["deprecated"] and not args.json:
        print(f"note: {d['name']} is deprecated", file=sys.stderr)
    return Result(d, d["text"].rstrip("\n"))


def cmd_guide(args):
    from nak.core import bundled
    d = bundled.guide(args.skill, args.topic)
    if args.skill is None:
        lines = []
        for g in d["skills"]:
            lines.append(f"{g['name']}: {g['description']}")
            if g["topics"]:
                lines.append(f"  topics: {', '.join(g['topics'])}  (nak guide {g['name']} <topic>)")
        return Result(d, "\n".join(lines) or "(nak ships no guides)")
    return Result(d, d["text"].rstrip("\n"))


def _mode(args):
    return getattr(args, "mode", None) or "auto"


def _state_errors(p, verb):
    return NakError("state_errors", f"{verb} until these are fixed: " + "; ".join(e.message for e in p.errors))


def cmd_plan(args):
    from nak.core import ops
    st, p = ops.make_plan(_mode(args), getattr(args, "prune", False))
    if not args.json:
        _problems_text(st.warnings + p.warnings)
    if p.errors:
        if not args.json:
            print(_plan_text(p, st.repo))
        raise _state_errors(p, "apply will refuse")
    return Result(p.to_dict(), _plan_text(p, st.repo))


def _apply_flow(args, prefix: list[str], extra: dict):
    from nak.core import ops
    st, p = ops.make_plan(_mode(args), getattr(args, "prune", False))
    text = "\n".join(prefix + [_plan_text(p, st.repo)])
    if not args.json:
        _problems_text(st.warnings + p.warnings)
    if p.errors:
        if not args.json:
            print(text)
        raise _state_errors(p, "not applying")
    if p.empty:
        return Result({**extra, "plan": p.to_dict(), "applied": False}, text)
    if not args.json:
        print(text)                     # always show the plan before asking
    if not _confirm(args, p.count):
        return Result({**extra, "plan": p.to_dict(), "applied": False}, "Cancelled; nothing changed.")
    rec = ops.apply(p)
    return Result({**extra, "plan": p.to_dict(), "applied": True, "journal": rec},
                  f"Applied {p.count} change(s). nak undo reverts them.")


def cmd_apply(args):
    return _apply_flow(args, [], {})


def cmd_sync(args):
    from nak.core import ops, paths
    pull = ops.git_pull(paths.repo_root())
    return _apply_flow(args, [pull["note"] or "git pull: up to date"], {"pull": pull})


def cmd_undo(args):
    from nak.core import ops
    rec = ops.undo()
    n = len([s for s in rec["steps"] if s["op"] != "mkdir" and s.get("kind") != "nak"])
    return Result(rec, f"Undid the apply from {rec['id']} ({n} change(s) reverted).")


def _toggle(args, on: bool):
    from nak.core import ops
    given = [k for k in ("skill", "hook", "mcp") if getattr(args, k, None)]
    if len(given) != 1:
        raise NakError("bad_usage", "name one skill, or one --hook or --mcp", EXIT_USAGE)
    if given[0] != "skill":
        if args.agent:
            raise NakError("bad_usage", f"--agent is for skills; a {given[0]}'s agents are set in its yaml entry", EXIT_USAGE)
        kind = given[0]
        name = getattr(args, kind)
        d = ops.set_entry_enabled(kind, name, on)
        word = "on" if on else "off"
        if d["changed"]:
            text = f"{kind} {name} is now {word} in {d['file']}. Run nak plan, then nak apply, and commit {d['file']}."
        else:
            text = f"{kind} {name} was already {word}; nothing to change."
        return Result(d, text)
    d = ops.set_enabled(args.skill, on, args.agent)
    where = f" for {args.agent}" if args.agent else ""
    word = "on" if on else "off"
    if d["changed"]:
        text = f"{args.skill} is now {word}{where}. Run nak plan, then nak apply."
    else:
        text = f"{args.skill} was already {word}{where}; nothing to change."
    return Result(d, text)


def cmd_profile(args):
    from nak.core import ops
    if args.name is None:
        d = ops.profiles()
        if not args.json:
            _problems_text(d["problems"])
        lines = [f"{'*' if r['current'] else ' '} {r['name']:<16} {', '.join(r['skills']) or '(empty)'}"
                 for r in d["profiles"]] or ["(no profiles in profiles/)"]
        return Result(d, "\n".join(lines + ["* = this machine's profile. nak profile <name> switches."]))
    d = ops.set_profile(args.name)
    st, p = ops.make_plan()
    d["plan"] = p.to_dict()
    if not d["changed"]:
        head = f"Profile is already {args.name}; nothing to change."
    else:
        head = f"Profile is now {args.name} (was {d['previous']})."
    tail = ""
    if not p.empty:
        tail = "Run nak apply to apply it."
        if d["changed"]:
            tail += (f" nak undo reverts links, not this choice; nak profile {d['previous']} switches back.")
    return Result(d, "\n".join(x for x in (head, _plan_text(p, st.repo), tail) if x))


def _session_text(d) -> str:
    parts = [f"+{n}" for n in d["add"]] + [f"-{n}" for n in d["remove"]]
    who = (f"{d['base_profile']} --with {','.join(d['with']) or '-'} --without {','.join(d['without']) or '-'}"
           if d.get("profile") == "custom" else f"profile {d['profile']}")
    return (f"{d['agent']} with {who}: "
            + (" ".join(parts) if parts else "same skills as every session"))


def _names(values) -> list[str]:
    """--with a,b --with c -> [a, b, c]"""
    return [n.strip() for v in (values or []) for n in v.split(",") if n.strip()]


def cmd_run(args):
    import shlex
    from nak.core import ops
    extra = args.agent_args             # argparse already dropped the first --; a second one is the agent's
    sets = {"with_": _names(args.with_), "without": _names(args.without)}
    if not args.dry_run and not args.json:
        d = ops.run(args.agent, args.profile, extra, dry_run=True, **sets)   # check first, say what happens
        for w in d["warnings"]:
            print(f"warning: {w}", file=sys.stderr)
        print(f"nak run: {_session_text(d)}", file=sys.stderr)
    d = ops.run(args.agent, args.profile, extra, dry_run=args.dry_run, **sets)
    if args.dry_run:
        if not args.json:
            for w in d["warnings"]:
                print(f"warning: {w}", file=sys.stderr)
        return Result(d, "\n".join([_session_text(d), shlex.join(d["command"])]))
    return Result(d, None, d["exit_code"])


def cmd_author(args):
    import shlex
    from nak.core import ops
    kw = dict(topic=args.topic, name=args.name, agent=args.agent, brief=args.brief)
    d = ops.author(**kw, dry_run=True)
    how = (f"with the {d['skill']} skill for this session" if d["skill_loaded"]
           else f"which reads the {d['skill']} guide with nak guide (it can't add a skill for one session)")
    if args.dry_run:
        return Result(d, "\n".join([f"{args.agent} in {d['cwd']}, {how}", shlex.join(d["command"])]))
    if not args.json:
        for w in d["warnings"]:
            print(f"warning: {w}", file=sys.stderr)
        print(f"nak author: starting {args.agent} in {d['cwd']}, {how}", file=sys.stderr)
    d = ops.author(**kw)
    return Result(d, None, d["exit_code"])


def cmd_enable(args):
    return _toggle(args, True)


def cmd_disable(args):
    return _toggle(args, False)


def audit_text(reports) -> str:
    out = []
    for r in reports:
        out.append(f"audit {r['skill']} ({r['path']})")
        for f in r["findings"]:
            where = f"{f['file']}:{f['line']}" if f["line"] else f["file"]
            line = f"  {f['level'].upper():<8} {f['code']:<15} {where}  {f['message']}"
            if f["text"]:
                line += "\n" + " " * 27 + f["text"]
            out.append(line.rstrip())
        c = r["counts"]
        out.append(f"  {c['block']} block, {c['confirm']} to confirm, {c['info']} info"
                   + ("  -> BLOCKED" if r["blocked"] else ""))
    return "\n".join(out) or "nothing to audit"


def cmd_audit(args):
    from nak.core import ops
    d = ops.audit(args.skill, vendor_all=args.vendor)
    return Result(d, audit_text(d["reports"]), EXIT_ERROR if d["blocked"] else EXIT_OK)


def test_text(d) -> str:
    out = [f"nak test {d['skill']}"]
    for a, s in d["agents"].items():
        if s["status"] != "ran":
            out.append(f"  {a}: skipped ({s['detail']})")
    for c in d["cases"]:
        mark = {"passed": "PASS", "failed": "FAIL", "skipped": "SKIP"}[c["status"]]
        prompt = c["prompt"] if len(c["prompt"]) <= 50 else c["prompt"][:47] + "..."
        out.append(f"  {mark}  {c['agent']:<12} {c['kind']:<19} {prompt!r}  {c['detail']}")
    if d["passed"] is None:
        out.append("no tests ran (no agent installed and signed in)")
    else:
        out.append(f"{d['ran'] - d['failed']}/{d['ran']} passed" + (f"; event streams in {d['logs']}" if d["logs"] else ""))
    return "\n".join(out)


def cmd_test(args):
    from nak.core import ops
    d = ops.test_skill(args.skill, args.agent)
    return Result(d, test_text(d), EXIT_ERROR if d["passed"] is False else EXIT_OK)


def _candidate_text(c) -> str:
    d = c.to_dict()
    e = d["entry"]
    out = [f"{d['kind']} {d['skill']}: {e['source']} {e['path']} at {e['ref'][:12]} -> {d['dest']}"]
    if d["kind"] == "patch":
        out = [f"patch {d['skill']}: {d['patch']} {'written' if d['patch_text'] else 'removed'}; "
               f"{d['dest']} becomes upstream ({e['ref'][:12]}) plus the patch"]
        out += ["", "--- change to vendor/ (what agents will see)"] + (d["diff"] or ["(no changes)"])
        out += ["", "--- audit"] + audit_text([{"skill": d["skill"], "path": d["dest"], "findings": d["findings"],
                                                "counts": d["counts"], "blocked": d["blocked"]}]).splitlines()[1:]
        return "\n".join(out)
    if d["old"]:
        out[0] += f" (now {d['old']['ref'][:12]})"
    if e.get("agents"):
        out.append(f"only for: {', '.join(e['agents'])}")
    out += ["", "--- diff"] + (d["diff"] or ["(no changes)"])
    out += ["", "--- audit"] + audit_text([{"skill": d["skill"], "path": d["dest"], "findings": d["findings"],
                                            "counts": d["counts"], "blocked": d["blocked"]}]).splitlines()[1:]
    if d["tests"] is not None:
        out += ["", "--- tests (the new version, in the real agents)"]
        if "note" in d["tests"]:
            out.append(d["tests"]["note"])
        else:
            out += test_text({**d["tests"], "skill": d["skill"]}).splitlines()[1:]
    return "\n".join(out)


def _vendor_flow(args, c):
    from nak.core import ops
    try:
        if c.note == "up to date":
            return Result({"candidate": c.to_dict(), "taken": False}, f"{c.name} is up to date ({c.entry.ref[:12]}).")
        text = _candidate_text(c)
        if not args.json:
            print(text)
        if c.blocked:
            raise NakError("audit_blocked", "the audit blocked this; nothing changed")
        if c.tests and c.tests.get("passed") is False and not getattr(args, "force", False):
            raise NakError("tests_failed", "the new version failed nak test; nothing changed (--force takes it anyway)")
        if not _confirm(args, 1, f"Take {c.name} into vendor/ and commit?"):
            return Result({"candidate": c.to_dict(), "taken": False}, "Cancelled; nothing changed.")
        r = ops.vendor_take(c, force=getattr(args, "force", False))
        hint = f"Not enabled; nak enable {c.name} turns it on." if c.kind == "add" else "nak apply relinks or recopies it."
        return Result({"candidate": c.to_dict(), "taken": True, **r},
                      f"{r['dest']} written, skills.lock updated; {r['commit_note']}. {hint}")
    finally:
        c.discard()


def cmd_add(args):
    from nak.core import ops
    agents = _names(args.agents) or None
    return _vendor_flow(args, ops.add_check(args.source, args.skill, args.ref, agents, args.owner))


def cmd_update(args):
    from nak.core import ops
    return _vendor_flow(args, ops.update_check(args.skill, args.ref))


def cmd_patch(args):
    from nak.core import ops
    if args.discard:
        d = ops.patch_discard(args.skill)
        return Result(d, f"Discarded the copy at {d['discarded']}; nothing in the repo changed.")
    if not (args.save or args.remove):
        d = ops.patch_start(args.skill)
        lines = [f"Edit {args.skill} here: {d['path']}"]
        if d["patch"]:
            lines.append(f"It already includes {d['patch']}; your edits add to it.")
        if d["note"]:
            lines.append(f"note: {d['note']}")
        lines.append(f"Then nak patch {args.skill} --save (shows the diff and audit first), or --discard.")
        return Result(d, "\n".join(lines))
    c = ops.patch_check(args.skill, remove=args.remove)
    try:
        if c.note == "no changes":
            return Result({"candidate": c.to_dict(), "taken": False}, f"No changes to {args.skill}; nothing to save.")
        if not args.json:
            print(_candidate_text(c))
        if c.blocked:
            raise NakError("audit_blocked", "the audit blocked this; nothing changed")
        what = f"Save {c.patch_rel} and commit?" if c.patch_bytes else f"Remove the patch from {args.skill} and commit?"
        if not _confirm(args, 1, what):
            return Result({"candidate": c.to_dict(), "taken": False}, "Cancelled; nothing changed.")
        r = ops.vendor_take(c)
        return Result({"candidate": c.to_dict(), "taken": True, **r},
                      f"{r['dest']} and skills.lock updated; {r['commit_note']}. nak apply recopies it where it's copied.")
    finally:
        c.discard()


def cmd_fork(args):
    from nak.core import ops
    d = ops.fork_check(args.skill, args.group)
    public = {k: v for k, v in d.items() if k not in ("lock_text", "vendor_hash")}
    if not args.json:
        lines = [f"fork {d['skill']}: {d['from']} -> {d['to']} (from {d['source']} at {d['ref'][:12]})",
                 "Its skills.lock entry goes; nak update and nak outdated stop tracking it. The name stays."]
        lines += [f"note: {n}" for n in d["notes"]]
        lines += ["", "--- audit"] + audit_text([{"skill": d["skill"], "path": d["from"], "findings": d["findings"],
                                                  "counts": d["counts"], "blocked": d["blocked"]}]).splitlines()[1:]
        print("\n".join(lines))
    if d["blocked"]:
        raise NakError("audit_blocked", "the audit blocked this; nothing changed")
    if not _confirm(args, 1, f"Move {d['skill']} to {d['to']} and commit?"):
        return Result({**public, "forked": False}, "Cancelled; nothing changed.")
    r = ops.fork(d)
    return Result({**public, "forked": True, **r},
                  f"{r['to']} is yours now; {r['commit_note']}. nak apply relinks it.")


def cmd_new(args):
    from nak.core import ops
    if args.kind == "skill":
        d = ops.new_skill(args.name, args.agent, args.description, args.group)
        steps = ["fill in SKILL.md (start with the description) and tests.yaml",
                 f"nak test {d['name']}", f"nak enable {d['name']}, or leave it in the library for help",
                 "nak plan, then nak apply", "commit it"]
        text = [f"created {d['path']}/ (SKILL.md, tests.yaml)"] + [f"  {i}. {t}" for i, t in enumerate(steps, 1)]
        return Result(d, "\n".join(text))
    if args.kind == "hook":
        match = {}
        for m in args.match or []:
            agent, sep, matcher = m.partition("=")
            if not sep or not agent or not matcher:
                raise NakError("bad_usage", f"--match is agent=Matcher, e.g. antigravity=run_command (got '{m}')", EXIT_USAGE)
            match[agent] = matcher
        d = ops.new_hook(args.name, args.event, args.lang, match or None, _csv(args.agents), args.timeout, args.about)
        steps = [f"write the check in {d['script']}",
                 f"try it: nak hook {d['name']} --agent claude --event {d['event']} --sample",
                 f"turn it on: nak enable --hook {d['name']}", "nak plan, then nak apply", "commit both files"]
        report = {"skill": d["name"], "path": d["script"], "findings": d["findings"], "counts": d["counts"],
                  "blocked": d["counts"]["block"] > 0}
        text = [f"created {d['script']} and its hooks.yaml entry (off)"] + \
               [f"  {i}. {t}" for i, t in enumerate(steps, 1)] + ["", audit_text([report])]
        return Result(d, "\n".join(text))
    if args.kind == "mcp":
        d = ops.new_mcp(args.name, url=args.url, command=args.server_command, args=args.arg, script=args.script,
                        token_env=args.token_env, env_vars=args.env_var, tools=_csv(args.tools),
                        approve=args.approve, agents=_csv(args.agents), about=args.about)
        steps = ["nak plan shows where it goes in each agent; then nak apply",
                 "sign in where the server needs it (nak doctor lists them)", "commit mcp.yaml",
                 f"to turn it off: nak disable --mcp {d['name']}"]
        return Result(d, "\n".join([f"added {d['name']} to mcp.yaml"] + [f"  {i}. {t}" for i, t in enumerate(steps, 1)]))
    raise NakError("bad_usage", f"unknown kind '{args.kind}'", EXIT_USAGE)


def _csv(values) -> list[str] | None:
    out = [x.strip() for v in values or [] for x in v.split(",") if x.strip()]
    return out or None


def cmd_outdated(args):
    from nak.core import ops
    d = ops.outdated()
    rows = [(r["skill"], r["status"], r["ref"][:12], (r["latest"] or "-")[:12], r["detail"]) for r in d["skills"]]
    if not rows:
        return Result(d, "no downloaded skills (skills.lock is empty)")
    heads = ("SKILL", "STATUS", "PINNED", "UPSTREAM", "DETAIL")
    w = [max([len(h)] + [len(r[i]) for r in rows]) for i, h in enumerate(heads)]
    fmt = "  ".join(f"{{:<{x}}}" for x in w)
    lines = [fmt.format(*heads).rstrip()] + [fmt.format(*r).rstrip() for r in rows]
    if any(r["status"] == "behind" for r in d["skills"]):
        lines.append("nak update <skill> shows the diff, audit and tests before taking a new version.")
    return Result(d, "\n".join(lines))


def cmd_deprecate(args):
    from nak.core import ops
    if (args.skill is None) == (args.agent is None):
        raise NakError("usage", "name a skill, or --agent <name>", EXIT_USAGE)
    if args.agent:
        d = ops.deprecate_agent(args.agent, args.reason)
        return Result(d, f"Retired {args.agent}: its section left targets.toml (kept in {d['to']}/DEPRECATED.md)"
                         f"{'; agents/' + args.agent + '/ moved there' if d['moved'] else ''}. "
                         "nak sync --prune removes its links. Commit the change.")
    d = ops.deprecate(args.skill, args.reason or "", args.replaced_by)
    prof = ", ".join(f"{p} ({how})" for p, how in sorted(d["profiles"].items())) or "none"
    return Result(d, f"Moved {d['from']} to {d['to']}. Profiles changed: {prof}. "
                     "nak apply unlinks it. Commit the change.")


def cmd_restore(args):
    from nak.core import ops
    if (args.skill is None) == (args.agent is None):
        raise NakError("usage", "name a skill, or --agent <name>", EXIT_USAGE)
    if args.agent:
        d = ops.restore_agent(args.agent)
        return Result(d, f"{args.agent} is back in targets.toml. nak plan shows what it links.")
    d = ops.restore(args.skill)
    back = f" and back in {', '.join(d['profiles'])}" if d["profiles"] else ""
    return Result(d, f"{args.skill} is back at {d['to']}{back}. nak apply relinks it. Commit the change.")


def cmd_hook(args):
    """What every agent's hook config calls. Never raises: a broken hook must not break the agent."""
    from nak.core import hooks, paths, state
    if getattr(args, "sample", False):
        from nak.core import ops
        stdin_text = ops.sample_hook_input(args.agent, args.event)
        print(f"nak hook {args.name}: sample input {stdin_text}", file=sys.stderr)
    else:
        stdin_text = sys.stdin.read() if not sys.stdin.isatty() else ""
    repo = paths.repo_root()
    try:
        cfg = state.load_agents(repo).get(args.agent)
        style = (cfg.config.get("hook_block") if cfg else None) or "exit2"
        code, out, err = hooks.run(args.name, args.agent, args.event, stdin_text, repo, style)
    except Exception as e:                                   # fail open
        code, out, err = 0, ("{}" if args.agent == "antigravity" else ""), f"nak hook {args.name}: {e}; allowed"
    if out:
        sys.stdout.write(out + ("" if out.endswith("\n") else "\n"))
    if err:
        sys.stderr.write(err if err.endswith("\n") else err + "\n")
    raise SystemExit(code)


def cmd_doctor(args):
    from nak.core import ops
    mode = "quick" if args.quick else ("ci" if args.ci else "full")
    d = ops.doctor(mode)
    mark = {"ok": "ok  ", "warn": "WARN", "error": "FAIL"}
    lines = [f"{mark[c['level']]}  {c['name']:<7} {c['message']}" for c in d["checks"]]
    lines.append(f"{d['errors']} error(s), {d['warnings']} warning(s)")
    return Result(d, "\n".join(lines), EXIT_OK if d["ok"] else EXIT_ERROR)


TUI_VERSION = "8.2.8"            # the Textual version the TUI is tested with (pyproject's nak[tui])


def cmd_tui(args):
    if args.json:
        raise NakError("tui_json", "the TUI has no --json output; use the other commands", EXIT_USAGE)
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise NakError("no_terminal", "the TUI needs a terminal; use the other commands in scripts", EXIT_ERROR)
    try:
        from nak.tui.app import main as tui_main
    except ImportError:
        raise NakError("tui_missing", "the TUI needs Textual: pip install -e '.[tui]' in the nak repo "
                                      f"(textual=={TUI_VERSION})", EXIT_ERROR) from None
    tui_main()
    return None


BUILT = {"tui": cmd_tui, "agents": cmd_agents, "list": cmd_list, "show": cmd_show, "guide": cmd_guide, "plan": cmd_plan, "apply": cmd_apply, "sync": cmd_sync,
         "undo": cmd_undo, "enable": cmd_enable, "disable": cmd_disable, "profile": cmd_profile,
         "run": cmd_run, "audit": cmd_audit, "test": cmd_test, "add": cmd_add, "update": cmd_update,
         "patch": cmd_patch, "fork": cmd_fork, "new": cmd_new, "author": cmd_author,
         "outdated": cmd_outdated, "deprecate": cmd_deprecate, "restore": cmd_restore, "hook": cmd_hook,
         "doctor": cmd_doctor}


# ---------------------------------------------------------------- parser

def _plan_args(p, prune_help):
    p.add_argument("--mode", choices=("auto", "symlink", "junction", "copy"),
                   help="how skills are linked (default auto: symlink, else junction, else copy)")
    p.add_argument("--prune", action="store_true", help=prune_help)


def _yes(p):
    p.add_argument("--yes", "-y", action="store_true", help="apply without asking")


def _toggle_args(p):
    p.add_argument("skill", nargs="?", help="a skill, or a group ending in / (frontend/: every skill in it)")
    p.add_argument("--agent", help="only this agent (skills)")
    p.add_argument("--hook", metavar="NAME", help="a hooks.yaml entry instead of a skill")
    p.add_argument("--mcp", metavar="NAME", help="an mcp.yaml server instead of a skill")


def _new_args(p):
    kinds = p.add_subparsers(dest="kind", required=True, metavar="KIND")
    sk = kinds.add_parser("skill", help="core/<name>/ (or agents/<agent>/<name>/) with SKILL.md and tests.yaml",
                          parents=[common_options(True)])
    sk.add_argument("name")
    sk.add_argument("--agent", help="a skill only this agent can use (name needs its prefix, e.g. cc-)")
    sk.add_argument("--description", help="one line: what it does, then when to use it")
    sk.add_argument("--group", help="a category folder to put it in, e.g. frontend or frontend/react")
    from nak.core.hooks import EVENTS
    hk = kinds.add_parser("hook", help="hooks/<name>.py|.sh from a template and a hooks.yaml entry (off)",
                          parents=[common_options(True)])
    hk.add_argument("name")
    hk.add_argument("--event", required=True, choices=EVENTS)
    hk.add_argument("--lang", choices=("py", "sh"), default="py", help="py runs with nak's Python, sh with bash")
    hk.add_argument("--match", action="append", metavar="AGENT=MATCHER", help="the agent's own matcher instead of the event's")
    hk.add_argument("--agents", action="append", metavar="AGENTS", help="only these agents (comma-separated)")
    hk.add_argument("--timeout", type=int, metavar="SECONDS")
    hk.add_argument("--about", help="one line for the script's header: what it enforces")
    mc = kinds.add_parser("mcp", help="a new mcp.yaml entry", parents=[common_options(True)])
    mc.add_argument("name")
    how = mc.add_mutually_exclusive_group(required=True)
    how.add_argument("--url", help="a remote (HTTP) server")
    how.add_argument("--command", dest="server_command", help="a local server started with this command")
    how.add_argument("--script", help="a server script in mcp/, run with nak's Python")
    mc.add_argument("--arg", action="append", metavar="ARG", help="an argument for --command or --script (repeat)")
    mc.add_argument("--token-env", metavar="VAR", help="the env var NAME holding a bearer token (--url only)")
    mc.add_argument("--env-var", action="append", metavar="VAR", help="an env var NAME passed through (repeat)")
    mc.add_argument("--tools", action="append", metavar="TOOLS", help="only these tools, where the agent can (comma-separated)")
    mc.add_argument("--approve", action="store_true", help="its tools run without asking, where the agent allows")
    mc.add_argument("--agents", action="append", metavar="AGENTS", help="only these agents (comma-separated)")
    mc.add_argument("--about", help="a comment for its mcp.yaml line")


PRUNE_HELP = "also remove links left in folders of agents dropped from targets.toml"

# name -> (help, function that adds its arguments). Matches README "CLI reference".
COMMANDS = {
    "tui":       ("Open the TUI (also what bare `nak` does)", lambda p: None),
    "sync":      ("git pull, plan, apply", lambda p: (_plan_args(p, PRUNE_HELP), _yes(p))),
    "plan":      ("Show pending changes", lambda p: _plan_args(p, "include links left for dropped agents")),
    "apply":     ("Apply pending changes", lambda p: (_plan_args(p, PRUNE_HELP), _yes(p))),
    "undo":      ("Revert the last apply", lambda p: None),
    "list":      ("Everything with source, scope and status", lambda p: (
                    g := p.add_mutually_exclusive_group(),
                    [g.add_argument(f"--{f}", action="store_true") for f in ("enabled", "library", "builtin", "deprecated")],
                    p.add_argument("--group", help="only skills in this group and the groups below it"))),
    "show":      ("Print a skill's SKILL.md", lambda p: p.add_argument("skill")),
    "guide":     ("Print a skill nak ships (nak/skills/), or one of its topics", lambda p: (
                    p.add_argument("skill", nargs="?", help="nak-author or skill-scout; none lists them"),
                    p.add_argument("topic", nargs="?", help="one of the skill's references, e.g. hook"))),
    "agents":    ("Agents: installed, signed in, skills linked", lambda p: None),
    "enable":    ("Add a skill to the active set (or turn on a --hook / --mcp)", lambda p: _toggle_args(p)),
    "disable":   ("Remove a skill from the active set (or turn off a --hook / --mcp)", lambda p: _toggle_args(p)),
    "profile":   ("Show profiles, or switch this machine's active set", lambda p: p.add_argument("name", nargs="?")),
    "run":       ("Launch an agent with a profile for one session", lambda p: (
                    p.add_argument("agent"),
                    p.add_argument("--profile", help="default: this machine's profile"),
                    p.add_argument("--with", dest="with_", action="append", metavar="SKILLS",
                                   help="also give the session these skills (comma-separated)"),
                    p.add_argument("--without", action="append", metavar="SKILLS",
                                   help="leave these skills out of the session (comma-separated)"),
                    p.add_argument("--dry-run", action="store_true", help="show the command; start nothing, write nothing"),
                    p.add_argument("agent_args", nargs="*", metavar="-- ARGS", help="passed to the agent after --"))),
    "add":       ("Vendor a downloaded skill", lambda p: (
                    p.add_argument("source", metavar="repo", help="github.com/owner/repo, owner/repo, a git URL or a local git folder"),
                    p.add_argument("--skill", required=True, metavar="PATH", help="the skill's folder inside the repo"),
                    p.add_argument("--ref", help="branch, tag or commit (default: the default branch)"),
                    p.add_argument("--agents", action="append", metavar="AGENTS", help="only for these agents (comma-separated)"),
                    p.add_argument("--owner", help="vendor/<owner>/ folder (default: from the source)"), _yes(p))),
    "outdated":  ("Vendor skills with upstream changes", lambda p: None),
    "update":    ("Diff + audit + test, then apply", lambda p: (
                    p.add_argument("skill"), p.add_argument("--ref", help="take this branch, tag or commit"),
                    p.add_argument("--force", action="store_true", help="take it even if nak test fails"), _yes(p))),
    "patch":     ("Edit a vendor skill as a patch", lambda p: (
                    p.add_argument("skill"),
                    g := p.add_mutually_exclusive_group(),
                    g.add_argument("--save", action="store_true", help="turn the edited copy into the patch and commit"),
                    g.add_argument("--discard", action="store_true", help="throw the edited copy away"),
                    g.add_argument("--remove", action="store_true", help="drop the patch: back to upstream's files"),
                    _yes(p))),
    "fork":      ("Move a vendor skill into core/ to make it your own", lambda p: (
                    p.add_argument("skill"), _yes(p),
                    p.add_argument("--group", help="a category folder to put it in, e.g. frontend"))),
    "new":       ("Scaffold a new skill", lambda p: _new_args(p)),
    "author":    ("Write a skill, hook or MCP server (or find, patch, fork one) with an agent", lambda p: (
                    p.add_argument("topic", choices=("skill", "hook", "mcp", "find", "patch", "fork")),
                    p.add_argument("name", nargs="?", help="the new thing's name, or the skill to patch / fork"),
                    p.add_argument("--agent", default="claude", help="which agent (default claude)"),
                    p.add_argument("--brief", help="what you want, passed in the opening prompt"),
                    p.add_argument("--dry-run", action="store_true", help="show the command; start nothing"))),
    "audit":     ("Security checks", lambda p: (
                    p.add_argument("skill", nargs="?", help="a skill name or a folder"),
                    p.add_argument("--vendor", action="store_true", help="every vendor skill, against skills.lock"))),
    "test":      ("Check a skill triggers", lambda p: (p.add_argument("skill"), p.add_argument("--agent"))),
    "deprecate": ("Retire a skill (or --agent)", lambda p: (
                    p.add_argument("skill", nargs="?"), p.add_argument("--agent", help="retire a whole agent instead"),
                    p.add_argument("--reason", help="why (required for a skill; goes in DEPRECATED.md)"),
                    p.add_argument("--replaced-by", metavar="SKILL", help="swap this skill into profiles instead"))),
    "restore":   ("Bring back a retired skill (or --agent)", lambda p: (
                    p.add_argument("skill", nargs="?"), p.add_argument("--agent", help="bring back a retired agent"))),
    "hook":      ("Run a hook (what agents' hook configs call)", lambda p: (
                    p.add_argument("name"), p.add_argument("--agent", required=True),
                    p.add_argument("--event", required=True),
                    p.add_argument("--sample", action="store_true", help="feed it a made-up payload instead of stdin"))),
    "doctor":    ("Health checks", lambda p: (
                    g := p.add_mutually_exclusive_group(),
                    g.add_argument("--quick", action="store_true"), g.add_argument("--ci", action="store_true"))),
}


def common_options(in_subcommand: bool) -> argparse.ArgumentParser:
    # Global options work before or after the command (`nak --json plan` and `nak plan --json`).
    # In subcommands they default to SUPPRESS so they don't overwrite a value given before the command.
    kw = {"default": argparse.SUPPRESS} if in_subcommand else {}
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="machine-readable output", **kw)
    common.add_argument("--home", help="use this folder as ~ (same as NAK_HOME)", **kw)
    common.add_argument("--repo", help="use this repo checkout (same as NAK_REPO)", **kw)
    return common


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="nak", parents=[common_options(False)],
                                     description="Connects nhl-agent-kit to each coding agent.")
    parser.add_argument("--version", action="version", version=f"nak {__version__}")
    sub = parser.add_subparsers(dest="command")
    sub_common = common_options(True)
    for name, (help_, add_args) in COMMANDS.items():
        p = sub.add_parser(name, help=help_, parents=[sub_common])
        add_args(p)
        p.set_defaults(func=BUILT.get(name, not_built))
    return parser


def emit(args, ok: bool, data=None, error: NakError | None = None) -> None:
    if args.json:
        body = {"ok": ok, "command": args.command}
        body.update({"data": data} if ok else {"error": {"code": error.code, "message": error.message}})
        print(json.dumps(body, indent=2, default=str))
    elif ok:
        if data is not None:
            print(data if isinstance(data, str) else json.dumps(data, indent=2, default=str))
    else:
        print(f"nak: {error.message}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command is None:          # bare `nak` opens the TUI
        args.command, args.func = "tui", cmd_tui
    if args.home:
        os.environ["NAK_HOME"] = os.path.abspath(args.home)
    if args.repo:
        os.environ["NAK_REPO"] = os.path.abspath(args.repo)
    try:
        result = args.func(args)
    except NakError as e:
        emit(args, False, error=e)
        return e.exit_code
    except CoreError as e:
        emit(args, False, error=NakError(e.code, e.message))
        return EXIT_ERROR
    if isinstance(result, Result):
        emit(args, True, data=result.data if args.json else result.text)
        return result.code
    emit(args, True, data=result)
    return EXIT_OK

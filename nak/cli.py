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
    if not p.steps:
        out.append("  nothing to change")
    for folder, names in p.orphans:
        out.append(f"  note: {_tilde(folder)} is no longer read by any agent but still has "
                   f"{', '.join(names)}; nak sync --prune removes them")
    out.append(f"{len(p.changes)} to change, {len(p.conflicts)} conflict(s) skipped, "
               f"{len(p.unchanged)} already correct")
    return "\n".join(out)


def _confirm(args, n: int) -> bool:
    if getattr(args, "yes", False):
        return True
    if args.json or not sys.stdin.isatty():
        raise NakError("needs_yes", "not applying without confirmation; review nak plan, then add --yes")
    try:
        answer = input(f"Apply {n} change(s)? [y/N] ")
    except EOFError:                     # Windows reports the NUL device as a terminal
        answer = ""
    return answer.strip().lower() in ("y", "yes")


# ---------------------------------------------------------------- commands

def cmd_list(args):
    from nak.core import ops
    which = next((w for w in ("enabled", "library", "builtin", "deprecated") if getattr(args, w)), None)
    if which == "builtin":
        raise NakError("not_built", "`nak list --builtin` is not built yet (needs builtins.toml)", EXIT_NOT_BUILT)
    d = ops.list_skills(which)
    if not args.json:
        _problems_text(d["problems"])
    if which == "library":
        # what the help skill reads: one line per skill; agent-only skills say which agent
        def line(r):
            only = f" ({r['agent']} only)" if r["agent"] else ""
            return f"{r['name']}{only}: {r['description']}"
        text = "\n".join(line(r) for r in d["skills"]) or "(no library skills)"
    else:
        rows = [(r["name"], r["status"],
                 ",".join(r["active_for"]) if r["active_for"] else (f"{r['agent']} only" if r["agent"] else "-"),
                 r["path"]) for r in d["skills"]]
        heads = ("SKILL", "STATUS", "AGENTS", "PATH")
        w = [max([len(h)] + [len(r[i]) for r in rows]) for i, h in enumerate(heads)]
        fmt = "  ".join(f"{{:<{x}}}" for x in w)
        text = "\n".join([f"profile: {d['profile']}", fmt.format(*heads).rstrip()]
                         + [fmt.format(*r).rstrip() for r in rows])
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


def _mode(args):
    return getattr(args, "mode", None) or "auto"


def _state_errors(p, verb):
    return NakError("state_errors", f"{verb} until these are fixed: " + "; ".join(e.message for e in p.errors))


def cmd_plan(args):
    from nak.core import ops
    st, p = ops.make_plan(_mode(args), getattr(args, "prune", False))
    if not args.json:
        _problems_text(st.warnings)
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
        _problems_text(st.warnings)
    if p.errors:
        if not args.json:
            print(text)
        raise _state_errors(p, "not applying")
    if not p.changes:
        return Result({**extra, "plan": p.to_dict(), "applied": False}, text)
    if not args.json:
        print(text)                     # always show the plan before asking
    if not _confirm(args, len(p.changes)):
        return Result({**extra, "plan": p.to_dict(), "applied": False}, "Cancelled; nothing changed.")
    rec = ops.apply(p)
    return Result({**extra, "plan": p.to_dict(), "applied": True, "journal": rec},
                  f"Applied {len(p.changes)} change(s). nak undo reverts them.")


def cmd_apply(args):
    return _apply_flow(args, [], {})


def cmd_sync(args):
    from nak.core import ops, paths
    pull = ops.git_pull(paths.repo_root())
    return _apply_flow(args, [pull["note"] or "git pull: up to date"], {"pull": pull})


def cmd_undo(args):
    from nak.core import ops
    rec = ops.undo()
    n = len([s for s in rec["steps"] if s["op"] != "mkdir"])
    return Result(rec, f"Undid the apply from {rec['id']} ({n} change(s) reverted).")


def _toggle(args, on: bool):
    from nak.core import ops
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
    if p.changes:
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


BUILT = {"tui": cmd_tui, "agents": cmd_agents, "list": cmd_list, "show": cmd_show, "plan": cmd_plan, "apply": cmd_apply, "sync": cmd_sync,
         "undo": cmd_undo, "enable": cmd_enable, "disable": cmd_disable, "profile": cmd_profile,
         "run": cmd_run, "audit": cmd_audit}


# ---------------------------------------------------------------- parser

def _plan_args(p, prune_help):
    p.add_argument("--mode", choices=("auto", "symlink", "junction", "copy"),
                   help="how skills are linked (default auto: symlink, else junction, else copy)")
    p.add_argument("--prune", action="store_true", help=prune_help)


def _yes(p):
    p.add_argument("--yes", "-y", action="store_true", help="apply without asking")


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
                    [g.add_argument(f"--{f}", action="store_true") for f in ("enabled", "library", "builtin", "deprecated")])),
    "show":      ("Print a skill's SKILL.md", lambda p: p.add_argument("skill")),
    "agents":    ("Agents: installed, signed in, skills linked", lambda p: None),
    "enable":    ("Add a skill to the active set", lambda p: (p.add_argument("skill"), p.add_argument("--agent"))),
    "disable":   ("Remove a skill from the active set", lambda p: (p.add_argument("skill"), p.add_argument("--agent"))),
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
    "add":       ("Vendor a downloaded skill", lambda p: (p.add_argument("repo"), p.add_argument("--skill", required=True))),
    "outdated":  ("Vendor skills with upstream changes", lambda p: None),
    "update":    ("Diff + audit + test, then apply", lambda p: p.add_argument("skill")),
    "audit":     ("Security checks", lambda p: (
                    p.add_argument("skill", nargs="?", help="a skill name or a folder"),
                    p.add_argument("--vendor", action="store_true", help="every vendor skill, against skills.lock"))),
    "test":      ("Check a skill triggers", lambda p: (p.add_argument("skill"), p.add_argument("--agent"))),
    "deprecate": ("Retire a skill", lambda p: p.add_argument("skill")),
    "restore":   ("Bring back a retired skill", lambda p: p.add_argument("skill")),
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

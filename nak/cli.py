"""nak command line. argparse -> nak.core; no disk access here.

Every command takes --json. Output contract:
  ok:    {"ok": true,  "command": "<name>", "data": ...}
  error: {"ok": false, "command": "<name>", "error": {"code": "...", "message": "..."}}
Exit codes: 0 ok, 1 error, 2 bad usage (argparse), 3 command not built yet.
"""
import argparse
import json
import os
import sys

from nak import __version__

EXIT_OK, EXIT_ERROR, EXIT_NOT_BUILT = 0, 1, 3


class NakError(Exception):
    def __init__(self, code: str, message: str, exit_code: int = EXIT_ERROR):
        super().__init__(message)
        self.code, self.message, self.exit_code = code, message, exit_code


def not_built(args):
    raise NakError("not_built", f"`nak {args.command}` is not built yet", EXIT_NOT_BUILT)


# name -> (help, function that adds its arguments). Matches README "CLI reference".
COMMANDS = {
    "tui":       ("Open the TUI (also what bare `nak` does)", lambda p: None),
    "sync":      ("git pull, plan, apply", lambda p: p.add_argument("--prune", action="store_true")),
    "plan":      ("Show pending changes", lambda p: None),
    "apply":     ("Apply pending changes", lambda p: None),
    "undo":      ("Revert the last apply", lambda p: None),
    "list":      ("Everything with source, scope and status", lambda p: (
                    g := p.add_mutually_exclusive_group(),
                    [g.add_argument(f"--{f}", action="store_true") for f in ("enabled", "library", "builtin", "deprecated")])),
    "show":      ("Print a skill's SKILL.md", lambda p: p.add_argument("skill")),
    "enable":    ("Add a skill to the active set", lambda p: (p.add_argument("skill"), p.add_argument("--agent"))),
    "disable":   ("Remove a skill from the active set", lambda p: (p.add_argument("skill"), p.add_argument("--agent"))),
    "profile":   ("Switch the active set", lambda p: p.add_argument("name")),
    "run":       ("Launch an agent with a profile for one session", lambda p: (p.add_argument("agent"), p.add_argument("--profile"))),
    "add":       ("Vendor a downloaded skill", lambda p: (p.add_argument("repo"), p.add_argument("--skill", required=True))),
    "outdated":  ("Vendor skills with upstream changes", lambda p: None),
    "update":    ("Diff + audit + test, then apply", lambda p: p.add_argument("skill")),
    "audit":     ("Security checks", lambda p: p.add_argument("skill")),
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
        p.set_defaults(func=not_built)
    return parser


def emit(args, ok: bool, data=None, error: NakError | None = None) -> None:
    if args.json:
        body = {"ok": ok, "command": args.command}
        body.update({"data": data} if ok else {"error": {"code": error.code, "message": error.message}})
        print(json.dumps(body, indent=2))
    elif ok:
        if data is not None:
            print(data if isinstance(data, str) else json.dumps(data, indent=2))
    else:
        print(f"nak: {error.message}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command is None:          # bare `nak` opens the TUI
        args.command, args.func = "tui", not_built
    if args.home:
        os.environ["NAK_HOME"] = os.path.abspath(args.home)
    if args.repo:
        os.environ["NAK_REPO"] = os.path.abspath(args.repo)
    try:
        data = args.func(args)
    except NakError as e:
        emit(args, False, error=e)
        return e.exit_code
    emit(args, True, data=data)
    return EXIT_OK

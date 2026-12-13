# nak/

The `nak` tool: a Python package with one core and two front-ends, a CLI and a terminal UI (Textual).

## Layout

```
nak/
├── core/
│   ├── state.py      # reads repo + agent folders + settings → one in-memory model
│   ├── ops.py        # enable, disable, profile, sync, update, deprecate, mcp, plugins
│   ├── plan.py       # builds the pending plan; apply, lock file, change journal, undo
│   ├── audit.py      # security checks (hidden Unicode, scripts, network, hooks, hashes)
│   ├── test.py       # runs agents headless against tests.yaml
│   └── writers/      # one module per agent: symlinks, settings merge, generated files
├── cli.py            # argparse → core.ops
└── tui/              # Textual app → core.ops
```

## Rules

- **Only `core/` touches disk** or calls agents' own CLIs. The CLI and TUI call `core.ops` and nothing else, so they can never behave differently.
- **Every change goes through a plan.** Build the plan, show it, then apply. No direct writes from ops.
- **Back up before writing** any agent's own file; record every apply in the journal so `nak undo` works.
- **Merge, never overwrite** agent settings files; touch only keys `nak` owns.
- **Never replace an agent's built-in system prompt.** Writers have no code path for Claude Code's `--system-prompt` / output styles or Codex's `instructions` / `model_instructions_file`. `audit` flags these keys in any config `nak` merges; `doctor` warns if one is set on the machine.
- **Empty `instructions/global.md` = write nothing** to `~/.claude/CLAUDE.md` or `~/.codex/AGENTS.md`. Existing files get only `nak`'s import line added or removed.
- **Only remove what `nak` added** (links pointing into the repo, copies with its `.nak-copy` marker, servers and hooks it recorded).
- **Every command supports `--json`.**

## Adding an agent

Add a module in `core/writers/` implementing links, settings merge, roles and hooks for that agent, plus its section in `targets.toml`. Nothing outside `writers/` should know agent-specific details.

## Development

Install for daily use with `pipx install -e .` from the repo root. For development, use a project venv:

```
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[test]"     # .venv/bin/python on macOS/Linux
.venv/Scripts/python -m pytest                       # fast tests only
.venv/Scripts/python -m pytest -m live               # also run the real agents
```

Runtime uses the standard library only. Tests live next to the code they test (`nak/core/test_paths.py` tests `nak/core/paths.py`).

**Every path goes through `nak/core/paths.py`.** `NAK_HOME` (or `--home`) replaces `~`, and `NAK_REPO` (or `--repo`) points at another checkout. Never call `Path.home()` or `expanduser()` anywhere else, or the test isolation below breaks.

**Tests can't touch the real agent folders.** `nak/conftest.py` gives every test a fake home (`NAK_HOME`, `HOME` and `USERPROFILE` all point into a temp folder). As a second guard, it fingerprints every real path named in `targets.toml` before the run, recursively: names, sizes, modification times, symlink targets and file hashes. It fails the run if any of them changed. Fixtures: `fake_home`, `fake_repo` (real `targets.toml`, `kit-canary`, empty `global.md`, `profiles/default.txt`), `nak` (runs the CLI in-process), `real_env`.

**Live tests** (`@pytest.mark.live`, skipped by default) run the real agent CLIs with the real environment, because agents keep their sign-in in the real home. `test_live_canary.py` puts `kit-canary` in each agent's project-scope skill folder inside a temp project and runs its `tests.yaml`. A missing CLI skips; a signed-out agent fails with its own error.

A live test never trusts the reply alone. An agent with a shell can search the disk, find this repo and read the skill file itself; Claude Code did exactly that with no skill installed. Each case reads the agent's own event stream (`--output-format stream-json`) and requires evidence that the skill came from its skill folder:
- **Claude Code** gets only the `Skill` tool (`--tools Skill --strict-mcp-config`). Its init event must list the skill, and a `Skill` call must name it.
- **Antigravity** can't be limited to certain tools, so it must `read_file` the installed copy of `SKILL.md`, and no tool call may touch this repo.

Every agent also runs a control with no skill installed, which must not trigger. Agents get an empty stdin, because Antigravity waits for input otherwise.

**CLI contract.** Exit codes: 0 ok, 1 error, 2 bad usage, 3 command not built yet. With `--json`, output is `{"ok": true, "command": ..., "data": ...}` or `{"ok": false, "command": ..., "error": {"code": ..., "message": ...}}`. Global options work before or after the command. Core raises `CoreError(code, message)` (`nak/core/errors.py`); the CLI turns it into exit 1. Commands call `nak/core/ops.py` only and format its result: `--json` prints the data, otherwise a short text form. Warnings go to stderr.

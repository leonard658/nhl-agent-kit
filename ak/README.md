# ak/

The `ak` tool: a Python package with one core and two front-ends, a CLI and a terminal UI (Textual).

## Layout

```
ak/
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
- **Back up before writing** any agent's own file; record every apply in the journal so `ak undo` works.
- **Merge, never overwrite** agent settings files; touch only keys `ak` owns.
- **Never replace an agent's built-in system prompt.** Writers have no code path for Claude Code's `--system-prompt` / output styles or Codex's `instructions` / `model_instructions_file`. `audit` flags these keys in any config `ak` merges; `doctor` warns if one is set on the machine.
- **Empty `instructions/global.md` = write nothing** to `~/.claude/CLAUDE.md` or `~/.codex/AGENTS.md`. Existing files get only `ak`'s import line added or removed.
- **Only remove what `ak` added** (links pointing into the repo, servers and hooks it recorded).
- **Every command supports `--json`.**

## Adding an agent

Add a module in `core/writers/` implementing links, settings merge, roles and hooks for that agent, plus its section in `targets.toml`. Nothing outside `writers/` should know agent-specific details.

## Development

`pipx install -e .` from the repo root. Tests live next to the code they test.

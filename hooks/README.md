# hooks/

Scripts that agent apps run **automatically** at fixed points: before a tool runs, after a file edit, at session start, when the agent says it's done. The model doesn't decide whether they run, so hooks turn rules into guarantees. A hook can block an action (non-zero exit) or feed output back to the agent.

## What goes here

```
hooks/
├── hooks.yaml          # which script runs on which event, per agent
├── log-skill-use.py    # nak's own: logs each skill load (Claude Code only)
├── session-check.py    # nak's own: says at session start if the kit has unapplied changes
└── kit-block.py        # test fixture: blocks commands containing KIT-BLOCK-ME (off)
```

```yaml
# hooks.yaml
no-force-push:
  event: before-shell             # neutral event name
  script: no-force-push.py        # .py runs with nak's Python, .sh with bash
  match: { antigravity: run_command }    # optional: the agent's matcher instead of the event's
  agents: [claude, codex, antigravity]   # optional; default = every agent that has the event
  timeout: 10                     # optional, seconds (default 30)
  enabled: false                  # optional: listed but not written
```

Neutral events: `before-shell`, `after-edit`, `session-start`, `stop`, `skill-loaded` (Claude Code only). The agent's own names for each are in `targets.toml` (`hook_events`).

## Adding a hook

```
nak new hook no-env --event before-shell --about "Blocks commands that read .env"
```

writes `no-env.py` from a template and adds its `hooks.yaml` entry with `enabled: false`, then prints the script's audit. Write the check, try it with `nak hook no-env --agent claude --event before-shell --sample` (exit 2 = it would block), turn it on with `nak enable --hook no-env`, and `nak plan` / `nak apply`. `nak disable --hook <name>` turns one off. nak edits `hooks.yaml` as text (comments kept); an entry written on one line (`name: {…}`) has to be toggled by hand.

## How nak uses it

`nak` reads only `hooks.yaml` and writes each agent's hook config from it: `~/.claude/settings.json` (Claude Code), `~/.codex/hooks.json` (Codex), `~/.gemini/config/hooks.json` (Antigravity, as `nak-<hook>` entries). It merges only its own entries and backs up each file first. Every entry runs `nak hook`, which gives the script one neutral JSON object on stdin: `agent`, `event`, `tool`, `command`, `path`, `skill`, `cwd`, and the agent's own payload as `raw`.

## Conventions

- Scripts are small, fast and idempotent; plain bash or Python.
- Exit `0` to allow, `2` to block with a short reason on stderr; `nak hook` turns that into each agent's own convention. Any other exit code counts as the hook failing, and the action is allowed (fail open). At `session-start`, stdout is given to the agent as context.
- Resolve repo paths from the git root, not relative to the current directory.

## Rules

- **Hooks run code with no judgment in between.** Read every hook before enabling it. `nak audit` prints each hook's full command.
- Hooks that arrive inside downloaded skills or plugins are **off by default** until enabled here.
- Where an agent has its own hook review (Codex's `/hooks`), use it; don't bypass it.

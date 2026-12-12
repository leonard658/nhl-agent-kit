# hooks/

Scripts that agent apps run **automatically** at fixed points: before a tool runs, after a file edit, at session start, when the agent says it's done. The model doesn't decide whether they run, so hooks turn rules into guarantees. A hook can block an action (non-zero exit) or feed output back to the agent.

## What goes here

```
hooks/
├── hooks.yaml          # which script runs on which event, per agent
├── format-on-edit.sh
├── no-force-push.sh
├── log-skill-use.sh    # nak's own: logs each skill load (usage counts)
└── session-check.sh    # nak's own: runs nak doctor --quick at session start
```

```yaml
# hooks.yaml
no-force-push:
  event: before-shell             # neutral event name
  script: no-force-push.sh
  match: { claude: Bash, codex: Bash, antigravity: run_command }   # tool names differ per agent
  agents: [claude, codex, antigravity]   # optional; default = every agent
```

Neutral events: `before-shell`, `before-tool`, `after-edit`, `after-tool`, `session-start`, `session-end`, `agent-done`, `needs-approval`, `skill-loaded`.

## How nak uses it

`nak` reads only `hooks.yaml` and writes each agent's hook config from it: `~/.claude/settings.json` (Claude Code), `~/.codex/hooks.json` or `[hooks]` in `~/.codex/config.toml` (Codex), `~/.gemini/config/hooks.json` (Antigravity). It merges only its own entries and backs up each file first.

## Conventions

- Scripts are small, fast and idempotent; plain bash or Python.
- Exit `0` to allow, non-zero to block. Print a short reason; it is shown to the agent.
- Resolve repo paths from the git root, not relative to the current directory.

## Rules

- **Hooks run code with no judgment in between.** Read every hook before enabling it. `nak audit` prints each hook's full command.
- Hooks that arrive inside downloaded skills or plugins are **off by default** until enabled here.
- Where an agent has its own hook review (Codex's `/hooks`), use it; don't bypass it.

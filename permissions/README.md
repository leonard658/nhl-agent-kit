# permissions/

Per-agent permission settings: what each agent may do without asking. **These are merged as-is, never translated**, because each agent's permission model means different things and a shared format would hide differences where mistakes are costly.

## What goes here

One file per agent, in that agent's own format:

```
permissions/
├── claude.json        # Claude Code allow/deny rules → merged into ~/.claude/settings.json
├── codex.toml         # Codex sandbox and approval settings → merged into ~/.codex/config.toml
└── antigravity.json   # Antigravity permission settings
```

Each file holds only the permission keys, copied from that agent's docs.

## How nak uses it

`nak` merges each file's keys into the agent's config unchanged, backs up the file first, and shows the result read-only in the TUI. It never converts between agents.

## Don't

- Don't put prompt-replacing keys here (Codex's `instructions` / `model_instructions_file`); `nak audit` blocks them.
- Don't loosen permissions without a reason in the commit message.
- Don't put secrets here.

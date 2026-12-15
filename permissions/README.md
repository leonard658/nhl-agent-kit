# permissions/

Per-agent permission settings: what each agent may do without asking. **These are merged as-is, never translated**, because each agent's permission model means different things and a shared format would hide differences where mistakes are costly.

## What goes here

One file per agent, in that agent's own format:

```
permissions/
├── claude.json        # Claude Code allow/deny rules → merged into ~/.claude/settings.json, key by key
└── codex.toml         # Codex sandbox and approval settings → nak's block in ~/.codex/config.toml
```

Each file holds only the permission keys, copied from that agent's docs.

## How nak uses it

`nak` merges each file's keys into the agent's config unchanged and backs up the file first; `nak undo` reverts it. Lists are merged item by item, so your own entries stay. A key you already set to a different value is a conflict and is left alone. Codex's top-level keys go in a nak block at the top of `config.toml`, its tables in one at the end, and the merged file must parse to exactly your settings plus these. Antigravity's CLI has no documented permission settings, so `antigravity.*` here is skipped with a warning. It never converts between agents.

## Don't

- Don't put prompt-replacing keys here (Codex's `instructions` / `model_instructions_file`); `nak audit` blocks them.
- Don't loosen permissions without a reason in the commit message.
- Don't put secrets here.

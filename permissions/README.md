# permissions/

Permission settings: what Claude Code may do without asking. **These are merged as-is, never translated** into a neutral format, because permission models differ between agents and a shared format would hide differences where mistakes are costly.

## What goes here

One file per agent, named after its `targets.toml` section, in that agent's own format:

```
permissions/
└── claude.json        # Claude Code allow/deny rules → merged into ~/.claude/settings.json, key by key
```

Each file holds only the permission keys, copied from Claude Code's docs.

## How nak uses it

`nak` merges each file's keys into `settings.json` unchanged and backs up the file first; `nak undo` reverts it. Lists are merged item by item, so your own entries stay. A key you already set to a different value is a conflict and is left alone.

## Don't

- Don't put prompt-replacing keys here (`outputStyle`); `nak plan` refuses them.
- Don't loosen permissions without a reason in the commit message.
- Don't put secrets here.

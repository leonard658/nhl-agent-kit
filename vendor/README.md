# vendor/

Skills downloaded from other people's repos. **Never edit anything here by hand.** Only `nak add`, `nak update`, `nak patch` and `nak fork` write to this folder.

## Layout

```
vendor/<owner>/<skill>/     # an untouched copy of the upstream skill folder
```

Each skill has an entry in `skills.lock` at the repo root: source repo, path, pinned commit, content hash, owner folder, optional tracked branch, optional patch, optional `agents` scope (default: every agent).

## Adding a skill

```
nak add <owner/repo> --skill <path> [--ref <branch|tag|commit>] [--agents claude,codex]
```

`nak` fetches it, shows every file and runs `nak audit` (hidden Unicode, scripts, shell commands, network calls, writes outside the folder, hooks). Hidden characters block it; anything else needs your yes. Then it copies it here, writes the lock entry and commits those two paths (no push). It is **not** enabled until you enable it.

## Updating

- `nak outdated` lists skills whose upstream moved on, or disappeared.
- `nak update <skill>` shows the diff, audit and `nak test` results for the new version (with the patch reapplied), then on a yes takes it, updates the lock and commits (no push). A failing test blocks it unless `--force`.
- Never auto-update.

## Changing a vendor skill

- Small tweak: `nak patch <skill>`, edit the copy, `nak patch <skill> --save`. The patch goes in `patches/` and is reapplied after every update.
- Bigger change: `nak fork <skill>` moves it into `core/` (same name) and removes its lock entry and patch.

## How nak uses it

Same as `core/`: linked into agents only when active, respecting the `agents` scope in the lock. `nak audit --vendor` checks every folder here against its lock hash and flags any edit; `nak update` refuses to replace an edited folder.

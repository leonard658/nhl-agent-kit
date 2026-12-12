# vendor/

Skills downloaded from other people's repos. **Never edit anything here by hand.** Only `nak add` and `nak update` write to this folder.

## Layout

```
vendor/<owner>/<skill>/     # an untouched copy of the upstream skill folder
```

Each skill has an entry in `skills.lock` at the repo root: source repo, path, pinned commit, content hash, optional patch, optional `agents` scope (default: every agent).

## Adding a skill

```
nak add <owner/repo> --skill <path>
```

`nak` fetches it, runs `nak audit` (hidden Unicode, scripts, shell commands, network calls, writes outside the folder, hooks), shows the result, and on confirm copies it here and writes the lock entry. It is **not** enabled until you enable it.

## Updating

- `nak outdated` lists skills whose upstream moved on, or disappeared.
- `nak update <skill>` shows the diff, audit and test results, then applies, reapplies any patch, updates the lock and commits.
- Never auto-update.

## Changing a vendor skill

- Small tweak: write `patches/<skill>.patch`; it is reapplied after every update.
- Bigger change: fork it into `core/` and remove its lock entry.

## How nak uses it

Same as `core/`: linked into agents only when active, respecting the `agents` scope in the lock. `nak sync` checks every folder here against its lock hash and flags any edit.

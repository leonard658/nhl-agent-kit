# deprecated/

Retired skills, kept for reference instead of deleted. **Nothing here is ever linked** into an agent, and it is hidden from the `help` catalog by default.

## Layout

Mirrors where the skill came from:

```
deprecated/
├── core/<skill>/
├── agents/<agent>/<skill>/     # or a whole retired agent's folder
└── vendor/<owner>/<skill>/
```

Each retired skill has a `DEPRECATED.md` beside its `SKILL.md`: date, reason, and replacement if any.

## Commands

| Command | What it does |
| --- | --- |
| `ak deprecate <skill> --reason "…" [--replaced-by <skill>]` | Moves the skill here, writes `DEPRECATED.md`, unlinks it on next apply, swaps the replacement into profiles |
| `ak deprecate --agent <agent>` | Retires a whole agent's folder and drops the agent from `targets.toml` |
| `ak restore <skill>` | Moves it back and relinks it if it was active |
| `ak list --deprecated` | Lists retired skills with date, reason and replacement |

## Rules

- Move things here with `ak deprecate`, not by hand, so `DEPRECATED.md` and profiles stay correct.
- Permanent deletion is manual and rare. Nothing here costs context, so keeping it is cheap.

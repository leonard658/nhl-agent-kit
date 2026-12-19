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

A skill from a category folder keeps its path (`deprecated/core/frontend/react/<skill>/`); `nak deprecate` removes category folders it leaves empty, and `nak restore` puts the skill back in its category.

Each retired skill has a `DEPRECATED.md` beside its `SKILL.md`: date, reason, and replacement if any.

## Commands

| Command | What it does |
| --- | --- |
| `nak deprecate <skill> --reason "…" [--replaced-by <skill>]` | Moves the skill here, writes `DEPRECATED.md`, unlinks it on next apply, swaps the replacement into profiles |
| `nak deprecate --agent <agent>` | Retires a whole agent's folder and drops the agent from `targets.toml` |
| `nak restore <skill>` | Moves it back and relinks it if it was active |
| `nak list --deprecated` | Lists retired skills with date, reason and replacement |

## Rules

- Move things here with `nak deprecate`, not by hand, so `DEPRECATED.md` and profiles stay correct.
- Permanent deletion is manual and rare. Nothing here costs context, so keeping it is cheap.

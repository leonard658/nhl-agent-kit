---
name: help
description: Finds and loads a skill from the nhl-agent-kit library, which holds the skills not loaded in this session. Use when the task needs know-how none of your loaded skills cover, or the user names a skill, check or procedure you don't have. Load this skill first; it says how to search the library.
---

# help: the skill library

Most of the kit's skills aren't loaded in this session, to keep context small. They wait in the library, and the `nak` command reads it.

1. Run `nak list --library`. Each line is `name: description`. A skill filed in a category shows it in brackets, as in `name [frontend/react]: ...`; if the list is long, `nak list --library --group frontend` shows one category and those below it. A skill for one agent only says so, as in `name (claude only): ...`; skip those meant for another agent.
2. Pick the skill whose description fits the task. If none fits, say so and carry on without one.
3. Run `nak show <name>` and follow what it prints, in this session, exactly as if the skill had been loaded. Nothing needs linking and nothing restarts.
4. If the skill refers to its own files (`scripts/`, `references/`), they are in the folder that `nak show <name> --json` reports as `dir`.

Rules:

- Read the library only through `nak`. Don't search the disk for skill files or open them directly.
- `nak show` is all it takes to use a skill. Don't edit profiles or run `nak profile` or `nak apply` unless the user asks to change what's loaded.
- If `nak` isn't found, tell the user it isn't on PATH (see "New machine setup" in the kit's README) and carry on without the library.

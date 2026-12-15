---
name: kit
description: The /kit command for nhl-agent-kit. Opens the kit's manager (the nak TUI), or runs a nak command given after /kit, such as enable, disable, profile, plan or sync. Use only when the user types /kit, or explicitly asks to change which kit skills or profile this machine uses. Never for running a check, doing a task, or finding or using a skill.
---

# kit: manage the kit from inside a session

`/kit` with nothing after it opens the manager. `/kit <command>` runs `nak <command>`.

First check the request. If the user asked you to run a check, do a task, or find or use a skill, this is the wrong skill: stop reading here and carry on without it.

## /kit with no arguments

- If the environment variable `TMUX` is set, run `tmux display-popup -E -w 80% -h 80% nak`. It opens the manager over this session and returns when the user closes it with `q`. Then say in one line what changed, if anything, from `nak plan`.
- Otherwise there is no way to open it from here. Tell the user to run `nak` in a terminal.

## /kit new, patch, fork, find

These are writing work, done here in this session by following a guide nak ships:

- `/kit new skill|hook|mcp [name]`: run `nak guide nak-author <skill|hook|mcp>` and follow it.
- `/kit patch <skill>`, `/kit fork <skill>`, `/kit find <what>`: run `nak guide skill-scout` and follow it.

## /kit with other arguments

Run `nak <arguments>` and show the output.

- For a change (`enable`, `disable`, `profile <name>`, `sync`), run `nak plan` afterwards and show the plan. Run `nak apply --yes` only after the user says to apply it. Never apply without showing the plan first.
- `nak undo` reverts the last apply; offer it if the user regrets one.
- Skills changed this way load from the next session.

Rules:

- Only run what the user asked for. Don't change skills, profiles or links on your own, and don't use `nak` to look up or read skills.
- If `nak` isn't found, tell the user it isn't on PATH (see "New machine setup" in the kit's README).

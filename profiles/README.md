# profiles/

Named active sets for the **main** agent session: which skills are linked (always on) at once. Everything not in the active set stays in the library, reachable through `help`.

## What goes here

`<name>.txt`, one skill name per line. `#` starts a comment. A line ending in `/` names a group of skills (a category folder, `core/README.md`): every skill in it and in the groups below it, including ones added later.

```
# profiles/web.txt
help
kit
fix-root-cause
frontend/          # every skill in core/frontend/ (and agents/<agent>/frontend/), at any depth
```

`default.txt` is used when no profile is chosen. Keep profiles small: every linked skill costs context in every session.

## How nak uses it

- `nak profile` lists profiles; `nak profile <name>` switches the active set on this machine (then `nak apply`). A profile that names an unknown skill is refused.
- `nak run <agent> --profile <name>` applies it to one session only, without touching the agent's folder: Claude Code can add and hide skills for a session, Codex can only hide them, Antigravity neither. When the agent can't, nak run refuses; it never switches globally instead. See the root README, "Profiles".
- The chosen profile is stored per machine in `~/.config/nak/profile` (one name; missing means `default`). `nak undo` doesn't change it.
- `default.txt` holds `help` (the library catalog), `kit` (the `/kit` command) and the `kit-canary` fixture. `kit-narrow.txt` and `kit-swap.txt` are test fixtures for `nak run` (one only hides a skill, the other adds one too); remove them with the other fixtures once the framework is done.
- Machine-specific changes live in `~/.config/nak/enabled`, not here. They're applied on top of the profile, in order, later lines winning:

  ```
  # ~/.config/nak/enabled   (written by nak enable / nak disable)
  extra-skill            # on for every agent
  +cc-review claude      # on for Claude Code only (+ is optional)
  -kit-canary codex      # off for Codex, even though the profile has it
  frontend/react/        # a whole group on (nak enable frontend/react/)
  -frontend/ codex       # a whole group off for Codex
  ```

  `nak enable <group>/` drops the lines about that group's skills (for the same agents) and writes one line for the group, so a later `nak enable` / `nak disable` of a single skill still wins over it.
- A name that isn't a skill, or a `group/` that isn't a category folder, is an error and stops `nak plan` (a group whose skills are all deprecated is fine and adds nothing). A deprecated name is a warning and isn't linked. An agent-only skill (`agents/<agent>/`) is linked only into its own agent, whichever list names it.
- `nak` reads only `.txt` and `.toml` files, so this README is ignored.

## Profiles that hold a whole session setup

`<name>.toml` holds what a session gets besides skills; `.txt` stays valid as skills-only. Two files with the same name (`.txt` and `.toml`) are an error.

```toml
# profiles/review.toml
skills = ["help", "fix-root-cause", "frontend/"]
tools  = ["read", "grep", "glob"]     # neutral names; nak run gives the session only these
mcp    = ["github"]                   # MCP servers from mcp.yaml (phase 8)
```

`nak run` applies `tools` through the agent's launch flags (Claude Code `--tools`, plus `Skill`) and refuses it for agents that can't (Codex, Antigravity). `nak deprecate` edits a `.toml` profile's `skills` list in place and refuses if it can't do that safely.

## Profiles vs roles

A profile decides what **your main agent** has loaded. A role (`roles/`) is a specialist the main agent hands work to. Don't use profiles to simulate specialists.

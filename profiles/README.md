# profiles/

Named active sets for the **main** agent session: which skills are linked (always on) at once. Everything not in the active set stays in the library, reachable through `help`.

## What goes here

`<name>.txt`, one skill name per line. `#` starts a comment.

```
# profiles/web.txt
help
kit
fix-root-cause
frontend-design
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
  ```
- A name that isn't a skill is an error and stops `nak plan`. A deprecated name is a warning and isn't linked. An agent-only skill (`agents/<agent>/`) is linked only into its own agent, whichever list names it.
- `nak` reads only `.txt` files, so this README is ignored.

## Planned: profiles hold a whole session setup

Today a profile is a list of skills. The plan is for a profile to hold everything a session can be given: skills, MCP servers, tool limits. It would move to `profiles/<name>.toml` with one section per kind, and `.txt` would stay valid as skills-only. `nak run` and the TUI launcher apply each part through the agent's own per-session launch flags, and refuse what an agent can't do. MCP comes with phase 8 and tool limits with phase 6; see `BUILD-ORDER.md`.

## Profiles vs roles

A profile decides what **your main agent** has loaded. A role (`roles/`) is a specialist the main agent hands work to. Don't use profiles to simulate specialists.

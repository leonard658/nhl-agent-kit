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

- `nak profile <name>` switches the active set globally on this machine.
- `nak run <agent> --profile <name>` applies it to one session only, where the agent supports per-session config (Codex's `--profile`); otherwise it falls back to switching globally.
- The chosen profile is stored per machine in `~/.config/nak/profile` (one name; missing means `default`).
- Machine-specific changes live in `~/.config/nak/enabled`, not here. They're applied on top of the profile, in order, later lines winning:

  ```
  # ~/.config/nak/enabled   (written by nak enable / nak disable)
  extra-skill            # on for every agent
  +cc-review claude      # on for Claude Code only (+ is optional)
  -kit-canary codex      # off for Codex, even though the profile has it
  ```
- A name that isn't a skill is an error and stops `nak plan`. A deprecated name is a warning and isn't linked. An agent-only skill (`agents/<agent>/`) is linked only into its own agent, whichever list names it.
- `nak` reads only `.txt` files, so this README is ignored.

## Profiles vs roles

A profile decides what **your main agent** has loaded. A role (`roles/`) is a specialist the main agent hands work to. Don't use profiles to simulate specialists.

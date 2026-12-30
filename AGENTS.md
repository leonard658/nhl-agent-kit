# Working on nhl-agent-kit

This repo is Nicky's single source of truth for Claude Code's skills, custom agents, hooks and settings. It is synced across machines with git and connected to Claude Code by the `nak` tool. Claude Code is the only agent for now; others may come back (README "One agent for now"). The full design is in `README.md`.

## Before you change anything

1. Read `README.md` for the overall design if you haven't in this session.
2. Read the `README.md` of every folder you are about to touch. Each one states what belongs there, its conventions and what not to do.
3. If your change alters a folder's conventions, update that folder's `README.md` in the same change. If it alters the overall design, update the root `README.md` too.

## Rules

- **Never edit `vendor/`.** It holds downloaded skills, changed only by `nak update`. Small tweaks go in `patches/`; bigger changes fork the skill into `core/`.
- **Never edit files outside this repo** (`~/.claude` and any other config folder) by hand. Change the source here and run `nak plan` / `nak apply`.
- **Never delete skills.** Retire them with `nak deprecate`.
- **Skill and role names are unique across the whole repo.** Check `nak list` before adding one.
- **Core skills must not assume a specific agent.** Agent-only skills go in `agents/<agent>/` with a prefix (`cc-` for Claude Code).
- **Every new skill gets a `tests.yaml`** with prompts that should and shouldn't trigger it. Run `nak test <skill>` before committing.
- **Scripts use relative paths and plain bash or Python**, so they run the same on any machine and under any agent.
- **Never replace or edit an agent's built-in system prompt.** Don't add Claude Code's `--system-prompt` or output styles anywhere. Global instructions go only in `instructions/global.md`, which is added on top of the built-in prompt; keep it a few lines.
- **No secrets in the repo.** Config files hold environment variable names only.
- **Run `nak audit` on anything that adds scripts, hooks or shell commands**, and show me the output.
- **Show the plan before applying.** Run `nak plan` and show me the result before `nak apply`.

## Skill vs role vs hook

- **Skill** (`core/`, `agents/<agent>/`): instructions on *how* to do something. Runs inside whatever agent loads it.
- **Role** (`roles/`): a custom agent with its own context, enforced tools and model. Use when it needs tool limits, its own context or a different model.
- **Hook** (`hooks/`): a script the agent app runs automatically at a fixed point. Use when a rule must always hold.

Never write a skill whose only job is starting a subagent; make it a role.

## Commits

One logical change per commit. Message format: `<area>: <what changed>`, e.g. `core: add fix-root-cause tests`, `roles: reviewer returns max 10 issues`.

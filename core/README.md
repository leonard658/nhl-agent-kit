# core/

My own skills. This is the main library. They don't assume a specific agent, so they'd work in another one too.

## What goes here

One folder per skill, each with a `SKILL.md` (Agent Skills standard: YAML frontmatter with `name` and `description`, then instructions), either at the top or inside category folders (see below). Optional extras inside the skill folder:

```
core/<skill>/
├── SKILL.md       # required
├── tests.yaml     # prompts that should / shouldn't trigger it (nak test)
├── scripts/       # optional; relative paths, plain bash or Python
└── references/    # optional; docs the skill points to
```

Two skills here are special and always on:

- `help/`: the catalog skill. Tells the agent to run `nak list --library` and `nak show <skill>` to find and read library skills on demand. Its description deliberately doesn't name those commands, so agents load the skill (and its rules) instead of acting on the description alone.
- `kit/`: the `/kit` bridge. With no arguments it opens the `nak` TUI as a tmux popup; with arguments it runs the `nak` CLI. `/kit new …`, `/kit patch|fork …` and `/kit find …` follow the guides nak ships (`nak guide`).

nak's own working skills (`nak-author` for writing new skills, hooks and MCP servers; `skill-scout` for importing and adapting other people's skills) aren't here: they ship inside the package in `nak/skills/`. `help` still finds them through `nak list --library`, and their names are reserved.

`kit-library-probe/` is a test fixture too: in no profile, so it lives in the library and can only be reached through `help`. Its trigger phrase ("kit library probe") doesn't overlap kit-canary's; with an overlapping one, agents used the linked kit-canary instead.

`kit-canary/` is a test fixture, not a real skill. When asked for the "kit canary check" it replies `KIT-CANARY-OK kit-canary v1`, which proves a skill reached an agent and loaded. Use it to test `nak` (sync, profiles, `help`, `nak test`, deprecate) while it's being built. Its description is narrow so it never fires in real work.

Start a new skill with `nak new skill <name> --description "…"`: it checks the name is free and writes `SKILL.md` plus a `tests.yaml` template here.

## Category folders

Skills can be sorted into category folders, nested as deep as you like:

```
core/
├── help/                  # framework skills stay at the top
├── kit/
├── frontend/              # a category: no SKILL.md, only skills or more categories
│   ├── frontend-design/SKILL.md
│   └── react/
│       └── react-hooks/SKILL.md
└── backend/
    └── api-design/SKILL.md
```

- A folder with a `SKILL.md` is a skill, and nak looks no further inside it (its `scripts/` and `references/` are never categories). A folder without one is a category.
- The path from `core/` to the skill is its **group**: `frontend` for `frontend-design`, `frontend/react` for `react-hooks`. `nak list`, `nak list --library` (`name [group]: …`), `nak show` and the TUI's Skills tab show it; `--group frontend` narrows `nak list` to a group and the groups below it.
- Categories exist only in the repo. Agents' skill folders stay flat: `react-hooks` is linked as `~/.claude/skills/react-hooks`. That's why skill names stay unique across the whole repo, whatever folder they're in.
- A profile can name a whole group with a trailing slash: `frontend/` means every skill in `frontend/` and below, including ones added later (`profiles/README.md`).
- Name categories like skills (lowercase, hyphens), and never the same as a skill. A category with no skill anywhere inside is warned about and ignored.
- `nak new skill <name> --group frontend/react` and `nak fork <skill> --group frontend` put a skill straight into one. To move a skill between categories, move its folder (`git mv`); its name, profiles and links don't change.
- `nak deprecate` keeps the path (`deprecated/core/frontend/react/react-hooks/`) and removes category folders it leaves empty; `nak restore` puts it back where it was.

## Conventions

- **Agent-neutral.** No agent-specific tool names, syntax or features. If a skill only works in one agent, it belongs in `agents/<agent>/`.
- **Name = folder name**, lowercase with hyphens, unique across the whole repo.
- **Description first.** Lead with what it does and when to use it; agents choose skills by description.
- **Every skill has a `tests.yaml`.**
- **Commands are skills.** A slash command is just a skill called with `/`.

## How nak uses it

`nak` links each skill folder that contains a `SKILL.md`, at the top or in a category, into Claude Code's skills folder by its name, but only if the skill is in the active set (the profile). Everything else is the library, reachable through `help`. This README is never linked.

## Don't

- Don't put a skill here whose only job is starting a subagent. Make it a role in `roles/`.
- Don't delete a skill. Use `nak deprecate`.

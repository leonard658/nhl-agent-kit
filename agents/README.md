# agents/

Skills that only work in **one** agent, one subfolder per agent. Claude Code is the only agent for now. (Custom agents, i.e. subagents, are not here; they live in `roles/`.)

```
agents/
└── claude/        # Claude Code only
```

Each subfolder holds skill folders in the same format as `core/` (`<skill>/SKILL.md`, optional `tests.yaml`, `scripts/`), at the top or in category folders at any depth (`agents/claude/frontend/cc-review/`), with the same rules as `core/README.md` "Category folders". A group such as `frontend/` covers matching skills in `core/` and in every `agents/<agent>/`; agent-only ones still go only to their agent.

## When a skill belongs here

It uses something only one agent has: Claude-only frontmatter, an agent-specific tool name or command. If it could work in another agent as it is, put it in `core/`.

## Conventions

- **Prefix names** so they never collide with core skills: `cc-` for Claude Code. An agent's prefix is its `prefix` key in `targets.toml`; `nak new skill <name> --agent <agent>` creates the folder here and refuses a name without it.
- The subfolder name must match the agent's section name in `targets.toml`.

## How nak uses it

`nak` links `agents/<agent>/[<group>/]<skill>/` only into that agent's skills folder, by its name, and only if the skill is active. `nak new skill <name> --agent <agent> [--group <g>]` creates one.

## Adding or removing an agent

- **Add:** create `agents/<agent>/` (only if it needs skills of its own) and add a section to `targets.toml` (root README "Agents").
- **Remove:** `nak deprecate` its skills, delete its section from `targets.toml`, then `nak sync --prune` removes its links.

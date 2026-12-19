# agents/

Skills that only work in **one** agent, one subfolder per agent. (Custom agents, i.e. subagents, are not here; they live in `roles/`.)

```
agents/
├── claude/        # Claude Code only
├── codex/         # Codex only
└── antigravity/   # Antigravity only
```

Each subfolder holds skill folders in the same format as `core/` (`<skill>/SKILL.md`, optional `tests.yaml`, `scripts/`), at the top or in category folders at any depth (`agents/claude/frontend/cc-review/`), with the same rules as `core/README.md` "Category folders". A group such as `frontend/` covers matching skills in `core/` and in every `agents/<agent>/`; agent-only ones still go only to their agent.

## When a skill belongs here

It uses something only one agent has: Claude-only frontmatter, a Codex `agents/openai.yaml`, an agent-specific tool name or command. If it could work everywhere, put it in `core/`.

## Conventions

- **Prefix names** so they never collide with core skills: `cc-` (Claude Code), `cx-` (Codex), `ag-` (Antigravity). Each agent's prefix is its `prefix` key in `targets.toml`; `nak new skill <name> --agent <agent>` creates the folder here and refuses a name without it.
- The subfolder name must match the agent's section name in `targets.toml`.

## How nak uses it

`nak` links `agents/<agent>/[<group>/]<skill>/` only into that agent's skills folder, by its name, and only if the skill is active. `nak new skill <name> --agent <agent> [--group <g>]` creates one.

## Adding or removing an agent

- **Add:** create `agents/<agent>/` (only if it needs skills of its own) and add a section to `targets.toml`.
- **Remove:** `nak deprecate --agent <agent>` moves the whole subfolder into `deprecated/agents/` and drops it from `targets.toml`.

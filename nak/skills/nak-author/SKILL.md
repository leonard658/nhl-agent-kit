---
name: nak-author
description: Writes new content for the nhl-agent-kit with the user, through nak's own commands - a new skill, a hook (a script the agent app runs at a fixed point, such as before a shell command), or an MCP server entry. Use when the user wants to create or draft a skill of their own, add a hook or guard rule, or add an MCP server to their kit. Not for finding, importing, patching or forking other people's skills (that's skill-scout), and not for turning existing skills on and off.
---

# nak-author: write new skills, hooks and MCP servers for the kit

The kit is a git repo (the folder holding `targets.toml`) managed by the `nak` command. Every change starts with a `nak new ...` command, which checks the name and writes files nak can load. You fill in the content, then check it, then show the user the plan. Work in the kit repo. If `nak` isn't on PATH, stop and tell the user.

Pick the topic and read its guide before you start (`nak guide nak-author <topic>` prints it):

| The user wants | Topic |
| --- | --- |
| A skill of their own (instructions an agent follows) | `skill` |
| A rule that must always hold, run automatically (block a command, format after an edit, context at session start) | `hook` |
| An MCP server in every agent | `mcp` |

If what they want needs its own context, tool limits or a different model, it's a role (`roles/<name>.md`, see `roles/README.md`), not a skill. Never write a skill whose only job is starting a subagent.

## The same steps for every topic

1. Agree on the name and what it's for in one or two sentences. Ask only what you can't decide yourself.
2. Run the `nak new ...` command from the topic's guide. Never create these files by hand: the command checks the name is free and that the result loads.
3. Fill in the content, following the topic's guide.
4. Check it: `nak audit <path>` for anything with a script or shell command, and the topic's own check (`nak test` for a skill, `nak hook ... --sample` for a hook, `nak plan` for an MCP server). Report failures as they are.
5. Run `nak plan` and show the user the output. Run `nak apply --yes` only after they say to apply it.
6. Tell the user which files changed so they can commit them (one logical change per commit, message `<area>: <what changed>`, e.g. `core: add deploy-check`). Don't commit or push unless they ask.

## Rules

- Never edit `vendor/` (downloaded skills): use skill-scout's `nak patch` / `nak fork` instead.
- Never edit the agents' own folders (`~/.claude`, `~/.codex`, `~/.gemini`, `~/.agents`). nak writes those on `nak apply`.
- Never delete a skill; `nak deprecate <skill> --reason "..."` retires it.
- No secrets in the repo. Config holds environment variable names only.
- Skills in `core/` must work in every agent: no agent-specific tool names or syntax.

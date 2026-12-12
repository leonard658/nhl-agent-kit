# roles/

Custom agents (subagents): specialists the main agent hands work to. Each runs in its own context, with tools enforced by the agent app and optionally a different model. **This is the only place subagents are defined.**

## What goes here

One Markdown file per role:

```markdown
---
name: reviewer
description: Reviews diffs for bugs and risky changes. Use before committing. Give it the diff range and what the change is meant to do.
tools: [read, grep, glob]       # neutral names, mapped per agent in targets.toml
model: strong                   # neutral name, mapped per agent in targets.toml
skills: [fix-root-cause]        # skills this role uses (by name)
agents: [claude, codex]         # optional; default = every agent
---
You are a strict code reviewer. Never edit files.
Return at most 10 issues ranked by severity, each with file:line and a suggested fix.
```

## Skill or role?

If it needs enforced tool limits, its own context or a different model, it's a role. Otherwise it's a skill in `core/`. Never write a skill whose only job is starting a subagent.

## Writing a good role

A subagent is called like a tool: the main agent writes a brief, the role works alone, and only its final message comes back.

- **`description` is the tool documentation.** Say when to use it and what inputs the brief must include.
- **The brief is the only input.** The body should state what context it expects; the parent's conversation does not carry over.
- **The final message is the only output.** Ask for compact, structured results. For large output, write a file and return its path.

## How nak uses it

- Claude Code and Antigravity read Markdown custom agents. `nak` writes each one into `~/.claude/agents/` and `~/.gemini/config/agents/` with the neutral `tools` and `model` mapped through `targets.toml`. Antigravity also needs `subagent: true` and `mainAgent: false`, and has no model field.
- Codex reads TOML, so `nak` generates `~/.codex/agents/<name>.toml` (`name`, `description`, `model`, and the body as `developer_instructions`). Codex can't limit a role's tools: the role inherits the parent session's sandbox and approvals. Don't rely on `tools:` for safety in Codex.
- `nak` only treats `.md` files whose frontmatter has `name` and `description` as roles, so this README is ignored.

## Don't

- Don't use agent-specific tool or model names here; add mappings to `targets.toml` instead.
- Don't duplicate skill content in a role body; list the skill in `skills:`.

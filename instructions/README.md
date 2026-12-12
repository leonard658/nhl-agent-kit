# instructions/

Global instructions every agent gets in every session.

## What goes here

`global.md`: the single source of the instructions that would otherwise go in `~/.claude/CLAUDE.md`, `~/.codex/AGENTS.md` and Antigravity's global rules.

It is named `global.md`, not `AGENTS.md`, on purpose: the repo's root `AGENTS.md` is for agents working **on this repo**, and agents read any `AGENTS.md` they find while working in a folder.

## How nak uses it

`nak` writes each agent's global instructions file as a one-line import of `global.md` (e.g. `@~/nhl-agent-kit/instructions/global.md` for Claude Code), or as a generated copy where an agent can't import (Codex). Antigravity imports with `@[global](path)` in `~/.gemini/GEMINI.md`. Each agent's file and syntax are in `targets.toml`.

`global.md` is currently empty on purpose: the built-in prompts cover general behavior, so nothing is added until there's a rule worth loading into every session.

## This never replaces the built-in prompt

Each agent's tuned system prompt is built into the app. `global.md` only adds context **after** it. `nak` never sets anything that replaces or edits the built-in prompt (Claude Code's `--system-prompt` or output styles, Codex's `instructions` / `model_instructions_file`).

**Empty means untouched.** If `global.md` is empty or deleted, `nak` writes no `~/.claude/CLAUDE.md`, `~/.codex/AGENTS.md` or `~/.gemini/GEMINI.md`, and every agent runs exactly as shipped. If those files already exist, `nak` only adds or removes its own import line.

## Rules

- **Keep it short.** It loads into every session and competes with the tuned built-in prompt for attention. A few lines, not pages.
- **Prefer enforcement over prose.** A rule that can be a hook, a test, a lint or a role's tool limit goes there instead of here.
- Project-specific instructions belong in that project's repo, not here.

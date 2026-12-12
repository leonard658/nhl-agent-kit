# agents/claude/

Skills that only work in **Claude Code**. Linked into `~/.claude/skills/`.

- Prefix every skill name with `cc-`.
- Claude-only frontmatter (e.g. `allowed-tools`, `context: fork`) is fine here, not in `core/`.
- A skill here with the same name as a Claude Code bundled skill replaces it (shadowing). Prefer `builtins.toml` overrides unless you really want your own version.

See `agents/README.md` for the rules shared by all agent folders.

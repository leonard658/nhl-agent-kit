# agents/codex/

Skills that only work in **Codex**. Linked into `~/.agents/skills/`.

- Prefix every skill name with `cx-`.
- Codex-only metadata (e.g. `agents/openai.yaml` inside a skill) is fine here.
- `~/.agents/skills/` is a shared folder that other tools may also read, so keep these skills harmless if another agent loads them.
- Shadowing doesn't work in Codex: a skill with a built-in's name shows up twice. To replace a built-in, give yours a different name and disable the built-in in `builtins.toml`.

See `agents/README.md` for the rules shared by all agent folders.

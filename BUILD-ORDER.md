# Build order (temporary)

Working checklist for building the repo content before the `ak` package. The order follows the README Roadmap, so each `ak` phase has real files to read and test against. Delete this file once the content is built.

## Before starting

- [x] Check this Windows machine has Developer Mode on (needed for symlinks; otherwise `ak` must use `--copy`). **Off as of 2026-12-12**: symlink creation fails with "A required privilege is not held by the client". Turn it on, or `ak` needs `--copy` here.
- [x] Confirm Antigravity's real paths for skills, agents and hooks, and how it loads global instructions. (In `targets.toml`; `~/.gemini/GEMINI.md` and its `@[global](path)` import were tested live in item 1.)
- [x] Decide how to handle the `AGENTS.md` rules that need `ak test` / `ak audit` before committing, since `ak` doesn't exist yet. **Decided 2026-12-12:** real core skills wait until `ak` exists. Until then, only the `kit-canary` test skill is added, and its `tests.yaml` is run by hand in scratch projects.

## Order

1. [x] `targets.toml`: agent paths, tool name map, model name map. Claude Code and Antigravity were tested live in their real global folders.
   - [ ] **Codex is not tested live.** Its login had expired (`codex exec` returned 401 `invalid_refresh_token`). Run `codex login`, then check in a scratch project and in the global folders that Codex loads: a skill from `~/.agents/skills`, a role from `~/.codex/agents/<name>.toml` with `model = "gpt-5.6-luna"` / `"gpt-6-astra"`, and `~/.codex/AGENTS.md` as a generated copy.
   - [ ] `hooks` and `mcp` paths are not tested for any agent; test them with items 10 and 14.
2. [x] `instructions/global.md`: left empty on purpose, so every agent runs as shipped. Add lines only for a rule no hook, test or role can enforce.
3. [x] `core/kit-canary/`: a test skill for testing the rest of the build. Its `tests.yaml` passed 8/8 by hand in Claude Code and Antigravity (project-scope skill folders). Codex wasn't run because it's still signed out.
   - [ ] Deferred until `ak` exists: `core/help/` and `core/kit/` (they set the interface `ak list --library`, `ak show` and `/kit` must follow), 5–10 always-on core skills with `tests.yaml`, and a few library skills (needed to test `help` in Roadmap phase 2). Items 4–5 are folded into this one.
4. [-] (folded into 3)
5. [-] (folded into 3)
6. [ ] `profiles/*.txt` (optional)
7. [ ] `builtins.toml`
8. [ ] `permissions/<agent>.json` / `.toml`
9. [ ] `roles/reviewer.md`, then other roles
10. [ ] `hooks/`: `no-force-push.sh`, `format-on-edit.sh`, `hooks.yaml`
11. [ ] `hooks/`: `log-skill-use.sh`, `session-check.sh` (`session-check` calls `ak doctor --quick`)
12. [ ] `agents/<name>/` skills with `cc-` / `cx-` / `ag-` prefixes, only as they come up
13. [ ] `skills.lock`, `vendor/`, `patches/`: wait for `ak add`, which produces the content hashes
14. [ ] `mcp.yaml`, `plugins.toml` (optional, once more than a couple of servers are in use)
15. [ ] CI workflow (every check it runs is an `ak` command)

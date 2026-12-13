# Build order (temporary)

Working checklist for building `nak` (README Roadmap phase 1) and the test setup around it. Library content (real skills, roles, hooks, settings) waits until the framework works; `kit-canary` is the only skill until then. Delete this file once phase 1 is done.

## Before starting

- [x] Check this Windows machine has Developer Mode on (needed for symlinks; otherwise `nak` must use `--copy`). **Off as of 2026-12-12**: symlink creation fails with "A required privilege is not held by the client". Turn it on, or `nak` needs `--copy` here.
- [x] Confirm Antigravity's real paths for skills, agents and hooks, and how it loads global instructions. (In `targets.toml`; `~/.gemini/GEMINI.md` and its `@[global](path)` import were tested live.)
- [x] Decide how to handle the `AGENTS.md` rules that need `nak test` / `nak audit` before committing, since `nak` doesn't exist yet. **Decided 2026-12-12:** real core skills wait until `nak` exists. Until then, only the `kit-canary` test skill is added, and its `tests.yaml` is run by hand in scratch projects.

## Done: inputs nak reads

1. [x] `targets.toml`: agent paths, tool name map, model name map. Claude Code and Antigravity were tested live in their real global folders.
   - [ ] **Codex is not tested live.** Its login had expired (`codex exec` returned 401 `invalid_refresh_token`). Run `codex login`, then check that Codex loads: a skill from `~/.agents/skills`, a role from `~/.codex/agents/<name>.toml` with `model = "gpt-5.6-luna"` / `"gpt-6-astra"`, and `~/.codex/AGENTS.md` as a generated copy.
   - [ ] `hooks` and `mcp` paths are not tested for any agent yet.
2. [x] `instructions/global.md`: left empty on purpose, so every agent runs as shipped.
3. [x] `core/kit-canary/`: test skill. Replies `KIT-CANARY-OK kit-canary v1` when asked for the "kit canary check". Its `tests.yaml` passed 8/8 by hand in Claude Code and Antigravity.

## Now: the framework (Roadmap phase 1)

*Done when* `nak sync` makes `kit-canary` appear in all three agents and `nak undo` removes it again.

4. [x] Package skeleton: `pyproject.toml`, the `nak` command, `nak/cli.py` with `--json` on every command. Standard library only at runtime (`tomllib`, `argparse`). Every command from the README CLI reference parses and exits 3 ("not built yet") until it's built.
5. [x] Test setup, before any feature (34 fast tests pass, and 12/12 planted bugs are caught. Live: 10/10 in Claude Code and Antigravity, including the no-skill controls. Codex isn't wired up yet):
   - `NAK_HOME` (or `--home`) replaces `~` everywhere, so no test touches the real `~/.claude`, `~/.codex` or `~/.gemini`. A session guard fails the run if any real agent path changes (checked: a planted write failed the run).
   - Fast tests (pytest): fixtures build a fake repo and a fake home; check plans, writes and undo.
   - Live tests (opt-in, `pytest -m live`): run the real agent CLIs and use `kit-canary` to prove a skill actually loads.
   - [ ] Add Codex to `test_live_canary.py` after `codex login`. First inspect `codex exec --json` output for evidence that a skill loaded, such as a read of the installed `SKILL.md`, since it has a shell and can find the repo.
   - [ ] Open question for step 10: a live test of `nak sync` into a fake home loses the agents' sign-in, which lives in the real home. Options: Claude's `CLAUDE_CONFIG_DIR`, Codex's `CODEX_HOME` (Antigravity unknown), or sync into the real home and `nak undo` after.
6. [x] `nak/core/state.py`: load `targets.toml`, find skills, work out the active set. Read-only; returns errors (stop a plan) and warnings instead of raising, except for a missing or broken `targets.toml`. 53 tests (counting parametrized cases); 16/16 planted bugs caught.
7. [x] `profiles/default.txt` with just `kit-canary` (test input, not content).
8. [x] `nak/core/plan.py`: wanted links vs. current links → plan; apply, lock, journal, backups, `undo` (a stack). Link modes: symlink → junction (Windows without Developer Mode) → copy. Owns only links into the repo and marked copies; anything else is a conflict and left alone. 41 tests (each run in every mode the machine supports); 22/22 planted bugs caught.
   - [ ] Symlink mode is untested on this machine (Developer Mode is off); it runs on macOS/Linux and in CI.
   - [ ] Step 10 must confirm every agent follows a junction (Claude Code, Antigravity, Codex).
   - [x] `sync --prune`: apply records every skills folder it writes to (`~/.local/state/nak/folders.json`); `--prune` removes nak's own entries from folders no agent reads any more. Without it they're listed as a note.
9. [x] Commands: `list`, `show`, `plan`, `apply`, `undo`, `sync`, `enable`, `disable`, through `nak/core/ops.py`. `apply`/`sync` show the plan and ask (`--yes` to skip; required when not interactive). `enable`/`disable` edit `~/.config/nak/enabled`, touching only that skill's lines and adding none when the profile already gives the result. 31 command tests, including a real `git pull` from a local remote; 22/22 planted bugs caught. `list --builtin` waits for `builtins.toml`.
10. [ ] Phase 1 check: on this machine, `nak sync` → canary answers in Claude Code, Antigravity and Codex (after `codex login`); `nak undo` → it's gone.

## Later: library content (after phase 1)

- `core/help/`, `core/kit/`, 5–10 always-on core skills, a few library skills
- `profiles/*.txt` beyond `default.txt`
- `builtins.toml`
- `permissions/<agent>.json` / `.toml`
- `roles/reviewer.md`, then other roles
- `hooks/`: `no-force-push.sh`, `format-on-edit.sh`, `log-skill-use.sh`, `session-check.sh`, `hooks.yaml`
- `agents/<name>/` skills with `cc-` / `cx-` / `ag-` prefixes, only as they come up
- `skills.lock`, `vendor/`, `patches/` (produced by `nak add`)
- `mcp.yaml`, `plugins.toml` (optional)
- CI workflow (every check it runs is a `nak` command)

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
5. [x] Test setup, before any feature (now 166 fast tests; live 15/15 in Claude Code, Antigravity and Codex, including the no-skill controls):
   - `NAK_HOME` (or `--home`) replaces `~` everywhere, so no test touches the real `~/.claude`, `~/.codex` or `~/.gemini`. A session guard fails the run if any real agent path changes (checked: a planted write failed the run).
   - Fast tests (pytest): fixtures build a fake repo and a fake home; check plans, writes and undo.
   - Live tests (opt-in, `pytest -m live`): run the real agent CLIs and use `kit-canary` to prove a skill actually loads.
   - [x] Codex is in `test_live_canary.py`: `codex debug prompt-input` must list the skill under the project's folder, its first command must read the installed `SKILL.md`, and no command may touch the repo. It runs with a scratch `CODEX_HOME` holding only the sign-in.
   - [x] Live tests install the canary with `nak --home <temp project> apply`, so they also prove agents follow nak's links. Agents get an environment with every mention of the repo removed (Codex found the repo through `$env:PWD` and a variable holding the project folder's name, then read the skill file itself).
   - [x] The sign-in question is settled: the live suite uses project scope, and the user-scope check (step 10) syncs into the real home and undoes it.
6. [x] `nak/core/state.py`: load `targets.toml`, find skills, work out the active set. Read-only; returns errors (stop a plan) and warnings instead of raising, except for a missing or broken `targets.toml`. 53 tests (counting parametrized cases); 16/16 planted bugs caught.
7. [x] `profiles/default.txt` with just `kit-canary` (test input, not content).
8. [x] `nak/core/plan.py`: wanted links vs. current links → plan; apply, lock, journal, backups, `undo` (a stack). Link modes: symlink → junction (Windows without Developer Mode) → copy. Owns only links into the repo and marked copies; anything else is a conflict and left alone. 41 tests (each run in every mode the machine supports); 22/22 planted bugs caught.
   - [ ] Symlink mode is untested on this machine (Developer Mode is off); a Mac or Linux machine running `nak-check-real-home` covers it.
   - [x] Junctions, checked live: Claude Code and Codex discover skills through them; **Antigravity's discovery skips them** (with a copy its first action is reading `SKILL.md`; with a junction it searches the disk first). `targets.toml` marks it `junctions = false`, and nak copies into its folder instead.
   - [x] `sync --prune`: apply records every skills folder it writes to (`~/.local/state/nak/folders.json`); `--prune` removes nak's own entries from folders no agent reads any more. Without it they're listed as a note.
9. [x] Commands: `list`, `show`, `plan`, `apply`, `undo`, `sync`, `enable`, `disable`, through `nak/core/ops.py`. `apply`/`sync` show the plan and ask (`--yes` to skip; required when not interactive). `enable`/`disable` edit `~/.config/nak/enabled`, touching only that skill's lines and adding none when the profile already gives the result. 31 command tests, including a real `git pull` from a local remote; 22/22 planted bugs caught. `list --builtin` waits for `builtins.toml`.
10. [x] Phase 1 check on this machine (2026-12-13): `nak apply` into the real home → kit-canary loaded from the user-scope folder in Claude Code, Antigravity and Codex, each proven from its own event stream → `nak undo` → gone in all three, and the real skill folders are identical to before (30/30 checks).
   - [x] The check is in the repo: `nak-check-real-home` (`nak/check_real_home.py`, evidence rules shared with the live tests in `nak/liveproof.py`). Passed on this machine 29/29.
   - [ ] Second machine (another Windows PC): paste the README's "New machine setup" prompt into an agent there; it clones, installs, and runs `nak-check-real-home`. Later also a Linux VPS or Mac, which will exercise symlink mode.
   - [ ] Codex hooks are parsed but didn't fire in a test (phase 6).

### Added after the phase 1 check

11. [x] Signing in is optional, and sign-in status is visible. Each agent's `auth` command in `targets.toml` (no model call; exit 0 = signed in). `nak/core/status.py` + `ops.agents()` + `nak agents`: installed / signed in / signed out / unknown, skills linked out of active. `nak-check-real-home` and the live tests skip agents that aren't installed or signed in (`--require-all` to insist). 12 tests; 10/10 planted bugs caught.
    - [ ] Phase 3: the TUI's Agents tab shows `ops.agents()` (designed in README "Interface").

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

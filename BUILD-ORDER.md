# Build order (temporary)

Working checklist for building the whole `nak` framework (README Roadmap phases 1–8) before any library content. Real skills, roles, hooks and settings wait until the framework is done. Every phase is built and proven with small **test fixtures** in the style of `kit-canary` (named `kit-*`, narrow descriptions, marked as fixtures), never real content. Delete this file once the framework is done.

> **Claude Code only since 2026-12-30.** Codex and Antigravity support was removed to keep the tool simple; commit `7c586ab` is the last one with it (README "One agent for now"). Everything below is history and is left as it was written, so it still names all three. Open items that were only about Codex or Antigravity are closed as *dropped*.

## Before starting

- [x] Check this Windows machine has Developer Mode on (needed for symlinks; otherwise `nak` must use `--copy`). **Off as of 2026-12-12**: symlink creation fails with "A required privilege is not held by the client". Turn it on, or `nak` needs `--copy` here.
- [x] Confirm Antigravity's real paths for skills, agents and hooks, and how it loads global instructions. (In `targets.toml`; `~/.gemini/GEMINI.md` and its `@[global](path)` import were tested live.)
- [x] Decide how to handle the `AGENTS.md` rules that need `nak test` / `nak audit` before committing, since `nak` doesn't exist yet. **Decided 2026-12-12:** real core skills wait until `nak` exists. Until then, only the `kit-canary` test skill is added, and its `tests.yaml` is run by hand in scratch projects.

## Done: inputs nak reads

1. [x] `targets.toml`: agent paths, tool name map, model name map. Claude Code and Antigravity were tested live in their real global folders.
   - [x] *Dropped (Claude Code only).* **Codex is not tested live.** Its login had expired (`codex exec` returned 401 `invalid_refresh_token`). Run `codex login`, then check that Codex loads: a skill from `~/.agents/skills`, a role from `~/.codex/agents/<name>.toml` with `model = "gpt-5.6-luna"` / `"gpt-6-astra"`, and `~/.codex/AGENTS.md` as a generated copy.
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
   - [x] *Dropped (Claude Code only).* Codex hooks are parsed but didn't fire in a test (phase 6).

### Added after the phase 1 check

11. [x] Signing in is optional, and sign-in status is visible. Each agent's `auth` command in `targets.toml` (no model call; exit 0 = signed in). `nak/core/status.py` + `ops.agents()` + `nak agents`: installed / signed in / signed out / unknown, skills linked out of active. `nak-check-real-home` and the live tests skip agents that aren't installed or signed in (`--require-all` to insist). 12 tests; 10/10 planted bugs caught.
    - [x] Phase 3: the TUI's Agents tab shows `ops.agents()`; since 2026-12-30 the Launch tab says it instead.

## Next: the rest of the framework (Roadmap phases 2–8)

Each phase follows the same pattern as phase 1: fast tests in a fake home, mutation checks, and a live proof in the real agents where the feature reaches them. Fixtures only.

**Phase 2: context control.** *Done when* an agent finds and follows a library skill through `help` without it being linked.

Already there from phase 1: `nak show`, `nak list --library`, `~/.config/nak/profile` read by `state.load`, `nak list` printing the profile.

Spike (2026-12-14), checked live before building `nak run`:
- Claude Code 2.1.316: `--add-dir <dir>` loads `<dir>/.claude/skills` under plain names; `--settings '{"skillOverrides":{"<name>":"off"}}'` hides a skill. Both for that session only. **Add and remove work.**
- Codex 0.153.4: `-c 'skills.config=[{name="<name>",enabled=false}]'` drops a skill for that session (`codex debug prompt-input` confirmed). Adding needs another `CODEX_HOME` (a copy of the sign-in), so **remove only**. Codex's `-p` profile layers config, not skills.
- Antigravity 1.5.30: no documented setting for skills. **Not supported**; `nak run` refuses instead of switching globally.

Steps (one commit each, fast tests + planted-bug checks for every code step):
1. [x] `state.load(profile=...)`; `ops.profiles()` / `ops.set_profile()`; `nak profile [<name>]`: no name lists profiles and marks the current one; with a name it checks the profile loads without errors, writes `~/.config/nak/profile`, prints the plan and says to run `nak apply`. Notes that `nak undo` reverts links, not the choice.
2. [x] `nak list --library` tags agent-only skills (`(claude only)`); `nak show --json` adds `dir` (absolute skill folder, for its `scripts/` and `references/`).
3. [x] Fixtures: `core/kit-library-probe` (library-only, marker `KIT-LIBRARY-PROBE-OK kit-library-probe v1`), `profiles/kit-narrow.txt` (help only: remove-only switch) and `profiles/kit-swap.txt` (kit-library-probe only: add + remove).
4. [x] `core/help/SKILL.md` + `tests.yaml` (framework machinery); added to `profiles/default.txt`.
5. [x] `nak/core/session.py` + `targets.toml` `session` key + `ops.run()` + `nak run <agent> [--profile X] [--dry-run] [-- agent args]`. Session set = profile's active set; compared with what nak has linked in the agent's folder now. Claude: extra skills linked into `~/.local/state/nak/run/<profile>/.claude/skills` + `--add-dir`, removals via `--settings`. Codex: removals via `-c`; adding refuses. Antigravity: refuses unless nothing differs.
6. [x] Live proof `nak/test_live_help.py`: per agent, `help` linked and `kit-library-probe` not; the event stream must show `help` loaded, `nak list --library`, then `nak show kit-library-probe`, then the marker, with no tool call naming the repo. Control: `help` disabled → no `nak show`, no marker for Claude and Codex; Antigravity (no tool limits) found `nak` on PATH by itself, so the rule requires help loaded *before* `nak list` and its control only checks the rule never credits help. `nak` reached through a shim (inside the workspace for Codex, whose sandbox user can't read the rest of `%TEMP%`); nak's config and state moved out of the workspace.
   - [ ] `nak` is not on PATH on this machine yet (venv install). `help` can't work in real sessions until it is: add `.venv/Scripts` to the user PATH, or `pipx install -e .`.
   - [x] *Dropped (Claude Code only).* Not checked: whether Codex's `-c skills.config=[...]` replaces or adds to `[[skills.config]]` entries in the user's own config.toml (nak run would drop the user's own disables for that session if it replaces them).
   - [ ] `nak run` is proven in print mode (`-p`, `debug prompt-input`); an interactive session was not driven by a test.
   - [x] Session folders named by a hash of exactly what they hold, set up incrementally under nak's lock, pruned after 30 days unused (2026-12-14). 9 new tests; 13/13 planted bugs caught; step 5's 18 re-run, 18/18.
   - [x] *Dropped (Claude Code only).* Phase 5 candidate: Codex all-linked mode (every skill linked, extras hidden by nak-written `[[skills.config]]` in config.toml, a profile's skills enabled with `-c`). First prove `-c skills.config` adds to the file's entries instead of replacing them (`codex debug prompt-input`).

**Decision (2026-12-14): a profile holds a whole session setup, not just skills.** Skills, MCP servers, tool limits, and later anything else a session can be given. `nak run` and the TUI launcher apply whatever a profile holds, each part through that agent's per-session launch flags, and refuse what an agent can't do for one session (never switching globally). Plan:
- Profile format grows from `profiles/<name>.txt` (skills only) to `profiles/<name>.toml` with one section per kind (`skills`, `mcp`, `tools`). `.txt` keeps working as skills-only, so nothing breaks.
- Each kind gets a spike before it's built, like skills did: which flags each agent takes for one session, checked live. Starting points to verify: Claude Code `--mcp-config` / `--strict-mcp-config`, `--allowedTools` / `--disallowedTools`; Codex `-c mcp_servers.<name>...`, sandbox and approval flags (it can't limit a role's tools); Antigravity `--settings`, `--sandbox`.
- MCP lands with phase 8 (`mcp.yaml` defines the servers; a profile picks them), tool limits with phase 6 (same neutral tool names as roles). Each adds a `session_*` key per agent in `targets.toml` and a section to `nak/core/session.py`; the session folder hash covers everything the session gets.

**Phase 3 note (from 2026-12-14):** the TUI gets a launcher: pick an agent and a profile, or tick individual skills for a one-off set (later also MCP servers and tool limits, as those land), and start the agent. Needs `nak run` to take an ad-hoc set (e.g. `--with a,b --without c`; the hash-named folders already fit), and the TUI to hand the terminal to the agent (Textual's `App.suspend()`) and come back when it exits. Unsupported combinations (Codex adding, Antigravity anything) are greyed out with the reason from `ops.run(..., dry_run=True)`.
7. [x] Live proof `nak/test_live_run.py`: Claude with `kit-swap` (library probe present and used, kit-canary and help gone); Codex with `kit-narrow` (kit-canary gone, help present) and `kit-swap` refused; Antigravity refused.
8. [x] Docs: root README (Profiles, CLI reference, `nak run`, setup: `nak` must be on PATH for `help`), `profiles/`, `core/`, `nak/` READMEs, `targets.toml` comments.
9. [x] Proof artifact: every test, planted bug and live run from this phase (https://claude.ai/artifact/75aqR2b8JBFgHhQFzgwciN, private).

**Phase 3: TUI.** *Done when* a skill toggled in the TUI (also over SSH) appears in that machine's agent, and the launcher starts an agent with the chosen set.

**Keep it simple (Nicky, 2026-12-14):** first iteration is plain and functional: stock Textual widgets, default theme, no polish. Nicky refines the TUI after the whole framework is built. Don't spend effort on looks, extra views or shortcuts beyond the steps below.

Decisions: Textual is an optional extra (`pip install nak[tui]`, pinned to the tested version); core and CLI stay standard-library only, and bare `nak` without it prints how to install it. SSH and tmux are proven in WSL (Ubuntu 22.04) as the "server", over `ssh localhost`; this also covers symlink mode from phase 1.

Steps (one commit each, fast tests + planted-bug checks for every code step):
1. [x] `ops.preview(changes)`: a plan for pending on/off changes without writing anything; `ops.apply_changes(preview)` writes `~/.config/nak/enabled` and applies under one lock, refusing if the file or folders changed since the preview, and puts the file back if applying fails. `state.load(enabled=...)`, `plan.apply_locked`. `nak enable` / `disable` unchanged (same line editing). 23 tests; 17/17 planted bugs caught.
2. [x] `nak run <agent> [--profile X] --with a,b --without c`: one-off sets on top of a profile (or the machine's set); shown as profile `custom`. Unknown names refused. 15 tests; 12/12 planted bugs caught.
3. [x] `ops.history()` (journal entries for the History tab), `ops.save_profile(name)` (current active set → `profiles/<name>.txt`, refuses to overwrite), `ops.fingerprint()` (mtimes of profiles, skills folders and nak's config files, for refresh). 30 tests; 17/17 planted bugs caught.
4. [x] `nak/tui/` app skeleton: Textual extra in `pyproject.toml`, bare `nak` opens it, install hint without Textual; refresh when `ops.fingerprint()` changes (poll every 2 s). Textual 8.2.8.
5. [x] Tabs: Agents (`ops.agents()`), Skills (skills × agents table; space toggles a pending change, enter shows `SKILL.md`), pending plan shown before `a` applies / `esc` discards, Profiles (list, switch, save current), History (journal, `u` undoes). Each tab focuses its table when it opens.
6. [x] Launch tab: agent + profile or ticked skills; unsupported combinations greyed with the reason from `ops.run(..., dry_run=True)`; runs the agent inside `App.suspend()` and refreshes after. Tested with a fake agent program that records its arguments.
7. [x] `core/kit/SKILL.md` + `tests.yaml` (`/kit` bridge: with arguments runs the nak command; without, opens a tmux popup when inside tmux, else says to run `nak`). README: tmux binding. In the default profile. Live: 22/22 (Claude and Antigravity expand a typed `/kit` themselves, so the evidence there is following kit's instructions, with controls). A first live run caught kit leading Codex to the library (`nak show`); kit's text fixed.
8. [x] Tests: Textual Pilot in a fake home for every tab and key (async tests via `asyncio.run`, no extra plugin). Live: Pilot ticks `kit-library-probe` and applies; each signed-in agent must use it. 22 Pilot tests; 29/30 planted bugs caught (1 was redundant code, removed). Live: TUI tick reached Claude, Codex and Antigravity; controls clean. Full live suite 64/64 on latest attempts (help's Codex control and Antigravity's permission check flaked once each, passed on retry).
9. [ ] WSL proof: nak + Textual + one signed-in agent in Ubuntu; TUI over `ssh localhost` inside tmux toggles a skill and the agent sees it; popup binding opens; symlink mode tests run.
   - [x] In WSL (2026-12-14): Python 3.12 (uv, no sudo), nak + Textual; full fast suite on Linux 344 passed (symlink mode runs, junction tests skip); TUI driven by keystrokes in tmux toggled kit-library-probe and the symlinks landed; README popup binding opened the TUI on an attached client.
   - [ ] Needs Nicky: `sudo apt install openssh-server` and an agent signed in inside WSL, then the same drive over `ssh localhost` and the agent using the skill. Keys inside the popup weren't sent (tmux can't from a script).
10. [x] Docs (root README Interface + CLI reference, `nak/README.md`) and the proof artifact, like phase 2. Proof page: phase3-proof (link in the final message).

**Decisions for phases 4–8 (Nicky, 2026-12-14):**
- All of 4–8, plugins included.
- PyYAML becomes a runtime dependency.
- Building and live proofs use scratch homes only (`CLAUDE_CONFIG_DIR`, `CODEX_HOME`, project scope). One real-home check (apply, prove, undo) at the end, run only after Nicky approves its plan.
- An agent that can't do a feature after a live spike is marked unsupported: nak refuses with the reason, `targets.toml` and the README record it, and the phase counts as done for the other agents.
- Hook scripts are `.py` or `.sh`; nak picks the runner. Fixtures and nak's own hooks are Python. `log-skill-use` and `session-check` are framework, built now.
- Snapshots are local (`~/.local/state/nak/snapshot.json`). No `state/` in the repo, no Machines tab.
- CI is GitHub Actions on Linux with no secrets (works in a fork as-is), run on pushes that touch framework paths, plus weekly.
- Forkable later, option C: one repo now. Framework (`nak/`, `core/help`, `core/kit`, `kit-*` fixtures) stays separable from content, so a split into a nak package plus a content repo stays mechanical.
- `nak update` commits and doesn't push.
- Hidden Unicode and a lock-hash mismatch always block. Other audit findings need confirmation (`--yes`). A failing `nak test` blocks unless `--force`.
- One proof page at the end. Live proofs for each new feature, plus one full live run at the end.
- Two design changes: roles are generated per agent (neutral tool and model names must be mapped), not linked. Hooks run through `python -m nak hook <name> --agent <id>`, which runs the script and turns its exit code into that agent's block convention.

**Phase 4: vendor pipeline + testing.** *Done when* `nak update` shows diff, audit and tests before applying, and a planted hidden character is caught.
1. [x] PyYAML runtime dependency.
2. [x] `skills.lock` read/write (`nak/core/lock.py`; adds `owner` and optional `track`). The lock's `agents` list limits linking. Content hash over a skill's files with line endings normalized, so Windows and Linux checkouts hash the same.
3. [x] `nak audit <skill> | <folder> | --vendor`: findings marked block / confirm / info. Its first run found literal invisible characters in nak's own source (an editor had written escapes as characters); fixed, and a test keeps `nak/`, `core/` and `profiles/` clean.
   - Block: hidden Unicode; hash mismatch with the lock.
   - Confirm: scripts, shell commands in the instructions, network calls, pipe-to-shell, base64, eval, writes outside the folder, shipped hooks, keys that replace a system prompt.
4. [x] `nak add <repo> --skill <path> [--agents a,b] [--ref R] [--owner o]`: clone into `~/.cache/nak/repos/`, audit, copy into `vendor/<owner>/<skill>`, write the lock, commit.
5. [x] `nak outdated`: `current` / `behind` (commits touching the skill's folder only) / `path_gone` / `source_gone`; follows `track`.
6. [x] `nak update <skill>`: diff, audit, `nak test` on the new version in a scratch project; on confirm, copy, reapply `patches/<skill>.patch` (`git apply`; clean stop if it fails), update the lock, commit.
7. [x] `nak test <skill> [--agent X]`: `tests.yaml` through `nak/liveproof.py` with controls, in a scratch project.
8. [x] `nak deprecate <skill> --reason [--replaced-by]` (moves it, writes `DEPRECATED.md`, swaps profiles); `nak deprecate --agent <name>` (moves `agents/<name>/`, drops its `targets.toml` section as text); `nak restore`; `nak list --deprecated` with date, reason, replacement.
9. [x] Fixtures: a local git repo as upstream (in the fast tests); planted hidden characters (U+200B on add, U+2066/U+2069 on update) blocked before anything is written or tested. Live (`nak/test_live_nak_test.py`): `nak test kit-canary` passes in Claude Code, Codex and Antigravity (each prompt plus the control), and a deliberately wrong `tests.yaml` fails in all three.
   - Fast tests: 15 lock, 46 audit, 24 nak test, 37 vendor, 19 deprecate/restore. Planted bugs: 12/12 lock, 22/22 audit (2 redundant checks removed), 18/18 nak test (1 redundant), 23/23 vendor (2 redundant), 12/12 deprecate/restore.

**Phase 5: built-in policy.** *Done when* a bundled skill set to `off` disappears and other settings keys are unchanged.
1. [x] Spike (2026-12-14): Claude Code 2.1.316 with a scratch `CLAUDE_CONFIG_DIR` (a copy of `.credentials.json`) honours `skillOverrides` (`off` drops it from the init event's skills; `user-invocable-only` keeps it listed). Codex 0.153.4: `[[skills.config]] name = …, enabled = false` in the user `config.toml` drops a system skill (a `path` to its `SKILL.md` works too, a folder path doesn't), and `[skills.bundled] enabled = false` works in the user file. Antigravity 1.5.30: no skills in its init event, no setting; unsupported.
2. [x] File steps in the plan (`nak/core/files.py`, wants from `nak/core/wants.py`): a writer turns a file's current text into its new text; the plan shows them; apply backs up and journals; undo restores. Claude: JSON merge of nak's keys only. Codex: a block nak owns in `config.toml`, validated with `tomllib`. What nak owns is recorded so it removes only its own.
3. [x] `builtins.toml` (`targets.toml` `builtins` key per agent), `nak list --builtin` (applied / pending), plan text "take effect in new sessions" and a "(restart: new sessions)" note in the TUI's plan panel.
4. [x] Live (`nak/test_live_builtins.py`, scratch `CLAUDE_CONFIG_DIR` / `CODEX_HOME`): `simplify` leaves Claude Code's session and `imagegen` leaves Codex's, the user's other keys unchanged; after `nak undo` the files are byte-identical and both are listed again.
   - Fast tests: 21 files, 17 builtins. Planted bugs: 35/35 (files, plan, wants, CLI; 2 placeholders not counted).

**Phase 6: roles + hooks.** *Done when* a fixture role runs read-only in Claude Code and Antigravity, runs in Codex, and a fixture hook blocks a command in each agent.
1. [x] Profiles as `profiles/<name>.toml` (`skills`, `tools`, `mcp` lists); `.txt` still works; `.txt` + `.toml` of one name is an error; `nak deprecate` / `restore` edit a `.toml` skills list in place (refusing if the result wouldn't parse to the expected list).
2. [x] Roles generated per agent (`nak/core/roles.py`: md for Claude and Antigravity, toml for Codex) with a nak marker; `targets.toml` `role_tools` / `role_extra`; notes on the step where an agent can't honour tools or model. Fixture `roles/kit-reader.md`.
3. [x] Spike (2026-12-14): Codex runs a hook only once it's trusted (`[hooks.state]` trusted hash, set from `/hooks`); with the trust bypassed a `^Bash$` PreToolUse hook fired and blocked. Claude Code: exit 2 blocks. Antigravity: `{"decision":"deny"}` on stdout blocks; project scope `.agents/hooks.json` and `.agents/agents/`; `GEMINI_HOME` is not honoured. Claude Code on Windows also has a `PowerShell` tool.
4. [x] `hooks/hooks.yaml` with neutral events mapped per agent in `targets.toml` (`hooks_format`, `hook_events`, `hook_block`, `hook_trust`); `nak hook` runner (neutral payload, per-agent block convention, fails open); vendor hooks are never wired unless listed. `log-skill-use` (Claude Code only), `session-check`, and the `kit-block` fixture (off by default).
5. [x] `permissions/<agent>.*` merged as-is (Claude JSON key by key, Codex TOML into nak's blocks; Antigravity not documented, skipped); prompt-replacing keys stop the plan. Codex blocks now put top-level keys at the top of `config.toml` and are checked to parse to exactly the user's settings plus nak's (found while testing: a top-level key appended after the user's last table would have silently moved into it).
6. [x] A profile's `tools` in `nak run`: Claude Code `--tools` (plus `Skill`); Codex and Antigravity refuse.
   - Fast tests: 11 roles, 19 hooks, 17 permissions/profiles, 3 session tools (plus gap tests). Planted bugs: 43/43 (1 placeholder not counted). Also found: a fast test (`nak test` in test_cli) had been starting a real signed-in Antigravity; it now can't, and the suite runs in ~80 s instead of ~3 min.

**Phase 7: instructions, project scope, doctor.** *Done when* CI passes on a clean container.
1. [x] `instructions/global.md`: an import line (Claude Code `@<path>`, Antigravity `@[global](<path>)`), a marked block in Codex's `AGENTS.md` (the user's own text stays); empty writes nothing and takes nak's parts out. Live (`nak/test_live_instructions.py`): all three follow it, and none does in the control.
2. [x] `[project]` items (`nak/core/project.py`, nearest `.git` up from the current folder, never above home): skills in `nak list`, everything (skills, roles, MCP, hooks, instructions) in the TUI's Context tab. Never written.
3. [x] Local snapshot after each apply and undo (`~/.local/state/nak/snapshot.json`; agent versions recorded by a full `nak doctor`, since running every CLI on each apply made the suite 5x slower); `nak doctor [--quick | --ci]` (`nak/core/doctor.py`); `session-check` uses `doctor --quick`; plain Context tab.
4. [x] GitHub Actions (`.github/workflows/ci.yml`; Linux; kit-path pushes, weekly, manual): fast tests, `doctor --ci` with Claude Code and Codex installed and signed out (spike: both list linked skills without a sign-in), sync drift check, vendor audit, weekly `outdated` opening or commenting on an issue. First run green on a clean runner (588 tests; Claude Code 2.1.347 and Codex 0.177.4 listed all 3 linked skills). Docker Desktop wasn't running here, so the clean runner is the container proof.
5. [x] README: local snapshots instead of `state/` (folder removed), no Machines tab; a "Forking" section listing framework vs content.
   - Fast tests: 22 doctor/instructions/project. Planted bugs: 21/21.

**Phase 8: MCP + plugins.**
1. [x] `mcp.yaml` writers (`nak/core/mcp.py`): Claude Code through its CLI as command steps (`nak/core/commands.py`: journaled, undone by the inverse command, since `~/.claude.json` is a busy state file), Codex `[mcp_servers]` in nak's block, Antigravity `mcp_config.json`; env var names only (secret-looking `env` refused); only nak's servers removed; `approve` for Codex (`exec` refuses MCP calls otherwise) and Claude (`permissions.allow`).
2. [x] Fixture `mcp/kit-echo.py` (standard-library MCP server). Live (`nak/test_live_mcp_plugins.py`): Claude Code and Codex return its marker after `nak apply` and lose it after `nak undo`; Antigravity (project `.agents/mcp_config.json`, since its file can't be moved) calls it; controls clean.
3. [x] A profile's `mcp` in `nak run` (spiked live: Claude Code `--mcp-config`, Codex `-c mcp_servers…`); Antigravity refuses.
4. [x] `plugins.toml` through each agent's plugin CLI (`nak/core/plugins.py`; marketplaces before plugins, removed after). Live with a local fixture marketplace: Claude Code's session lists `kit-plugin:kit-plugin-probe` after apply and not after undo; Codex lists `kit-plugin-probe` the same way. Antigravity's `agy plugin install` only writes the real home: fast tests only, plus the real-home check.
5. [x] doctor: MCP servers that need a one-time sign-in (url without token_env; their live sign-in state isn't readable without running each agent), plugin skills that clash with the kit's names; MCP rows in the Context tab (no separate tab, keeping the TUI plain).
   - Fast tests: 20 MCP/plugins + 2 doctor. Planted bugs: 21/21.

**End:** one full live run, the proof page, then the real-home check after Nicky approves its plan.

**TUI: the remaining tabs (2026-12-23).** Roles, Plugins, Built-ins, Updates and Deprecated, as thin views over `core.ops` (still plain: stock widgets, default theme).
1. [x] `ops.roles()` (per agent: the file nak writes, its tools, enforced or not, applied / pending / changed) and `ops.plugins()` (installed / pending / unknown / blocked, plus `extra`: installed but not declared). Fast tests in `nak/core/test_roles.py` and `test_mcp.py`.
2. [x] The audit, test and update-candidate text moved from `cli.py` to `nak/core/report.py`, so the CLI and the TUI show the same report.
3. [x] Tabs. Roles (`enter`: the role and each agent's file), Plugins (`enter`: the install and uninstall commands), Built-ins (read-only), Updates (`nak outdated` in a worker; `enter` checks diff, audit and optionally tests (`t`), then takes after a confirm, with a second confirm if the tests failed; `d` deprecates a skill gone upstream), Deprecated (`u` restores; `d` on Skills deprecates). No delete anywhere.
4. [x] Fix: worker results and the status line target the main screen even while a dialog is open (`app.main`, `app.from_worker`), are dropped if the app has closed, and the 2 s poll waits while a dialog is open. Before the fix, a sign-in check that finished behind a dialog crashed the app.
   - Fast tests: `nak/tui/test_tui_tabs.py`, 12 Pilot tests (local upstream for Updates: take, cancel, blocked, failing tests, refused take, not behind). Planted bugs: 23/23 (22 on the first run; the miss, a temp copy kept after a refused take, now has its own test).
   - Live: `test_tui_plugins_tab_installs_through_claude`. The tab shows a fixture plugin pending, `a` installs it through the real `claude plugin` CLI into a scratch config, a Claude session lists `kit-plugin:kit-plugin-probe`, and History's `u` uninstalls it.
   - Not built yet: restart badges, Skills test results and fuzzy search, MCP sign-in status, profile compare, git log in History, token estimates in Context.

**Profiles only, and what a session has (2026-12-29).** Replaces the per-machine list and one-off sets of phases 1–3 (`~/.config/nak/enabled`, `nak enable <skill>`, `nak run --with / --without`, `ops.preview` / `apply_changes`): daily use is a profile and an agent.
1. [x] A profile is the only skill list: `ops.set_in_profile`, `ops.apply_shown`. Tests in `nak/core/test_profile_edit.py`.
2. [x] `nak run --contents` / `ops.session_contents` (`nak/core/contents.py`): every skill and tool the session would have, reported by the agent. Fast tests with fake agents; live with Claude Code 2.1.358 and Codex.
3. [x] TUI opens on Launch (last agent and profile, contents on the right); one line for unapplied changes, `a` shows the plan and asks.
4. [x] Launch walks through what an agent needs first (`ops.launch_setup`): switch the profile, apply, with a confirm each.
5. [ ] `nak/test_live_help.py`'s control still calls `nak disable help`, which no longer exists; it needs a profile without `help`.
6. [ ] Later, if missed: add one skill to a single launch from the Launch tab.

**Claude Code only (2026-12-30).** The Launch checklist of the step above (switch the whole machine's profile because Codex can't add a skill for one session) showed that per-agent differences made the tool confusing.
1. [x] Codex and Antigravity removed from `targets.toml`, `nak/`, tests, CI, `agents/` and the docs. Kept: `targets.toml` describes the agent, the core loops over its sections, and the `two_agents` fixture tests that with a made-up second agent.
2. [x] TUI for one agent: no agent picker, no Agents tab (Launch says when Claude Code isn't installed or signed in), no per-agent columns, no setup checklist. Any profile starts without applying.
3. [ ] Tried on Nicky's Windows machine, then put on main.

## Later: library content (after the framework)

- 5–10 always-on core skills, a few library skills (`core/help` and `core/kit` are framework, built in phases 2 and 3)
- `profiles/*.txt` beyond `default.txt`
- `builtins.toml`
- `permissions/<agent>.json` / `.toml`
- `roles/reviewer.md`, then other roles
- `hooks/`: `no-force-push.sh`, `format-on-edit.sh`, `log-skill-use.sh`, `session-check.sh`, `hooks.yaml`
- `agents/<name>/` skills with `cc-` / `cx-` / `ag-` prefixes, only as they come up
- `skills.lock`, `vendor/`, `patches/` (produced by `nak add`)
- `mcp.yaml`, `plugins.toml` (optional)
- CI workflow (every check it runs is a `nak` command)

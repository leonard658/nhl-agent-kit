# nak/

The `nak` tool: a Python package with one core and two front-ends, a CLI and a terminal UI (Textual).

## Layout

```
nak/
├── core/
│   ├── state.py      # reads repo + agent folders → one in-memory model
│   ├── status.py     # which agents are installed and signed in (the `auth` command in targets.toml)
│   ├── session.py    # nak run: a profile's skills for one session (launch flags)
│   ├── contents.py   # nak run --contents: everything a session would have, as the agent reports it
│   ├── ops.py        # every command's logic; the CLI and TUI call only this
│   ├── plan.py       # builds the pending plan (links + file steps); apply, lock, journal, undo
│   ├── files.py      # file steps: nak's own keys, generated files and lines in agents' files
│   ├── wants.py      # what the repo wants in agents' files (settings, roles, hooks, instructions, MCP)
│   ├── lock.py       # skills.lock read/write and the content hash
│   ├── vendor.py     # nak add / outdated / update / patch / fork (mirror, export, patch, diff, take, commit)
│   ├── audit.py      # security checks (hidden Unicode, scripts, network, hooks, hashes)
│   ├── skilltest.py  # nak test: runs agents headless against tests.yaml (rules in liveproof.py)
│   ├── retire.py     # nak deprecate / restore
│   ├── roles.py      # roles/*.md -> generated agent files
│   ├── hooks.py      # hooks.yaml -> settings.json hooks; the nak hook runner
│   ├── project.py    # [project] items of the repo you're in (read-only)
│   ├── doctor.py     # nak doctor and the local snapshot
│   ├── commands.py   # command steps: changes through an agent's own CLI, undone by the inverse
│   ├── mcp.py        # mcp.yaml -> claude mcp commands; per-session servers
│   ├── plugins.py    # plugins.toml -> claude plugin commands
│   ├── bundled.py    # skills nak ships (nak/skills/): list, show, guide, reserved names
│   ├── author.py     # nak new scaffolds (commit nothing); nak author's topics and opening prompts
│   └── yamltext.py   # text edits to hooks.yaml / mcp.yaml that keep comments; checked, rolled back on error
├── skills/           # skills nak ships; package data, never linked (see bundled.py)
├── cli.py            # argparse → core.ops
├── liveproof.py      # how a skill is proven loaded from Claude Code's event stream
└── tui/              # Textual app → core.ops
```

## Rules

- **Only `core/` touches disk** or calls the `claude` CLI. The CLI and TUI call `core.ops` and nothing else, so they can never behave differently.
- **Every change goes through a plan.** Build the plan, show it, then apply. No direct writes from ops.
- **What's shown is what's applied (TUI).** `ops.apply_shown(plan)` works the plan out again under nak's lock and refuses (`stale_plan`) if it isn't the one shown.
- **Profiles are the only skill list.** `ops.set_in_profile(name, on, profile)` edits one skill's line in the profile's file, keeping comments and line endings; it refuses to drop a skill that comes from a group line.
- **TUI helpers.** `ops.history()` (journal entries, which one `nak undo` reverts next), `ops.save_profile(name)` (the current profile's skills as a new `profiles/<name>.txt`; never overwrites), `ops.last_launch()` (what `nak run` last started here), `ops.session_contents(agent, profile)` (everything a session would have, as the agent reports it), `ops.fingerprint()` (file times and names of everything nak shows; the TUI polls it to refresh).
- **Back up before writing** any agent's own file; record every apply in the journal so `nak undo` works.
- **Merge, never overwrite** agent settings files; touch only keys `nak` owns. Every write to an agent's own file is a file step (`files.py`) in one of three shapes: JSON keys and list items (what nak set is recorded in `~/.local/state/nak/owned.json`, itself written as a step so undo restores it), a generated file carrying a marker line, or one line in a text file. A value the user set is never overwritten (conflict); one nak set but the user changed is left alone and released. `wants.py` turns the repo (`builtins.toml`, roles, hooks, permissions, instructions, MCP approvals) into those wants, for each agent in `targets.toml`. A broken input stops the whole plan, and then no file steps are shown.
- **Never replace an agent's built-in system prompt.** Writers have no code path for Claude Code's `--system-prompt` or output styles. `audit` flags the settings key in any config `nak` merges; `doctor` warns if one is set on the machine.
- **Empty `instructions/global.md` = write nothing** to `~/.claude/CLAUDE.md`. An existing file gets only `nak`'s import line added or removed.
- **Command steps never reach the real home under `NAK_HOME`.** An agent CLI nak runs (`commands.py`) must be pointed into `NAK_HOME` by its env (`CLAUDE_CONFIG_DIR`); `_run_all` refuses any that isn't (`real_home`).
- **Only remove what `nak` added** (links pointing into the repo, copies with its `.nak-copy` marker, servers and hooks it recorded).
- **Every command supports `--json`.**
- **Skills nak ships live in `nak/skills/`.** Each is a normal skill folder (`SKILL.md`, `tests.yaml`, optional `references/`), agent-neutral. They are never in `State.skills`, so plans, profiles, enable and deprecate never see them; `ops.find_skill` adds them to `show`, `audit` and `test`, and `list_skills` adds them to the library. A repo skill or role that takes one of their names is an error (`reserved_name`).

## Adding an agent

1. Add its section to `targets.toml`: paths, name maps, and one value per mechanism key.
2. The mechanism keys (`MECHANISMS` in `state.py`) name the shapes nak knows; each has one value today, Claude Code's. If the new agent works differently, add a value there and branch on `agent.config["<key>"]` in the module that does it (`wants.py`, `session.py`, `contents.py`, `mcp.py`, ...), not a module per agent. `state.load` refuses a value nothing implements.
3. Give it a runner in `skilltest.RUNNERS` (how to run one prompt and read the evidence that a skill loaded, in `liveproof.py`) and in `check_real_home.PROOFS`. Without one, `nak test` skips it.
4. The TUI shows the first agent only, on purpose. A second one needs a choice on Launch and a decision on what the tables show.

Tests use the `two_agents` fixture (`conftest.py`): a made-up `[other]` agent that is only a copy of `[claude]` with other paths. It keeps per-agent links, `agents:` limits, prefixes and `--prune` working. Commit `7c586ab` has the code that supported Codex and Antigravity.

## Development

Install for daily use with `pipx install -e .` from the repo root. For development, use a project venv:

```
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[test]"     # .venv/bin/python on macOS/Linux
.venv/Scripts/python -m pytest                       # fast tests only
.venv/Scripts/python -m pytest -m live               # run the real Claude Code
```

Runtime needs only the standard library and PyYAML (for `tests.yaml`, hooks, MCP and role frontmatter); Textual is the optional TUI extra. Tests live next to the code they test (`nak/core/test_paths.py` tests `nak/core/paths.py`).

**Every path goes through `nak/core/paths.py`.** `NAK_HOME` (or `--home`) replaces `~`, and `NAK_REPO` (or `--repo`) points at another checkout. Never call `Path.home()` or `expanduser()` anywhere else, or the test isolation below breaks.

**Tests can't touch the real `~/.claude`.** `nak/conftest.py` gives every test a fake home (`NAK_HOME`, `HOME` and `USERPROFILE` all point into a temp folder). As a second guard, it fingerprints every real path named in `targets.toml` before the run, recursively: names, file sizes, modification times, link targets (symlinks and junctions) and, for single files, content hashes. It fails the run if any of them changed and prints each entry that changed, before and after. Folder sizes are not compared: on Windows a folder's reported size changes with caching (4096 to 0) when nothing was written, which once caused a false alarm. `~/.claude/skills/synced` is skipped because Claude Code rewrites it on its own. Fixtures: `two_agents` (see above), `fake_home`, `fake_repo` (real `targets.toml`, `kit-canary`, empty `global.md`, `profiles/default.txt`), `nak` (runs the CLI in-process), `real_env`.

**Live tests** (`@pytest.mark.live`, skipped by default) run the real `claude` CLI with the real environment, because it keeps its sign-in in the real home. `test_live_canary.py` installs `kit-canary` with nak itself (`nak --home <temp project> apply --yes`) and runs its `tests.yaml`. With the temp project as nak's home, `~/.claude/skills` lands exactly on Claude Code's project-scope folder, so the test also proves it follows nak's links. If Claude Code is missing or signed out, the tests skip.

A live test never trusts the reply alone. An agent with a shell can search the disk, find this repo and read the skill file itself; Claude Code did that with no skill installed. Each case reads the event stream (`--output-format stream-json`) and requires evidence that the skill came from its skill folder. Claude Code gets only the `Skill` tool (`--tools Skill --strict-mcp-config`), its init event must list the skill, and a `Skill` call must name it.

No tool call may name this repo, in any slash style. Every skill also gets a control run without it, which must not trigger or print the marker. The run gets an empty stdin and an environment with every mention of this repo removed. The process tree is killed when the run is over (`kill_tree`), since killing an npm `.cmd` shim doesn't end what it started.

`test_live_help.py` proves the library-only `kit-library-probe` is found through `help` (`help_chain` in `liveproof.py`: help loaded, `nak list --library`, then `nak show`, no direct read of the skill file, marker in the reply), runs `help`'s `tests.yaml`, and a control with `help` off. **It still describes three agents and calls the removed `nak disable help`, so it fails until it's rewritten.** `test_live_run.py` starts Claude Code through `python -m nak run ...` with `kit-swap` (only the probe listed, and used) and `kit-narrow` (kit-canary hidden). `NAK_LIVE_LOGS=<dir>` keeps event streams.

**Real-home check.** `nak-check-real-home` (or `python -m nak.check_real_home`) is the phase 1 check for a real machine: it pulls, refuses unless the plan only creates new links with `kit-canary` among them (the default profile's `help` comes along; any update, removal or conflict is refused), shows the plan and asks, applies, proves Claude Code loads the skill from its user-scope folder (same rules as the live tests, in `nak/liveproof.py`), always undoes, and confirms the skills folder matches the snapshot taken before. It refuses to start if Claude Code isn't installed and signed in. `--yes` skips the question, `--no-pull` skips `git pull`, `--logs <dir>` keeps the event stream.

**Sign-in status.** `nak/core/status.py` runs the `auth` command from `targets.toml` (no model call; exit 0 = signed in), with a 20 s limit; a CLI that isn't on PATH is "not installed", an auth check that doesn't answer is "unknown". `nak agents` shows it, and the TUI's Launch tab uses the same `ops.agents()` (in a background thread, since the check can take seconds).

**TUI.** `nak/tui/app.py` (Textual, the optional `nak[tui]` extra, pinned in `pyproject.toml` and `cli.TUI_VERSION`). It calls `core.ops` only; it never writes a file itself. Skill toggles call `ops.set_in_profile`; `a` shows the plan in a confirm screen and applies it with `ops.apply_shown`. Every refusal from ops shows in the status line as `[code] message` (markup is off there, since messages contain `[`). It polls `ops.fingerprint()` every 2 s and reloads when it changes. Hooks / MCP toggles call `ops.set_entry_enabled` (a file edit, like `nak enable --hook`), `n` calls `ops.new_*` or `ops.author`, and `p` / `P` / `f` call the same `ops.patch_*` / `ops.fork*` as the CLI, each with a confirm screen showing the diff and audit. Roles, Plugins and Built-ins are read-only views (`ops.roles()`, `ops.plugins()`, `ops.builtins()`); their files are the source and `a` applies them. Updates runs `ops.outdated()` and `ops.update_check` in worker threads and takes with `ops.vendor_take`; Deprecated calls `ops.restore`, and `d` on Skills `ops.deprecate`. Text both front-ends show (audit, test and update-candidate reports) lives in `nak/core/report.py`. Worker results go through `app.from_worker` and `app.main(...)`, which reach the main screen even while a dialog is open, and the 2 s poll waits while a dialog is open. `Launch` lists `ops.session_contents` in a worker thread (asked again only when the profile or repo changes; `nak/tui/conftest.py` replaces it in tests, so they never start the real Claude Code) and runs `ops.run` inside `App.suspend()` (`app.hand_over`, which tests replace, because a headless test app can't suspend). Bare `nak` refuses `--json` (exit 2) and a non-terminal (exit 1), and says how to install Textual if it's missing. Tests: `nak/tui/test_tui.py` drives every tab (`test_tui_author.py` the Hooks and MCP tabs, `n`, and `p` / `P` / `f` against a local upstream, `test_tui_tabs.py` Roles, Plugins (fake plugin CLI), Built-ins, Updates (local upstream: take, cancel, blocked, failing tests) and Deprecated) with Textual's Pilot in a fake home (async bodies run with `asyncio.run`, no plugin); the Launch test starts a fake `claude` on PATH that records its arguments. Live: `nak/tui/test_live_tui.py` switches to the `kit-swap` profile in the TUI, applies it, and the real Claude Code must load `kit-library-probe` (control: the default profile).

**CLI contract.** Exit codes: 0 ok, 1 error, 2 bad usage, 3 command not built yet. With `--json`, output is `{"ok": true, "command": ..., "data": ...}` or `{"ok": false, "command": ..., "error": {"code": ..., "message": ...}}`. Global options work before or after the command. Core raises `CoreError(code, message)` (`nak/core/errors.py`); the CLI turns it into exit 1. Commands call `nak/core/ops.py` only and format its result: `--json` prints the data, otherwise a short text form. Warnings go to stderr.

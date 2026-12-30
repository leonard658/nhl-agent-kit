# nak/

The `nak` tool: a Python package with one core and two front-ends, a CLI and a terminal UI (Textual).

## Layout

```
nak/
├── core/
│   ├── state.py      # reads repo + agent folders → one in-memory model
│   ├── status.py     # which agents are installed and signed in (each agent's `auth` command)
│   ├── session.py    # nak run: a profile's skills for one session (flags per agent)
│   ├── contents.py   # nak run --contents: everything a session would have, as the agent reports it
│   ├── ops.py        # every command's logic; the CLI and TUI call only this
│   ├── plan.py       # builds the pending plan (links + file steps); apply, lock, journal, undo
│   ├── files.py      # file steps: nak's own keys, blocks, generated files and lines in agents' files
│   ├── wants.py      # what the repo wants in agents' files (builtins.toml, later roles, hooks, ...)
│   ├── lock.py       # skills.lock read/write and the content hash
│   ├── vendor.py     # nak add / outdated / update / patch / fork (mirror, export, patch, diff, take, commit)
│   ├── audit.py      # security checks (hidden Unicode, scripts, network, hooks, hashes)
│   ├── skilltest.py  # nak test: runs agents headless against tests.yaml (rules in liveproof.py)
│   ├── retire.py     # nak deprecate / restore, for skills and agents
│   ├── roles.py      # roles/*.md -> generated per-agent files
│   ├── hooks.py      # hooks.yaml -> agents' hook configs; the nak hook runner
│   ├── project.py    # [project] items of the repo you're in (read-only)
│   ├── doctor.py     # nak doctor and the local snapshot
│   ├── commands.py   # command steps: changes through an agent's own CLI, undone by the inverse
│   ├── mcp.py        # mcp.yaml -> each agent's MCP config; per-session servers
│   ├── plugins.py    # plugins.toml -> each agent's plugin commands
│   ├── bundled.py    # skills nak ships (nak/skills/): list, show, guide, reserved names
│   ├── author.py     # nak new scaffolds (commit nothing); nak author's topics and opening prompts
│   └── yamltext.py   # text edits to hooks.yaml / mcp.yaml that keep comments; checked, rolled back on error
├── skills/           # skills nak ships; package data, never linked (see bundled.py)
├── cli.py            # argparse → core.ops
├── liveproof.py      # how a skill is proven loaded from each agent's event stream
└── tui/              # Textual app → core.ops
```

## Rules

- **Only `core/` touches disk** or calls agents' own CLIs. The CLI and TUI call `core.ops` and nothing else, so they can never behave differently.
- **Every change goes through a plan.** Build the plan, show it, then apply. No direct writes from ops.
- **What's shown is what's applied (TUI).** `ops.apply_shown(plan)` works the plan out again under nak's lock and refuses (`stale_plan`) if it isn't the one shown.
- **Profiles are the only skill list.** `ops.set_in_profile(name, on, profile)` edits one skill's line in the profile's file, keeping comments and line endings; it refuses to drop a skill that comes from a group line.
- **TUI helpers.** `ops.history()` (journal entries, which one `nak undo` reverts next), `ops.save_profile(name)` (the current profile's skills as a new `profiles/<name>.txt`; never overwrites), `ops.last_launch()` (what `nak run` last started here), `ops.session_contents(agent, profile)` (everything a session would have, as the agent reports it), `ops.fingerprint()` (file times and names of everything nak shows; the TUI polls it to refresh).
- **Back up before writing** any agent's own file; record every apply in the journal so `nak undo` works.
- **Merge, never overwrite** agent settings files; touch only keys `nak` owns. Every write to an agent's own file is a file step (`files.py`) in one of four shapes: JSON keys and list items (what nak set is recorded in `~/.local/state/nak/owned.json`, itself written as a step so undo restores it), a marked block in a TOML file (validated with `tomllib`; a clash is a conflict), a generated file carrying a marker line, or one line in a text file. A value the user set is never overwritten (conflict); one nak set but the user changed is left alone and released. `wants.py` turns the repo (`builtins.toml`, and later roles, hooks, permissions, instructions and MCP) into those wants, using `targets.toml` keys to know how each agent takes each kind. A broken input stops the whole plan, and then no file steps are shown.
- **Never replace an agent's built-in system prompt.** Writers have no code path for Claude Code's `--system-prompt` / output styles or Codex's `instructions` / `model_instructions_file`. `audit` flags these keys in any config `nak` merges; `doctor` warns if one is set on the machine.
- **Empty `instructions/global.md` = write nothing** to `~/.claude/CLAUDE.md` or `~/.codex/AGENTS.md`. Existing files get only `nak`'s import line added or removed.
- **Command steps never reach the real home under `NAK_HOME`.** An agent CLI nak runs (`commands.py`) must be pointed into `NAK_HOME` by its env (`CLAUDE_CONFIG_DIR`, `CODEX_HOME`). One that can't be (`agy plugin`) is a conflict in the plan, and `_run_all` refuses it as a last guard (`real_home`).
- **Only remove what `nak` added** (links pointing into the repo, copies with its `.nak-copy` marker, servers and hooks it recorded).
- **Every command supports `--json`.**
- **Skills nak ships live in `nak/skills/`.** Each is a normal skill folder (`SKILL.md`, `tests.yaml`, optional `references/`), agent-neutral. They are never in `State.skills`, so plans, profiles, enable and deprecate never see them; `ops.find_skill` adds them to `show`, `audit` and `test`, and `list_skills` adds them to the library. A repo skill or role that takes one of their names is an error (`reserved_name`).

## Adding an agent

Add its section to `targets.toml`. Agent-specific behaviour is chosen by keys there (`builtins`, `session_add`, `project_skills`, ...), each naming one of the shapes `wants.py`, `session.py` and `skilltest.py` know. A new shape means a new value for that key and its code in that module, not a module per agent.

## Development

Install for daily use with `pipx install -e .` from the repo root. For development, use a project venv:

```
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[test]"     # .venv/bin/python on macOS/Linux
.venv/Scripts/python -m pytest                       # fast tests only
.venv/Scripts/python -m pytest -m live               # also run the real agents
```

Runtime needs only the standard library and PyYAML (for `tests.yaml`, hooks, MCP and role frontmatter); Textual is the optional TUI extra. Tests live next to the code they test (`nak/core/test_paths.py` tests `nak/core/paths.py`).

**Every path goes through `nak/core/paths.py`.** `NAK_HOME` (or `--home`) replaces `~`, and `NAK_REPO` (or `--repo`) points at another checkout. Never call `Path.home()` or `expanduser()` anywhere else, or the test isolation below breaks.

**Tests can't touch the real agent folders.** `nak/conftest.py` gives every test a fake home (`NAK_HOME`, `HOME` and `USERPROFILE` all point into a temp folder). As a second guard, it fingerprints every real path named in `targets.toml` before the run, recursively: names, file sizes, modification times, link targets (symlinks and junctions) and, for single files, content hashes. It fails the run if any of them changed and prints each entry that changed, before and after. Folder sizes are not compared: on Windows a folder's reported size changes with caching (4096 to 0) when nothing was written, which once caused a false alarm. `~/.claude/skills/synced` is skipped because Claude Code rewrites it on its own. Real paths that an agent's own CLI writes but no `targets.toml` key names (`~/.gemini/config/plugins`, `import_manifest.json`) are guarded too (`GUARD_EXTRA`). Fixtures: `fake_home`, `fake_repo` (real `targets.toml`, `kit-canary`, empty `global.md`, `profiles/default.txt`), `nak` (runs the CLI in-process), `real_env`.

**Live tests** (`@pytest.mark.live`, skipped by default) run the real agent CLIs with the real environment, because agents keep their sign-in in the real home. `test_live_canary.py` installs `kit-canary` with nak itself (`nak --home <temp project> apply --yes`) and runs its `tests.yaml` in Claude Code, Antigravity and Codex. With the temp project as nak's home, `~/.claude/skills` and `~/.agents/skills` land exactly on Claude Code's and Codex's project-scope folders, so the test also proves each agent follows nak's links. Antigravity reads project-scope `.agents/skills` (the folder nak fills for Codex, with a junction), so its cases install with `--mode copy`, which is what it gets in a real home. A missing CLI skips; a signed-out agent fails with its own error.

A live test never trusts the reply alone. An agent with a shell can search the disk, find this repo and read the skill file itself; Claude Code and Codex both did that with no skill installed. Each case reads the agent's own event stream and requires evidence that the skill came from its skill folder:
- **Claude Code** (`--output-format stream-json`) gets only the `Skill` tool (`--tools Skill --strict-mcp-config`). Its init event must list the skill, and a `Skill` call must name it.
- **Antigravity** (`--output-format stream-json`) can't be limited to certain tools. Its **first** tool call must be `read_file` on the installed `SKILL.md`. A read that comes after a listing or search means its discovery missed the skill; that is how we found it skips junctions.
- **Codex** (`codex exec --json`) runs with a scratch `CODEX_HOME` holding only a copy of the sign-in (deleted afterwards), because it can't be kept out of the real `~/.agents/skills` (it ignores `HOME`/`USERPROFILE`). `codex debug prompt-input` (no model call) must list the skill under the project's `.agents/skills`, and its **first** shell command must read the installed `SKILL.md`, with `name: kit-canary` in the output. Codex writes Windows paths with doubled backslashes, so paths are compared after collapsing slashes.

For every agent, no tool call may name this repo, in any slash style. Every agent also runs a control with no skill installed, which must not trigger or print the marker; if Codex finds kit-canary installed for real in `~/.agents/skills`, its control skips. Agents get an empty stdin (Antigravity waits for input otherwise) and an environment with every mention of this repo removed: in control runs Codex found the repo through `$env:PWD` and through a variable holding the project folder's name, then read the skill file directly.

`codex exec` on Windows can stay alive after the turn ends (a leftover background command), and killing the `codex.cmd` launcher doesn't end `codex.exe`. The test reads events on a thread, stops at `turn.completed`, enforces its time limit even if Codex prints nothing, and kills the whole process tree (`taskkill /T /F`).

**Phase 2 live tests.** `test_live_help.py` proves each agent finds the library-only `kit-library-probe` through `help` (`help_chain` in `liveproof.py`: help loaded from its skill folder, `nak list --library`, then `nak show`, no direct read of the skill file, marker in the reply), runs `help`'s `tests.yaml`, and a control with `help` disabled. `nak` reaches the agents through a shim on PATH. Codex's elevated Windows sandbox can't read a temp folder outside the workspace, so Codex's shim sits in the project. nak's own config and state are moved out of the workspace after install, because Antigravity explored them in a control run. Help must be loaded before `nak list`: Antigravity, which can't be tool-limited, found `nak` on PATH by itself in a control, so its control only checks the rule never credits help (Claude's and Codex's controls must not reach the library at all). `NAK_LIVE_LOGS=<dir>` keeps each run's event stream and a summary. `test_live_run.py` starts agents through `python -m nak run ...`: Claude with `kit-swap` (only the probe listed, and used), Claude with `kit-narrow` (kit-canary hidden), Codex with `kit-narrow` (`codex debug prompt-input` without kit-canary, control with it), and the refusals.

**Real-home check.** `nak-check-real-home` (or `python -m nak.check_real_home`) is the phase 1 check for a real machine: it pulls, refuses unless the plan only creates new links with `kit-canary` among them (the default profile's `help` comes along; any update, removal or conflict is refused), shows the plan and asks, applies, proves each agent loads the skill from its user-scope folder (same rules as the live tests, in `nak/liveproof.py`), always undoes, and confirms the agents' skills folders match the snapshot taken before. Signing in is optional: agents that aren't installed or signed in are skipped (NOTE lines), and the check passes if every agent it ran passed and at least one did; `--require-all` makes a skipped agent a failure. `--yes` skips the question, `--no-pull` skips `git pull`, `--logs <dir>` keeps each agent's event stream. The live tests skip signed-out agents the same way.

**Sign-in status.** `nak/core/status.py` runs each agent's `auth` command from `targets.toml` (no model call; exit 0 = signed in) in parallel, with a 20 s limit; a CLI that isn't on PATH is "not installed", an auth check that doesn't answer is "unknown". `nak agents` shows it, and the TUI's Agents tab uses the same `ops.agents()` (in a background thread, since each check can take seconds).

**TUI.** `nak/tui/app.py` (Textual, the optional `nak[tui]` extra, pinned in `pyproject.toml` and `cli.TUI_VERSION`). It calls `core.ops` only; it never writes a file itself. Skill toggles call `ops.set_in_profile`; `a` shows the plan in a confirm screen and applies it with `ops.apply_shown`. Every refusal from ops shows in the status line as `[code] message` (markup is off there, since messages and Codex commands contain `[`). It polls `ops.fingerprint()` every 2 s and reloads when it changes. Hooks / MCP toggles call `ops.set_entry_enabled` (a file edit, like `nak enable --hook`), `n` calls `ops.new_*` or `ops.author`, and `p` / `P` / `f` call the same `ops.patch_*` / `ops.fork*` as the CLI, each with a confirm screen showing the diff and audit. Roles, Plugins and Built-ins are read-only views (`ops.roles()`, `ops.plugins()`, `ops.builtins()`); their files are the source and `a` applies them. Updates runs `ops.outdated()` and `ops.update_check` in worker threads and takes with `ops.vendor_take`; Deprecated calls `ops.restore`, and `d` on Skills `ops.deprecate`. Text both front-ends show (audit, test and update-candidate reports) lives in `nak/core/report.py`. Worker results go through `app.from_worker` and `app.main(...)`, which reach the main screen even while a dialog is open, and the 2 s poll waits while a dialog is open. `Launch` shows `ops.launch_setup`'s steps when the agent isn't ready for the profile, and otherwise lists `ops.session_contents` in a worker thread (asked again only when the agent, profile or repo changes; `nak/tui/conftest.py` replaces it in tests, so they never start a real agent) and runs `ops.run` inside `App.suspend()` (`app.hand_over`, which tests replace, because a headless test app can't suspend). Bare `nak` refuses `--json` (exit 2) and a non-terminal (exit 1), and says how to install Textual if it's missing. Tests: `nak/tui/test_tui.py` drives every tab (`test_tui_author.py` the Hooks and MCP tabs, `n`, and `p` / `P` / `f` against a local upstream, `test_tui_tabs.py` Roles, Plugins (fake plugin CLI), Built-ins, Updates (local upstream: take, cancel, blocked, failing tests) and Deprecated) with Textual's Pilot in a fake home (async bodies run with `asyncio.run`, no plugin); the Launch test starts a fake agent program on PATH that records its arguments. Live: `nak/tui/test_live_tui.py` switches to the `kit-swap` profile in the TUI, applies it, and each real agent must load `kit-library-probe` (control: the default profile).

**CLI contract.** Exit codes: 0 ok, 1 error, 2 bad usage, 3 command not built yet. With `--json`, output is `{"ok": true, "command": ..., "data": ...}` or `{"ok": false, "command": ..., "error": {"code": ..., "message": ...}}`. Global options work before or after the command. Core raises `CoreError(code, message)` (`nak/core/errors.py`); the CLI turns it into exit 1. Commands call `nak/core/ops.py` only and format its result: `--json` prints the data, otherwise a short text form. Warnings go to stderr.

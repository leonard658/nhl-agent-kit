# nhl-agent-kit

One git repo that holds every skill, custom agent, hook and setting for Claude Code, kept the same on every machine. Other agents can be added back later (see [One agent for now](#one-agent-for-now)).

A small Python tool, `nak`, connects the repo to Claude Code. It links skills into the folder it reads, writes its settings, and shows the whole setup in a terminal UI.

> **Status:** the framework (phases 1–8) is built and was proven live on one Windows machine (2026-12-14). It was then cut down to Claude Code only (2026-12-30, see [One agent for now](#one-agent-for-now)). Phase 3's SSH check (a Linux server with a signed-in agent) is still open. See [Roadmap](#roadmap), `BUILD-ORDER.md` and [Not proven yet](#not-proven-yet).

---

## Contents

- [Why](#why)
- [New machine setup](#new-machine-setup)
- [One agent for now](#one-agent-for-now)
- [How it works](#how-it-works)
- [Repo layout](#repo-layout)
- [Agents](#agents)
- [Skills](#skills)
- [Keeping context lean](#keeping-context-lean)
- [Roles (custom agents)](#roles-custom-agents)
- [Hooks](#hooks)
- [Commands and permissions](#commands-and-permissions)
- [Built-in skills](#built-in-skills)
- [Downloaded skills](#downloaded-skills)
- [Deprecated skills](#deprecated-skills)
- [Project scope](#project-scope)
- [Global instructions](#global-instructions)
- [MCP servers and plugins](#mcp-servers-and-plugins)
- [Interface](#interface)
- [CLI reference](#cli-reference)
- [Testing skills](#testing-skills)
- [Backups and undo](#backups-and-undo)
- [CI](#ci)
- [Gotchas](#gotchas)
- [Roadmap](#roadmap)
- [Prior art](#prior-art)
- [Forking](#forking)
- [Not proven yet](#not-proven-yet)

---

## Why

- **One source of truth.** Every skill lives here once. Claude Code gets links, never copies.
- **New agents stay cheap.** The agent is described by a section of `targets.toml`, and the core takes it from there.
- **Lean context.** Only a small active set loads into a session. Everything else stays in a library the agent can browse on demand.
- **Everything in one place.** My skills, downloaded skills, custom agents, hooks, and the policy for Claude Code's built-in skills.
- **Same setup everywhere.** A fresh machine needs a clone and one command.
- **Rules in code, not prose.** Following the Inverse Pyramid of Trust: anything that can be enforced by a hook, a tool limit or a test is, rather than written as an instruction.

---

## New machine setup

Works on Windows, macOS and Linux. You need git, Python 3.12 or newer, and Claude Code installed and signed in, to paste the prompt into.

```text
Set up nhl-agent-kit on this machine. Work step by step and show me each command's output.

1. Check the prerequisites: git and Python 3.12 or newer. Stop if Python is older
   than 3.12.
2. Clone https://github.com/leonard658/nhl-agent-kit into ~/nhl-agent-kit (on Windows,
   %USERPROFILE%\nhl-agent-kit). If it's already there, run `git pull` in it instead.
3. Install the nak CLI from that folder:
   - If pipx is available: `pipx install -e '~/nhl-agent-kit[tui]'` (adds `nak` and
     `nak-check-real-home` to PATH; `[tui]` adds Textual for the TUI, leave it out for the CLI only).
   - Otherwise make a venv in the repo: `python -m venv .venv`, then
     `.venv/Scripts/python -m pip install -e '.[tui]'` (`.venv/bin/python` on macOS/Linux),
     and use `.venv/Scripts/nak` / `.venv/bin/nak` for every nak command below.
     The help skill runs `nak` from inside Claude Code, so it must be on PATH: ask me
     before adding the venv's Scripts (bin) folder to my user PATH.
   Confirm with `nak --version`, then run `nak agents`: Claude Code should show as
   installed and signed in.
4. Run the phase 1 check: `nak-check-real-home`. It pulls, shows a plan that only adds
   new links (the kit-canary test skill and help), asks before applying, proves Claude Code loads kit-canary from its
   skills folder, then undoes everything and confirms the folder is unchanged.
   Answer its question only after showing me the plan. Report every FAIL line.
5. Run `nak plan` and show me the output. Only after I approve, run `nak apply`.
6. Finish with a summary: `nak agents` (installed, signed in, skills linked), the
   check's result, and anything left to do.

Rules: never edit files inside ~/nhl-agent-kit, and never edit ~/.claude
by hand; nak makes every change there. Ask before changing anything else.
```

On Windows without Developer Mode, nak links skills with directory junctions (no admin rights needed). After it applies, `nak doctor` checks the setup; MCP sign-in and the TUI popup join this prompt as they're built (see [Roadmap](#roadmap)).

---

## One agent for now

nak supports Claude Code only. It used to support Codex and Antigravity too; what differed between them made the tool confusing (Codex can't add a skill for one session, so picking a profile could mean switching the whole machine), so they were taken out until the tool is settled with one agent.

**Commit `7c586ab` is the last one with all three.** Its `targets.toml`, `nak/`, `agents/`, tests and docs hold everything that was removed: `git show 7c586ab:targets.toml`, or `git diff 7c586ab -- nak` for the code. What was proven there, by its own README:

- **Codex** (live): skills linked into `~/.agents/skills`, a library skill found through `help`, per-session hiding of skills (not adding), roles as generated TOML files (their tools can't be limited), hooks once trusted in `/hooks`, MCP servers and system-skill settings in `config.toml`, a generated `~/.codex/AGENTS.md`, plugins through its CLI.
- **Antigravity** (live, mostly in project scope): copied skills (it skips junctions), `help`, roles with tool limits, hooks, the instructions include; its MCP call was attempted, not completed. It can't change skills for one session. Its plugin commands were only checked in fast tests.

**What was kept so an agent can be added back:** each agent is a section of `targets.toml`; the core loops over those sections; `agents/<agent>/` with a name prefix holds one agent's own skills; `agents:` lists in `hooks.yaml`, `mcp.yaml`, role files and `skills.lock` limit an entry to some agents. The fast tests run part of the core with a second, made-up agent to keep this true. See [Agents](#agents).

**On a machine where the older version was applied**, `nak sync --prune` removes the links it made for Codex and Antigravity, the hook entries and MCP servers it added to their JSON files, and its import line in `~/.gemini/GEMINI.md`. Three things are left for you to delete by hand: nak's block (`# >>> nak` … `# <<< nak`) in `~/.codex/config.toml`, its block in `~/.codex/AGENTS.md`, and files marked `generated by nak` in `~/.codex/agents/` and `~/.gemini/config/agents/`.

---

## How it works

```
upstream repos ──nak update (diff + audit)──▶ vendor/
                                               │
   core/  agents/  roles/  hooks/  vendor/  config files
                       │
                 nak sync / apply
       (symlinks + settings merge + generated files)
                       │
                  Claude Code
                       │
   mid-session: help skill ─▶ nak list / nak show ─▶ any library skill
```

Skills flow one way. Downloads come into `vendor/` through a reviewed update. Then everything flows from the repo into Claude Code through `nak`. Mid-session, an agent can read any library skill through the `help` skill without anything being linked.

---

## Repo layout

```
~/nhl-agent-kit/
├── core/                 # my skills, agent-neutral, any agent can use them
│   ├── help/SKILL.md     # the catalog skill, always on
│   ├── kit/SKILL.md      # /kit bridge to nak
│   ├── fix-root-cause/   # + tests.yaml per skill
│   └── frontend/         # optional category folders, any depth
│       └── frontend-design/
├── agents/
│   └── claude/           # my Claude-only skills
├── roles/                # custom agents (subagents), one .md each
├── hooks/                # hook scripts + hooks.yaml
├── permissions/          # permission settings, merged as-is
├── vendor/               # downloaded skills, committed, never edited
│   └── <owner>/<skill>/
├── patches/              # small local tweaks to vendor skills
├── deprecated/           # retired skills, never linked
├── profiles/             # named active sets for the main session
├── instructions/
│   └── global.md         # global instructions for every session
├── targets.toml          # where the agent looks; tool/model name maps
├── builtins.toml         # policy for Claude Code's built-in skills
├── skills.lock           # source, commit, content hash per vendor skill
├── mcp.yaml              # MCP servers (later)
├── plugins.toml          # plugin declarations (later)
├── README.md             # this file: the full design
├── AGENTS.md             # rules for agents working ON this repo
├── CLAUDE.md             # one line: @AGENTS.md
└── nak/                  # the CLI + TUI (Python package)
    └── skills/           # skills nak ships (nak-author, skill-scout), never linked
```

**Every folder has its own `README.md`** saying what the folder is for, what goes in it, its conventions, how `nak` uses it, and what not to do. Read a folder's README before changing anything in it, and update the README when a convention changes. The root `AGENTS.md` tells agents working on this repo to do exactly that.

`nak` never treats these READMEs as content: it links only skill folders that contain a `SKILL.md`, reads roles only from `.md` files whose frontmatter has `name` and `description`, reads hooks only from `hooks.yaml`, and reads profiles only from `.txt` files.

| Path | Owner | Edited by | Notes |
| --- | --- | --- | --- |
| `core/` | me | me | Must not assume a specific agent |
| `agents/<name>/` | me | me | Prefix names (e.g. `cc-`) to avoid collisions |
| `roles/` | me | me | One Markdown file per custom agent |
| `hooks/` | me | me | Scripts + `hooks.yaml` |
| `vendor/` | third party | `nak add` / `update` / `patch` / `fork` only | `nak fork` into `core/` to change much |
| `patches/` | me, through `nak patch` | `nak patch` | Reapplied after each update |
| `deprecated/` | me | `nak deprecate` / `nak restore` | Never linked |
| `profiles/` | me | me or `nak profile` | One skill name per line |
| Per-machine state | me | `nak` | `~/.config/nak/profile` (which profile this machine uses), not committed |

---

## Agents

An agent is data first. `targets.toml` has one section per agent, today only `[claude]`: where it reads things, how neutral names map to its own, and which of the mechanisms nak knows it uses. The file's header comment documents every key.

```toml
[claude]
name         = "Claude Code"
skills       = "~/.claude/skills"
agents       = "~/.claude/agents"
settings     = "~/.claude/settings.json"
instructions = "~/.claude/CLAUDE.md"
import       = "@{path}"
tools        = { read = "Read", grep = "Grep", glob = "Glob", edit = "Edit", write = "Write", shell = ["Bash", "PowerShell"], web = ["WebFetch", "WebSearch"] }
models       = { fast = "haiku", strong = "opus", inherit = "inherit" }
session_add  = "add-dir"        # a mechanism: how a skill is added for one session
# … plus cli, auth, prefix, hooks, hook_events and the other mechanisms
```

Neutral tool names: `read`, `grep`, `glob`, `edit`, `write`, `shell`, `web`. Neutral model names: `fast`, `strong`, `inherit`.

`auth` is a command that reports sign-in without calling a model; `nak agents` and the TUI's Launch tab show the result. Checks and tests that run Claude Code skip themselves when it isn't installed or signed in.

**Adding an agent:** find its folders in its docs and add a section to `targets.toml`. If it does something in a way nak doesn't know yet, add a value for that mechanism key (`MECHANISMS` in `nak/core/state.py`) and its code in the module that uses it. `nak test` and the live proofs need a runner for it (`nak/README.md`, "Adding an agent"). The TUI assumes one agent and shows the first section. Commit `7c586ab` has working code for Codex and Antigravity.

**Removing one:** delete its section, move its `agents/<name>/` skills with `nak deprecate`, and run `nak sync --prune`, which removes the links nak created for it and nothing else.

---

## Skills

Skills use the `SKILL.md` format (the Agent Skills open standard), which other agents read too.

**Linking.** Each active skill is a link from Claude Code's folder to the one real copy in this repo. `~/.claude/skills/fix-root-cause` holds no content. It points at `~/nhl-agent-kit/core/fix-root-cause`.

- One real copy: edit it here and every session sees the change.
- `git pull` updates it everywhere.
- Enable = create a link. Disable = delete it. Deleting a link never touches the repo.
- If an agent edits a skill, the change lands in the repo and shows in `git diff`.

**Rules:**

- Link each skill folder, never a whole skills directory, so agents keep their own installs next to ours.
- `nak` only changes or removes what it made: links (symlinks or junctions) that point into this repo, and copies carrying its `.nak-copy` marker. Anything else in an agent's folder is left alone; if it has the same name as a wanted skill, the plan shows a conflict and skips it.
- Link modes: a symlink; on Windows without Developer Mode, a directory junction (same effect, no special rights); `--copy` as a last resort, or for tools that won't follow links. A copy holds a `.nak-copy` marker with its source and content hash, and is refreshed when the skill changes.
- Links are flat. A skill in a category folder (`core/frontend/react/react-hooks/`) is linked by its name (`~/.claude/skills/react-hooks`); categories only organize the repo.

**Categories.** Under `core/` and `agents/<agent>/`, a folder without a `SKILL.md` is a category and may hold skills or more categories. The path to a skill is its group (`frontend/react`). `nak list` shows it and takes `--group`; profiles take `frontend/` for every skill in that group and below. Details in `core/README.md`.

**Writing skills:** `nak new skill <name> [--group <category>]` starts one: it checks the name against every skill, role and lock entry, writes `SKILL.md` and a `tests.yaml` template, and confirms the folder loads.

- Core skills must not assume a specific agent.
- Scripts inside skills use relative paths and plain bash or Python.
- Skill names are unique across every folder. Prefix Claude-only skills with `cc-`.
- Front-load the description with what the skill does and when to use it. Agents decide by description.

---

## Keeping context lean

Every linked skill costs context: each one's name and description loads at session start (roughly 50–100 tokens each). So only a small set is linked.

| Tier | What's in it | Loaded at start | How it triggers |
| --- | --- | --- | --- |
| Always-on | 5–10 skills used constantly, plus `help` and `kit` | Name + description | Automatically, by description |
| Library | Everything else | Nothing | Agent runs `help`, then `nak show` |
| Built-in | Claude Code's bundled skills | Per `builtins.toml` | Per its settings |

### The `help` skill

`core/help/SKILL.md` is always on. Its description names the subject areas the library covers (deploys, migrations, scraping, PDFs, writing, …) so the agent knows when to call it. It tells the agent to:

1. Run `nak list --library` to get every library skill's name, group (`[frontend]`) and description; `--group <g>` narrows a long list.
2. Run `nak show <skill>` to print the one that fits.
3. Follow it in the current session. Nothing is linked, so no restart.

Library skills never fire on their own. That's the trade-off: the agent picks mid-task, when it knows what it needs.

### Skills nak ships

`nak/skills/` holds nak's own tools for working on the kit, shipped inside the package rather than kept as content: `nak-author` (write a new skill, hook or MCP server with the user, through `nak new`; one reference per topic) and `skill-scout` (find, vet, import, patch, fork and update other people's skills). They are never linked, never in a profile and can't be enabled or deprecated, so they cost no context. `nak list --library` and `nak show` include them (tagged with source `nak`), so `help` still reaches them mid-session, and `nak guide [<skill> [<topic>]]` prints one or a single reference file. Their names are reserved: a repo skill or role with the same name is an error.

Checked live 2026-12-15: `nak test nak-author` passed 21/21 in the three agents of the time (each loaded it for skill, hook and MCP requests, not for importing a skill, renaming a variable or `/kit enable`, and its control didn't load it).

**Writing with an agent.** `nak author <skill|hook|mcp|find|patch|fork> [name] [--agent a] [--brief "…"]` starts Claude Code in the kit repo with an opening prompt for that job and the shipped skill added for that session only (`--add-dir`, like `nak run`), on top of what's linked now. `--dry-run` prints the command. Inside a running session, `/kit new skill`, `/kit patch <skill>` and so on do the same through `nak guide`.

Lessons from the live proof (`nak/test_live_help.py`):

- `nak` must be on PATH in Claude Code's shell. If it isn't, `help` tells the user instead of searching the disk.
- help's description doesn't name the `nak` commands. When it did, Claude Code ran them straight from the description and never loaded the skill, skipping its rules.
- A linked skill whose description is close to the request wins over `help`. Asked for the "kit library canary check", Claude Code used the linked `kit-canary`. Library skills need descriptions that don't overlap the always-on ones.
- `nak list --library` and `nak show` write nothing, so they work in a read-only session.

### Profiles

A profile is a named active set for the **main** session (`profiles/web.txt`, `profiles/data.txt`). **The profile is the only thing that decides which skills are on**: there is no per-machine list on top of it, so its name tells you what you get. To change the set, edit the file (or press `space` on the TUI's Skills tab). `help` plus roles cover the rest.

A profile can also be `profiles/<name>.toml`, which holds what a session gets besides skills (MCP servers arrive with phase 8):

```toml
skills = ["help", "kit", "fix-root-cause"]
tools  = ["read", "grep", "glob"]     # neutral names: the only tools a `nak run` session gets
mcp    = ["context7"]                 # MCP servers from mcp.yaml (phase 8)
```

`tools` is applied only by `nak run` (`--tools <names>`, plus `Skill` so skills still load).

- `nak profile` lists the profiles and marks this machine's. `nak profile web` checks the profile loads without errors, saves the choice in `~/.config/nak/profile` and prints the plan; `nak apply` applies it. `nak undo` reverts the links, not the choice.
- `nak run claude --profile web [-- claude args]` starts one session with the profile's skills, without touching `~/.claude/skills`. It compares the profile with what nak has linked now, and adds or hides the difference for that session only, so any profile works without applying or switching anything first.
- `nak run claude [--profile web] --contents` starts nothing and lists what that session would have: the profile's skills, your own skills outside the kit, and what Claude Code brings itself (built-in skills and tools, claude.ai account skills and connectors, MCP servers, subagents). Claude Code reports it itself, in its startup event, and is stopped before any model call (session-start hooks do run); see `nak/core/contents.py`.

How the difference reaches the session (`session_add` and `session_remove` in `targets.toml`):

- **Add a skill:** nak links it into a session folder's `.claude/skills` and passes `--add-dir <folder>`.
- **Hide a linked skill:** `--settings <folder>/settings.json` with `skillOverrides: {name: "off"}`.

**How sessions stay apart.** Claude Code keeps its one real config folder, so history, memory, project trust, MCP servers and sign-in work as usual. A `nak run` session's skill set is only its own launch flags, so several sessions with different profiles can run side by side. Two safeguards keep that safe:

- **Session folders are named after their exact contents.** The name is a hash of the added skills (with their source folders) and the hidden ones: `~/.local/state/nak/run/<agent>/<hash>/`, holding `skills.json` (what it's for), `settings.json` and `.claude/skills/`. Different skill sets never share a folder, and two profiles with the same set do.
- **Setting up a folder changes only what differs**, under nak's lock. Starting a session leaves a correct folder untouched, so it never disturbs a session already running from it. A missing, wrong or leftover entry is repaired. Anything nak didn't make stops the run.

Folders not started for 30 days are removed on the next `nak run`, but only if they hold nothing except nak's own entries.

**Applied only through launch flags.** A `nak run` profile is purely the session's flags; plain `claude` sessions are untouched.

**Left alone on purpose.** Changing the global skill set (`nak apply`) or editing the repo while sessions run reaches those sessions through the links. You control when that happens, and the worst case is a session seeing one skill more or fewer than its profile says. Copied skills (copy mode) are refreshed the next time a session using them starts.

---

## Roles (custom agents)

Specialized agents live in one place, `roles/`, as real custom agents. No skill exists only to start a subagent.

| | Skill | Role |
| --- | --- | --- |
| Answers | *How* to do something | *Who* does it, with *what access* |
| Runs in | The current agent's session | A separate agent with its own context |
| Tool limits | None of its own | Enforced by Claude Code |
| Context cost | Its instructions join the main session | Main session sees only the returned result |
| Model | Same as the main session | Can differ |

**Rule:** if it needs enforced tool limits, its own context or a different model, it's a role. Otherwise it's a skill. A role lists the skills it uses, so content is never duplicated.

```markdown
---
name: reviewer
description: Reviews diffs for bugs and risky changes. Use before committing. Give it the diff range and what the change is meant to do.
tools: [read, grep, glob]
model: strong
skills: [fix-root-cause, test-behavior]
---
You are a strict code reviewer. Never edit files.
Return at most 10 issues ranked by severity, each with file:line and a suggested fix.
```

**Delivery.** Neutral tool and model names (`read`, `strong`) have to become Claude Code's own, so `nak` generates `~/.claude/agents/<name>.md` (`tools: Read, Grep, Glob`, `model` mapped) rather than linking `roles/<name>.md`. Without `tools:` the role inherits every tool.

`skills:` is added to the instructions as "Use these skills when they apply: …". Each generated file starts with a `generated by nak from roles/<name>.md` marker. nak removes only files carrying its marker, and a file of yours with the same name is a conflict, never overwritten. Checked live: kit-reader (read, grep, glob) couldn't create a file, while kit-writer (the control) could.

### How a role gets called

Spawning a subagent is a tool call:

1. The main agent calls the app's spawn tool with a written **brief** (the call's arguments).
2. The app starts a fresh agent loop with the role's prompt and tools.
3. That loop does its own many-step work: reading, searching, running commands.
4. Its final message comes back as the **tool result**. The main agent never sees the steps in between.

By default the child gets only the brief, not the parent's conversation or reasoning. Some apps also offer a fork mode (the child starts with a copy of the parent's conversation), parallel spawns, or messaging a running subagent.

What this means for writing roles:

- **`description` is the tool documentation.** The main agent reads it to decide when to call the role and what to put in the brief. Say what inputs it needs.
- **The brief is the only input.** The role's prompt should say what context it expects.
- **The return value is the only output.** Ask for compact, structured results. For anything large, have the role write a file and return its path. The shared filesystem is the real shared memory.

**Calling a role:** ask for it by name ("have the reviewer check this diff"). The agent's own spawn mechanism does the rest.

---

## Hooks

Hooks are scripts the agent app runs automatically at fixed points: before a tool runs, after a file edit, at session start, when the agent says it's done. The model doesn't decide whether they run, so they turn prose rules ("always format", "never force-push") into rules that always hold. A hook can block an action or send output back to the agent.

| When | Example |
| --- | --- |
| After a file edit | Format the file; send lint errors back to the agent |
| Before a shell command | Block `rm -rf`, `git push --force`, anything touching `.env` |
| Agent says it's done | Run the tests; if they fail, tell the agent it isn't done |
| Session start | Inject context: branch, active profile, anything out of date |
| Agent needs approval | Notify my phone so long runs don't stall |

```
hooks/
├── format-on-edit.sh
├── no-force-push.sh
├── log-skill-use.sh
├── session-check.sh
└── hooks.yaml
```

```yaml
# hooks.yaml
format-on-edit:
  event: after-edit
  script: format-on-edit.sh
no-force-push:
  event: before-shell
  script: no-force-push.sh      # exits non-zero to block
log-skill-use:
  event: skill-loaded
  script: log-skill-use.sh
session-check:
  event: session-start
  script: session-check.sh
```

**Adding one:** `nak new hook <name> --event <event>` writes `hooks/<name>.py` (or `--lang sh`) from a template that reads the neutral JSON below, adds its `hooks.yaml` entry with `enabled: false` and prints the script's audit. Write the check, try it with `nak hook <name> --agent claude --event <event> --sample`, then `nak enable --hook <name>`, `nak plan` and `nak apply`. `nak disable --hook <name>` turns one off again. nak edits `hooks.yaml` as text, so comments survive, and puts the file back if the result wouldn't load.

`nak` writes `settings.json`'s hooks from `hooks/hooks.yaml`, and every entry calls the same runner: `<nak's python> -m nak --repo <repo> hook <name> --agent <id> --event <event>`. The runner turns Claude Code's payload into one neutral JSON object on the script's stdin (`agent`, `event`, `tool`, `command`, `path`, `skill`, `cwd`, `raw`), runs the script (`.py` with nak's Python, `.sh` with bash), and passes the result on:

| Script | Claude Code |
| --- | --- |
| exit 0 | allowed; stdout is context at session start |
| exit 2 | blocked: exit 2, stderr is the reason |
| anything else | allowed (fails open), the error on stderr |

| Neutral event | Claude Code |
| --- | --- |
| `before-shell` | `PreToolUse` `Bash\|PowerShell` |
| `after-edit` | `PostToolUse` `Edit\|MultiEdit\|Write` |
| `session-start` | `SessionStart` |
| `stop` | `Stop` |
| `skill-loaded` | `PreToolUse` `Skill` |

The mapping lives in `targets.toml` (`hook_events`). `match: { claude: … }` in `hooks.yaml` overrides the matcher; `enabled: false` keeps a hook listed but unwritten. Checked live: the `kit-block` fixture blocked `echo KIT-BLOCK-ME`, and the same command ran without it.

**Rules:**

- Hooks shipped inside downloaded skills or plugins are **off by default** until enabled.
- `nak audit` always prints a hook's full command.

**`nak`'s own hooks:**

- `log-skill-use` appends a line to `~/.local/state/nak/usage.jsonl` each time a skill loads, giving real usage counts.
- `session-check` tells the agent at session start when the kit has changes not yet applied on this machine (one line, nothing when everything is applied).

---

## Commands and permissions

**Commands are skills.** Claude Code treats custom commands as skills called with `/`, so they live in `core/` like any other skill.

**Permissions are merged as-is, never translated.** `permissions/claude.json` holds Claude Code's own allow/deny rules, and `nak` merges it unchanged, key by key (lists item by item), into `settings.json`. Keys that would replace the system prompt stop the plan.

---

## Built-in skills

Built-in skills belong to Claude Code, so `nak` never moves or edits their files. `builtins.toml` says what each should do, and `nak` writes that into its settings.

```toml
[claude]
disable_bundled = false
overrides = { "code-review" = "off", "claude-api" = "user-invocable-only", "loop" = "name-only" }
```

| Control | Where | Effect |
| --- | --- | --- |
| `skillOverrides` | `~/.claude/settings.json` | Per skill: `on`, `name-only`, `user-invocable-only`, `off` |
| `disableBundledSkills` | `~/.claude/settings.json` | All bundled skills off except `/doctor` |
| Shadowing | `core/<same-name>/` | A user skill with a bundled skill's name replaces it |
| `enabledPlugins` | `~/.claude/settings.json` | Whole-plugin on/off |

`user-invocable-only` is the most useful: the skill stops firing on its own but stays one `/` away.

**How `nak` applies it** (checked live: a bundled skill set to `off` leaves the session, every other key is unchanged, and `nak undo` puts the file back byte for byte):

- nak merges `skillOverrides.<name>` and `disableBundledSkills` into `settings.json` and records exactly what it set in `~/.local/state/nak/owned.json`. It changes or removes only those keys. If a key already holds a different value of yours, the plan shows a conflict and leaves it. If you change one nak set, nak leaves your value and stops claiming it.
- `nak plan` lists these under "Agents' files" with the keys that change; they take effect in new sessions. `nak list --builtin` shows each setting as applied or pending. Every write is backed up first and journaled, so `nak undo` reverts it.

`builtins.toml` is the only place these change.

---

## Downloaded skills

Downloaded skills are handled like package dependencies: pinned, updated on purpose, diffed and audited before every update. A skill can quietly gain a script that runs with the agent's shell access.

```toml
# skills.lock (written by nak add / nak update; don't edit by hand)
[frontend-design]
source = "github.com/vercel-labs/agent-skills"
path   = "skills/frontend-design"
ref    = "<full commit sha>"
hash   = "sha256:…"                       # folder content hash (line endings normalized)
owner  = "vercel-labs"                    # vendor/<owner>/<skill>/
patch  = "patches/frontend-design.patch"  # optional

[subagent-review]
source = "github.com/someone/claude-skills"
path   = "skills/subagent-review"
ref    = "<full commit sha>"
hash   = "sha256:…"
owner  = "someone"
track  = "dev"                            # optional: the branch it follows (default: upstream's default branch)
agents = ["claude"]                       # optional: limit to these agents
```

`nak add <repo> --skill <path> [--ref <branch|tag|commit>] [--agents a,b] [--owner o]` takes `github.com/owner/repo`, `owner/repo`, a git URL or a local git folder. It mirrors the repo into `~/.cache/nak/repos/`, exports the skill's folder from the commit with `git archive` (exactly upstream's files), audits it and shows every file as a diff. A hidden-character finding blocks it; other findings need a yes (`--yes`). Then it writes `vendor/<owner>/<skill>/` and the lock entry and commits only those two paths. It never pushes, and the skill isn't enabled until you enable it. Names stay unique: a name already used anywhere in the repo is refused.

**Agent scope.** Every downloaded skill goes to every agent in `targets.toml` by default. An optional `agents` list limits it. All downloads stay in `vendor/<owner>/<skill>/` whatever their scope. My own skills use folders instead (`core/` vs `agents/<name>/`).

**Update flow:**

1. `nak outdated` checks each source and lists each skill as `current`, `behind` (with how many upstream commits touch its folder; commits elsewhere in the repo don't count), `path_gone` (consider `nak deprecate`) or `source_gone`.
2. `nak update <skill> [--ref R]` refreshes the mirror, exports the new version, reapplies `patches/<skill>.patch` if the lock names one, and shows the diff, the audit and `nak test` run on the **new** version in Claude Code. It refuses if `vendor/` was edited by hand (hash mismatch) or the patch no longer applies.
3. Hidden Unicode blocks it. A failing test blocks it unless `--force`. Otherwise, on a yes (`--yes`), it replaces the folder, updates `ref` and `hash`, and commits `vendor/<owner>/<skill>` and `skills.lock` only (no push). If writing fails halfway, the old version is put back.

**`nak audit [<skill> | <folder> | --vendor]`** marks each finding *block*, *confirm* or *info*:

- **Block:** hidden Unicode (zero-width U+200B–U+200F, word joiners U+2060–U+2064, bidi U+202A–U+202E and U+2066–U+2069, a BOM that isn't at the start of a file, tag characters U+E0000–U+E007F), in file contents and file names; a vendor folder that doesn't match its lock hash, or has no lock entry.
- **Confirm:** every script (by extension or `#!`), every shell command in a Markdown code block, network calls (`curl`, `wget`, `Invoke-WebRequest`, `fetch(`, `requests.`), pipe-to-shell (`curl … | sh`, `iwr … | iex`), base64 decoding, `eval` / `exec(` / `Invoke-Expression`, writes that may land outside the folder (`~/`, `$HOME`, `../`, absolute paths), shipped hooks or plugin config (each hook command printed), keys that would replace a system prompt, symlinks.
- **Info:** binary and large files.

The checks are text patterns, so they flag more than they prove; the point is that a person reads every confirm finding. `nak audit` exits 1 when anything blocks. `--vendor` checks every vendor skill against `skills.lock`.

**Making a downloaded skill your own.** Two commands, depending on how much you change:

- **`nak patch <skill>`** for small tweaks that should survive upstream updates. It copies the skill to `~/.local/state/nak/patch/<skill>/` for you to edit. `nak patch <skill> --save` diffs your copy against upstream's own files at the pinned commit and checks the patch rebuilds your copy exactly. It shows the change and the audit, then on a yes writes `patches/<skill>.patch`, refreshes `vendor/` and `skills.lock`, and commits those three paths (no push). The patch always holds every local change, so a second round adds to it. `--discard` throws the copy away; `--remove` drops the patch and goes back to upstream's files. Saving refuses if `vendor/` changed since you started (an update would be undone), and a patch can't rename the skill. If `vendor/` was edited by hand, the copy keeps those edits and saving turns them into the patch.
- **`nak fork <skill>`** for bigger changes. It moves `vendor/<owner>/<skill>/` to `core/<skill>/` (or `agents/<agent>/<skill>/` when the lock limits it to one agent; several agents is refused), removes its lock entry and patch (the patch is already in the files), audits it and commits (no push). The name stays, so profiles and enabled lists keep working; `nak apply` relinks it. `nak update` and `nak outdated` stop tracking it. It notes a missing `tests.yaml`.

`patches/<skill>.patch` is a unified diff with paths relative to the skill's folder (`a/SKILL.md`), applied with `git apply -p1` after every update.

**Rules:** never auto-update; commit `vendor/`; never edit `vendor/` (tweaks go through `nak patch`, bigger changes `nak fork` into `core/`); read and audit every new skill before enabling it.

---

## Deprecated skills

Retired skills move to `deprecated/` instead of being deleted. They're never linked and hidden from `help` by default.

```
deprecated/
├── core/[<group>/]<skill>/
├── agents/<name>/[<group>/]<skill>/
└── vendor/<owner>/<skill>/
```

Each gets a `DEPRECATED.md` whose frontmatter holds the date, reason, replacement, where it came from and which profiles listed it.

| Command | What it does |
| --- | --- |
| `nak deprecate <skill> --reason "…" [--replaced-by <skill>]` | Moves it, writes `DEPRECATED.md`, swaps the replacement into profiles that listed it (or drops the line); `nak apply` unlinks it |
| `nak restore <skill>` | Moves it back and adds it back to the profiles it was in; `nak apply` relinks it |
| `nak list --deprecated` | Retired skills with date, reason, replacement |

These edit the repo; commit the result.

Upstream deletions are flagged by `nak outdated` with an offer to deprecate. Skills unused for 60 days (from the `log-skill-use` hook) show as candidates in the TUI.

---

## Project scope

`nak` reads project-level config but never writes it. Repos carry their own skills, MCP servers, hooks and agents (`.claude/`, `.mcp.json`, `CLAUDE.md`), which belong to the repo and its other users. Inside a repo (the nearest folder above the current one with `.git`, never above home), `nak list` shows its skills tagged `[project]`, and the TUI's Context tab shows all of its items: skills, roles, MCP servers, hooks and instruction files. I can hide a project item for myself through a user-level override without touching the repo's files. Collaborators who don't use `nak` are unaffected.

---

## Global instructions

`instructions/global.md` is the single source. `nak` adds a one-line import of it to `~/.claude/CLAUDE.md` (`@path`). The path and import syntax are in `targets.toml`.

It's named `global.md`, not `AGENTS.md`, on purpose: the repo's root `AGENTS.md` is for agents working on this repo, and agents read any `AGENTS.md` they find while working in a folder.

### The built-in system prompt is never touched

Claude Code ships with a system prompt tuned by its maker. That prompt is built into the app. It is not `CLAUDE.md` or `AGENTS.md`: those are optional files, empty or missing by default, that get **added on top** of it.

| | Built-in system prompt | `CLAUDE.md` / `AGENTS.md` |
| --- | --- | --- |
| Written by | Anthropic | Me |
| Lives | Inside the app | Files on disk, absent by default |
| Effect | The tuned base behavior | Extra context appended after it |
| `nak` touches it | **Never** | Only if `global.md` has content |

**Hard rule: `nak` never sets anything that replaces or edits an agent's built-in prompt.** That covers Claude Code's `--system-prompt` flag and output styles. The settings writers have no code path for these keys; `nak audit` flags them if they appear in `permissions/` or any other config `nak` merges, and `nak doctor` warns if one is set on a machine. (`--append-system-prompt`-style additions are allowed but unused.)

**Empty means untouched.** If `global.md` is empty or missing, `nak` creates no `~/.claude/CLAUDE.md` at all, and Claude Code runs exactly as shipped. If the file already exists, `nak` only adds or removes its own import line and keeps everything else.

**Keep `global.md` small.** The built-in prompt already covers general behavior. Global instructions are only for things true across all my work that no hook, test or role can enforce: a few lines, not pages. Long instructions compete with the tuned prompt for attention.

A repo's own `AGENTS.md` / `CLAUDE.md` is project scope: `nak` reads it and never writes it.

Keep it short. Anything that can be enforced by a hook, a type, a lint or a test belongs there instead.

---

## MCP servers and plugins

**MCP servers** are defined once in `mcp.yaml` and added to Claude Code. `nak new mcp <name> --url …` (or `--command … --arg …`, or `--script <file in mcp/>`) adds an entry without hand-editing; `nak disable --mcp <name>` / `nak enable --mcp <name>` turn one off and on:

```yaml
github:
  url: https://api.githubcopilot.com/mcp/
  token_env: GITHUB_MCP_PAT        # env var name only, never the value
context7:
  command: npx
  args: ["-y", "@upstash/context7-mcp"]
  env_vars: [CONTEXT7_KEY]         # passed through by name
  approve: true                    # its tools run without asking
kit-echo:
  script: kit-echo.py              # in mcp/: run with nak's Python (test fixture)
```

nak adds them with `claude mcp add-json --scope user` and removes them with `claude mcp remove`. `~/.claude.json` is a busy state file Claude Code rewrites all the time, so a backed-up edit could never be undone. These are command steps instead: journaled, and undone by the inverse command. `approve` adds `mcp__<server>` to `settings.json` `permissions.allow`. Claude Code has no tool allowlist per server, so a `tools:` list is noted and ignored.

`nak` only removes servers it added; a server of yours with the same name is a conflict. Secrets never go in `mcp.yaml`: an `env` key that looks like one is refused. Sign-ins (OAuth) happen once per machine and are never synced; `nak doctor` lists the servers that need one. Prefer a skill that drives a good CLI (`gh`, `psql`) over an MCP server where one exists, since MCP tool definitions cost more context. A `.toml` profile's `mcp = [...]` adds servers for one `nak run` session (`--mcp-config`).

Checked live: kit-echo answered after `nak apply`, and after `nak undo` it was gone.

**Plugins** are Claude Code's own bundles (skills, hooks, MCP, commands), so they aren't vendored. `plugins.toml` declares them and `nak` runs `claude plugin` commands to match (command steps, like the MCP servers):

```toml
[claude]
marketplaces = { kit-market = "owner/repo, a URL or a local folder" }   # name = source
plugins      = ["kit-plugin@kit-market"]
```

Marketplaces are added before plugins and removed after them. Checked live with a local fixture marketplace: a session listed the plugin's skill after `nak apply` and not after `nak undo`. Under `NAK_HOME` / `--home`, a command step runs only if its environment points the CLI inside that home (`CLAUDE_CONFIG_DIR`), so a test can't install into the real one.

Rules: each capability comes from one place (`nak doctor` flags plugin skills that share a name with one of my skills), and if I only want a plugin's skills or server, I take those portable parts instead of the plugin.

---

## Interface

The main interface is a terminal UI built with Textual (the optional `nak[tui]` extra, pinned to the tested version; the CLI needs only the standard library). It runs the same on a laptop, a server over SSH and inside tmux.

**Built so far (phase 3, deliberately plain, plus authoring):** these tabs, all on `core.ops`. It opens on Launch with the last profile picked and Start focused, so daily use is: pick, `enter`. Each tab focuses its main widget when it opens.

| Tab | Keys |
| --- | --- |
| Skills | every skill, its group, and whether it's in this machine's profile; `space` adds it to the profile's file or takes it out (a skill that comes from a `group/` line has to be edited by hand), `enter` shows `SKILL.md`, `/` searches names, groups and descriptions. On a downloaded skill: `p` patches it (edit the copy yourself, or with Claude Code through `nak author patch`), `P` saves the patch after showing its diff and audit, `f` forks it into `core/` after a confirm |
| Roles | each role in `roles/`: its tools, model and skills, and whether it's applied; `enter` shows the role and the file nak writes |
| Hooks | `hooks.yaml` entries, `on` or `off`; `space` turns one on or off in `hooks.yaml` straight away (space again reverts), `enter` shows its settings and script |
| MCP | `mcp.yaml` servers, the same keys |
| Plugins | `plugins.toml` marketplaces and plugins: `installed`, `pending` (the plan installs it; `a` applies), `unknown`, or `extra` (installed, not declared; left alone); `enter` shows the install and uninstall commands |
| Built-ins | each setting in `builtins.toml`, `applied` or `pending` |
| Profiles | `enter` switches this machine's profile, `s` copies the current profile to a new one |
| Updates | `nak outdated` in the background the first time it opens (`r` again); `enter` on a `behind` skill shows the diff, audit and (with `t` on) `nak test` of the new version, then takes it into `vendor/` and commits after a confirm. Nothing blocked by the audit can be taken; failing tests ask a second time (`--force`). `d` deprecates a skill gone upstream |
| Deprecated | retired skills with date, replacement and reason; `u` restores one after a confirm. `d` on the Skills tab deprecates (asks why). Skills are never deleted |
| History | the change journal; `u` undoes the newest apply |
| Launch | pick a profile, then Start. Any profile starts as it is: nothing has to be applied or switched first. The right side lists everything the session would have (`nak run --contents`, a few seconds). If Claude Code isn't installed, Start is greyed out and says so; if it's signed out, a line says it will ask you to sign in. Start hands the terminal to Claude Code and the TUI comes back when it exits |

`n` on any tab opens a form for a new skill, hook or MCP server: **Scaffold** runs `nak new`, **Draft with agent** hands the terminal to `nak author` and comes back when Claude Code exits. One line at the bottom says how many changes aren't applied to Claude Code yet; `a` shows the whole plan and `y` applies exactly that (it refuses if something changed meanwhile). Toggles are file edits in the repo, so `space` again reverts them; `r` refreshes; `q` quits. The TUI refreshes on its own when files change outside it. Not built yet: restart badges, and the extras in the table below that the built tabs don't have yet (test results and fuzzy search on Skills, MCP sign-in status, profile compare, git log in History, token estimates in Context).

**Structure.** The CLI and the TUI are two front-ends on one Python core. Only the core touches disk or calls the `claude` CLI, so the two can't behave differently.

```
nak/
├── core/
│   ├── state.py      # repo + targets.toml + profile → one in-memory model
│   ├── ops.py        # every command's logic
│   └── …             # one module per job (nak/README.md)
├── cli.py
└── tui/
```

**Plan, then apply.** `a` shows the plan before anything in `~/.claude` changes:

```
+ link   frontend-design
- link   old-deploy
~ file    settings.json (new sessions read it)
+ mcp     postgres
```

`y` applies, `n` cancels. The CLI has the same flow as `nak plan` / `nak apply`.

**Safety rails:** a lock file so the CLI and TUI never write at once; a change journal with `nak undo`; live refresh when files change outside the TUI; a restart badge when a running session is out of date.

**Tabs, as designed:**

| Tab | What it does |
| --- | --- |
| Skills | Skills and whether the profile has them; toggle, preview `SKILL.md`, fuzzy search, test results |
| Roles | Custom agents, their tools and skills |
| Hooks | On/off, full commands |
| MCP | Sign-in status, restart badge |
| Plugins | Declared vs installed |
| Built-ins | Bundled skills and their policy |
| Profiles | Switch, create from current set, compare |
| Updates | Outdated vendor skills; diff + audit + tests, approve in place |
| Deprecated | Retired skills; restore (skills are never deleted) |
| Context | Estimated startup tokens and what costs most |
| History | Change journal + git log, with undo |

**Opening it:**

- `nak` with no arguments opens the TUI. `nak <command>` is the scriptable CLI.
- tmux popup over a running session, locally or over SSH: `bind a display-popup -E -w 80% -h 80% "nak"`.
- `/kit` from inside a session: with no arguments it opens the popup when the session runs inside tmux; with arguments (`/kit enable postgres-mcp`) the agent runs the CLI directly. `/kit new skill|hook|mcp`, `/kit patch|fork <skill>` and `/kit find` make the agent follow `nak guide` in that session.
- Optional laptop hotkey: a dropdown terminal running `nak` (Ghostty quick terminal, iTerm hotkey window, Raycast).

**When changes take effect.** Files change instantly. Skills and MCP servers load at the next session. For a skill needed right now, `help` + `nak show` works mid-session.

---

## CLI reference

| Command | What it does |
| --- | --- |
| `nak` | Open the TUI (needs a terminal and the `nak[tui]` extra) |
| `nak sync [--prune] [--yes]` | `git pull --ff-only` (if the branch has an upstream), plan, apply; `--prune` removes links of an agent no longer in `targets.toml` |
| `nak plan` / `nak apply [--yes]` | Show / apply pending changes. `apply` shows the plan and asks first; `--yes` skips the question (required when not interactive). `--mode symlink\|junction\|copy` overrides the link mode |
| `nak undo` | Revert the last apply |
| `nak list [--enabled \| --library \| --builtin \| --deprecated] [--group g]` | Everything with group, source, scope and status; `--group` keeps one category and those below it |
| `nak show <skill>` | Print a skill's `SKILL.md` |
| `nak guide [<skill> [<topic>]]` | Print a skill nak ships (`nak/skills/`) or one of its topics; with no name, list them |
| `nak agents` | Claude Code: installed, signed in or not, skills linked / active, skills folder |
| `nak enable` / `nak disable --hook <name> \| --mcp <name>` | Turn a `hooks.yaml` / `mcp.yaml` entry on or off (its `enabled` key, comments kept). Skills are turned on by profiles |
| `nak profile [<name>]` | List profiles, or switch this machine's (then `nak apply`) |
| `nak run claude [--profile <name>] [--dry-run \| --contents] [-- <claude args>]` | Launch Claude Code with a profile for that session only; returns its exit code. `--dry-run` prints the command, `--contents` lists every skill and tool the session would have |
| `nak add <repo> --skill <path> [--ref R] [--agents a,b] [--owner o] [--yes]` | Vendor a downloaded skill: fetch, audit, diff, then write it with a lock entry and commit (no push) |
| `nak new skill <name> [--agent a] [--group g] [--description …]` | Scaffold `core/[<g>/]<name>/` (or `agents/<a>/[<g>/]<name>/`, whose name needs the agent's `prefix`) with `SKILL.md` and a `tests.yaml` template; checks the name is unused; commits nothing |
| `nak new hook <name> --event E [--lang py\|sh] [--match agent=M] [--agents a,b] [--timeout N] [--about …]` | Scaffold `hooks/<name>.py\|.sh` from a template and add its `hooks.yaml` entry, **off**; prints the script's audit; commits nothing |
| `nak new mcp <name> (--url U \| --command C [--arg A …] \| --script S) [--token-env V] [--env-var V …] [--tools a,b] [--approve] [--agents a,b]` | Add an `mcp.yaml` entry, checked by the same loader as `nak plan` (secret values refused); commits nothing |
| `nak author <skill\|hook\|mcp\|find\|patch\|fork> [name] [--agent a] [--brief …] [--dry-run]` | Start Claude Code in the kit repo to write that thing with you, with `nak-author` or `skill-scout` loaded for that session; returns its exit code |
| `nak outdated` | Vendor skills behind upstream, or whose source or folder is gone |
| `nak update <skill> [--ref R] [--force] [--yes]` | Diff + audit + test of the new version, then take it and commit (no push); `--force` takes it despite failing tests |
| `nak patch <skill> [--save \| --discard \| --remove] [--yes]` | Edit a vendor skill as a patch: copy to edit, then save it as `patches/<skill>.patch` and commit (no push) |
| `nak fork <skill> [--group g] [--yes]` | Move a vendor skill into `core/[<g>/]` (or `agents/<agent>/[<g>/]`) to make it your own; drops its lock entry and patch, commits (no push) |
| `nak audit [<skill> \| <folder> \| --vendor]` | Security checks; exits 1 if anything blocks |
| `nak test <skill> [--agent X]` | Run the skill's `tests.yaml` in Claude Code; exits 1 if a case fails |
| `nak deprecate <skill> --reason … [--replaced-by s]` | Retire a skill |
| `nak restore <skill>` | Bring it back |
| `nak hook <name> --agent <id> --event <event> [--sample]` | Run one hook from `hooks/hooks.yaml`; what `settings.json`'s hooks call. `--sample` feeds it a made-up payload, to try a hook by hand |
| `nak doctor [--quick \| --ci]` | Health checks |

Every command takes `--json`, `--home <dir>` (use that folder as `~`; same as `NAK_HOME`) and `--repo <dir>` (same as `NAK_REPO`).

---

## Testing skills

`nak test <skill> [--agent X]` checks that a skill actually triggers. Each skill can ship a `tests.yaml` next to its `SKILL.md`:

```yaml
should_trigger:
  - "the login test keeps failing intermittently, figure out why"
  - "this bug came back after the last fix"
should_not_trigger:
  - "rename this variable"
```

`nak test` runs Claude Code headless with those prompts and reports whether the skill loaded (checked live: kit-canary passes, and a deliberately wrong `tests.yaml` fails). Each case runs in a scratch project holding only a copy of the skill in the project-scope folder (`project_skills` in `targets.toml`), with the repo removed from the agent's environment. It also runs a control: the first `should_trigger` prompt with the skill absent, which must not trigger. If the skill is installed for real in `~/.claude/skills`, the control is skipped with a note. Event streams are kept under `~/.local/state/nak/tests/<skill>/<time>/`. A failing test blocks `nak update` from taking a new vendor version unless `--force`. If Claude Code isn't installed or signed in, nothing runs, and nothing passed or failed.

**What counts as proof that a skill loaded.** The reply alone never does: with no skill installed, Claude Code found this repo and read the skill file itself. Proof has to come from its own event stream, and every test also needs a no-skill control:

- **Delivered:** the `stream-json` init event lists the skill (run with `--tools Skill --strict-mcp-config`).
- **Used:** a `Skill` tool call names it.

No tool call may name the repo, and the agent's environment must not contain the repo's path (agents have found it through `PWD` and other variables). `nak/liveproof.py` implements these rules; `nak test` and the live tests share it.

A library skill is proven the same way, through `help` (`nak/test_live_help.py`): help loaded (a `Skill` call), then `nak list --library`, then `nak show <skill>`, in that order, with no tool call opening the library skill's file, and the marker in the reply. Claude Code gets only `Skill` and `Bash`, with Bash allowed for `nak` and `--permission-mode dontAsk` (which still lets read-only built-ins such as `ls` and `find` run). Nothing of nak's may lie in the agent's workspace except the skill links.

The control has `help` off, and must then never reach the library skill. Help must be loaded *before* `nak list`: `nak` is meant to be on PATH, so running it alone proves nothing.

---

## Backups and undo

Before any write to Claude Code's own files (`settings.json`, `CLAUDE.md`, generated role files), `nak` copies the file to `~/.local/state/nak/backups/<timestamp>/`. Every apply holds a lock (`~/.local/state/nak/lock`) and writes a journal to `~/.local/state/nak/journal/<id>.json` after each step, so even an apply that stopped halfway can be undone. Copies it removes are moved into the backups folder rather than deleted. `nak undo` reverts the newest apply not yet undone (run it again to go further back), and refuses if anything it would touch changed since. Journals and backups older than 30 days are pruned.

---

## CI

`.github/workflows/ci.yml` runs on GitHub Actions (Linux) on every push that touches the kit, weekly, and on demand. It needs no secrets, so it runs as-is in a fork:

- The fast tests (on Linux they also cover symlink mode).
- Claude Code is installed and never signed in; `nak apply`, then `nak doctor --ci`: it must list the skills nak linked, from what it reports without a model call (its init event). Catches upgrades that move folders.
- `nak sync` then `git status --porcelain`: nothing nak does may change the repo.
- `nak audit --vendor`: every vendor skill matches `skills.lock`.
- Weekly: `nak outdated`, opening (or commenting on) an issue when vendor skills have upstream changes.

Checked: the first run passed on a clean runner with the newest Claude Code (and Codex, at the time).

**`nak doctor [--quick | --ci]`** prints one line per check (`ok`, `WARN`, `FAIL`) and exits 1 on any failure: the repo reads cleanly; everything is applied; nothing nak made changed since the last apply (the local snapshot); Claude Code installed and signed in, and whether its version changed (skipped by `--quick`); no setting replaces its built-in system prompt; vendor skills match the lock; skills active but not loaded for 60 days. `session-check` runs `--quick` at the start of each session and says one line only when the kit itself needs attention.

**Snapshots are local.** `~/.local/state/nak/snapshot.json` is written after every apply and undo (what nak linked, the hash of every file of Claude Code's it wrote, the repo commit and profile; its version is added by a full `nak doctor`). It's never committed, so nothing about your machines goes into the repo.

---

## Gotchas

- `~/.claude/skills/synced/` is written by Claude Code itself (skills synced from the claude.ai account). `nak` must never link into, prune or rewrite it.
- Skill and role names must be unique across every folder.
- Symlinks on Windows need Developer Mode; without it `nak` uses directory junctions, and `--copy` as a last resort. Copies are refreshed by `nak sync` when a skill changes.
- Settings files are shared with Claude Code; `nak` merges its keys only.
- Agents can move their folders on upgrades. CI catches it.
- Claude Code on Windows has a `PowerShell` tool beside `Bash`, so `before-shell` matches both and the neutral `shell` tool maps to both.
- Agents with a shell look for things on their own. In tests, Claude Code found this repo with no skill installed and read the skill file directly, so a reply is never proof that a skill loaded (see [Testing skills](#testing-skills)).
- Claude Code auto-approves its read-only shell commands (`pwd`, `ls`, `find`, `grep`) even when `--allowedTools` names only others, and even with `--permission-mode dontAsk` (which does deny commands that would ask, such as `cat`). A headless run can't be kept from looking around; check its tool calls instead.
- npm installs Claude Code as a `.cmd` shim on Windows, so its arguments pass through cmd.exe. `nak run` passes Claude's settings as a file, not inline JSON, for that reason.

---

## Roadmap

Written for several agents; phases 1–8 were built and proven for Claude Code, Codex and Antigravity (see [One agent for now](#one-agent-for-now)). For now, read "each agent" as Claude Code.

1. **Core + CLI.** Layout, `targets.toml`, the `nak` package, `sync` / `list` / `enable` / `disable`, plan/apply, lock, journal, `undo`, backups, `--json`. *Done when* a core skill appears in every agent on two machines after `git clone` + `nak sync`, and `nak undo` reverts it.
2. **Context control.** `help`, `nak show`, profiles, per-machine state. *Done when* an agent finds and follows a library skill through `help` without linking it.
3. **TUI.** Skills, Profiles, History tabs; plan/apply; live refresh; tmux popup; `/kit`. *Done when* a skill toggled over SSH appears in that server's agent.
4. **Vendor pipeline + testing.** Lock with hashes and scope, `add` / `outdated` / `update` / `audit`, patches, `nak test`, deprecation. *Done when* `nak update` shows diff, audit and tests before applying, and a planted hidden character is caught.
5. **Built-in policy.** `builtins.toml`, settings writers, restart badges. *Done when* a bundled skill set to `off` disappears and other settings keys are unchanged.
6. **Roles + hooks.** `roles/` (generated files), `hooks.yaml` writers, `log-skill-use`, `session-check`, permissions. *Done when* `reviewer` runs read-only and `no-force-push` blocks a force push.
7. **Instructions, project scope + doctor.** `instructions/global.md` written to each agent, `[project]` items, `nak doctor`, local snapshots, Context tab, CI. *Done when* CI passes on a clean container.
8. **MCP + plugins (optional).** `mcp.yaml`, `plugins.toml`, writers, tabs.

---

## Prior art

Built from scratch, borrowing from:

| Tool | Idea taken |
| --- | --- |
| [Microsoft APM](https://github.com/microsoft/apm) | Content-hash locks, hidden-Unicode scan, trust prompts for transitive MCP servers |
| [Vercel skills CLI](https://github.com/vercel-labs/skills) | Symlinks to one canonical copy; running a skill without installing it (→ `help` + `nak show`) |
| [Ruler](https://github.com/intellectronica/ruler) / rulesync / agent_sync | CI drift check with `git status --porcelain` |
| [agent-rules-sync](https://pypi.org/project/agent-rules-sync/) | Session transcripts as a source of usage data (avoiding its two-way sync) |
| chezmoi dotfiles setups | One MCP definition rendered per tool; only remove what the tool added |
| [Plexus](https://minilv.github.io/Plexus/how-to-sync-claude-code-and-codex-skills-mcp.html) | Backups before every write to an agent's files; preview before apply |
| [pstack / poteto.fyi](https://poteto.fyi/en) | Inverse Pyramid of Trust, verification-first, encode lessons in structure |

---

## Forking

The repo holds two kinds of things, kept apart so a fork (or a later split into a `nak` package and a content repo) is easy:

| Framework (nak's own) | Content (yours) |
| --- | --- |
| `nak/`, `pyproject.toml`, `.github/workflows/ci.yml` | skills in `core/` (except the ones on the left), `agents/`, `vendor/`, `patches/`, `deprecated/` |
| `core/help`, `core/kit`, `nak/skills/` (`nak-author`, `skill-scout`) | `profiles/` (except the `kit-*` fixtures), `roles/` (except `kit-reader`) |
| `hooks/log-skill-use.py`, `hooks/session-check.py` | `hooks/hooks.yaml` entries and scripts of your own, `permissions/` |
| test fixtures named `kit-*` (`core/kit-canary`, `core/kit-library-probe`, `roles/kit-reader.md`, `hooks/kit-block.py`, `mcp/kit-echo.py`) | `instructions/global.md`, `builtins.toml`, `targets.toml` choices, `skills.lock`, `mcp.yaml`, `plugins.toml` |

To make it yours: fork, empty the content side, keep `help` and `kit` in `profiles/default.txt`, and check `targets.toml`. Nothing machine-specific is committed (per-machine choices and snapshots live in `~/.config/nak/` and `~/.local/state/nak/`), and CI needs no secrets.

---

## Not proven yet

What's built but not yet shown to work end to end, as of 2026-12-14, with the items only about Codex or Antigravity taken out on 2026-12-30. Each item says what's missing and how to close it. `BUILD-ORDER.md` tracks them too.

**Phase 3 (TUI)**

- **The TUI over SSH, and an agent on Linux.** The TUI was driven by keystrokes in tmux on Ubuntu (WSL) and its links landed, but not over an SSH connection, and no agent there used the skill. WSL has no SSH server and no signed-in agent; both need my sudo password and a sign-in. To close it:

  ```
  wsl -d Ubuntu-22.04
  sudo apt install -y openssh-server && sudo systemctl start ssh
  npm install -g @anthropic-ai/claude-code --prefix ~/.npm-global && ~/.npm-global/bin/claude   # sign in once
  ssh localhost    # then: tmux, nak, tick a skill, a, and ask the agent for it
  ```
- **Keys inside the tmux popup.** The popup binding opened the TUI (its process and screen were captured), but no keys were sent into it; tmux can't send keys to a popup from a script. Needs a manual check.
- **A real agent started from the Launch tab.** Launch was tested with a fake `claude` program that records its arguments; phase 2 proved those flags with the real one. No real interactive session has been started from the TUI.

**Earlier phases, still open**

- **A second machine.** Phase 1's done-when (a skill in the agent on two machines after clone + `nak sync`) has been shown on one Windows PC only.
- **`help` in real sessions.** `nak` isn't on PATH on this machine yet (venv install), so `help` works only in the tests, which provide a shim.
- **Interactive `nak run`.** Proven in print mode only (`claude -p`).

**Phases 4–8**

- **The real-home check for phases 4–8.** Every live proof ran in scratch homes. Applying `builtins.toml`, roles, hooks, permissions, instructions, MCP and plugins into the real `~/.claude`, proving them there and undoing, waits for my approval of its plan.
- **`nak add` / `nak update` against a real remote.** Proven with local git repos as upstreams; a GitHub clone hasn't run. `nak update`'s test step ran with a stand-in in the fast tests; `nak test` itself is proven live.
- **nak's own hooks inside an agent.** `log-skill-use` and `session-check` are tested through the runner, not in a live session.
- **`nak run` with a profile's `tools` or `mcp`.** The flags were proven live in spikes and the commands in fast tests (`--dry-run`); no session has been started with them through `nak run`.

**Authoring (nak new, nak author, TUI)**

- **`nak author` in a real session.** The commands are proven with `--dry-run` and a fake agent; no real session has been started through `nak author` or the TUI's Draft button.
- **`nak test skill-scout`** since it moved into `nak/skills/` hasn't been run.

- **CI's weekly path.** The scheduled `nak outdated` job (opening an issue) hasn't run yet; the push job passes. Docker Desktop wasn't running, so no local container run.

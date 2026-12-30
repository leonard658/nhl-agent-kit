---
name: skill-scout
description: Finds, vets, imports and adapts skills from other people's repos into the nhl-agent-kit. Use when the user wants to find a skill online for some job, judge whether a downloaded skill is any good or safe, import or vendor one, tweak or patch an imported skill, make one their own, or check imported skills for upstream updates. Not for using a skill that's already installed, writing a new skill from scratch, or turning kit skills on and off.
---

# skill-scout: bring other people's skills into the kit

The kit keeps downloaded skills in `vendor/`, pinned in `skills.lock`, and never edits them by hand. Every step below goes through the `nak` command, which audits, diffs and commits. Never copy skill files into the repo yourself, never edit `vendor/` directly, and never push.

Work in the kit repo (the folder holding `targets.toml`). If `nak` isn't on PATH, stop and tell the user.

## 1. Find

1. Ask what job the skill should do if it isn't clear.
2. Check the kit first: `nak list` and `nak list --library`. If a skill there already covers it, say so and stop.
3. Search for candidates. Use whatever search you have: the web, or `gh search code "filename:SKILL.md <topic>"` and `gh search repos "<topic> agent skills"` when `gh` is installed. A skill is a folder holding a `SKILL.md` with `name` and `description` frontmatter.
4. Shortlist at most three. For each, give the repo, the skill's folder path, what it does, recent activity, and stars or other signs it's maintained.

## 2. Judge before adding

For each shortlisted skill, read its `SKILL.md` and every other file in its folder on the web (raw file links or `gh api`). Report:

- **What it actually does**, in two lines, versus what its description claims.
- **Overlap** with kit skills, by name.
- **Risk**: scripts it ships, shell commands it tells the agent to run, network calls, writes outside its folder, hooks or plugin config, anything that replaces a system prompt.
- **Fit**: does it assume one agent (a tool name only one agent has)? Note which agents it suits.
- A recommendation: add, add and patch, fork, or skip.

Let the user choose. Don't add anything they haven't picked.

## 3. Add

```
nak add <owner/repo or URL> --skill <folder path in that repo> [--ref <tag or commit>] [--agents claude,codex]
```

- Run it **without** `--yes` first. It fetches, shows every file as a diff and runs the audit, then stops for confirmation. Show the user the audit, and explain each CONFIRM finding in plain words.
- Hidden-Unicode findings block it. Don't work around them; report them.
- Only after the user says yes, run it again with `--yes`. It writes `vendor/<owner>/<skill>/` and `skills.lock`, then commits.
- Use `--agents` when the skill only suits some agents. Prefer `--ref` with a tag when upstream has releases.
- Adding doesn't turn the skill on. Ask whether to turn it on (add it to a profile, `profiles/<name>.txt`, then `nak plan`, and `nak apply` once they've seen the plan) or leave it in the library, where `help` finds it.

## 4. Adapt

Pick the lighter tool that does the job:

**Small tweaks that should survive upstream updates: `nak patch`.**

1. `nak patch <skill>` makes an editable copy and prints its path.
2. Edit the files there, and only there.
3. `nak patch <skill> --save` shows the change to `vendor/` and the audit. Show the user, and once they agree run it again with `--yes`. It writes `patches/<skill>.patch`, refreshes `vendor/` and `skills.lock`, and commits.
4. `nak patch <skill> --discard` throws the copy away. `nak patch <skill> --remove` drops the patch and goes back to upstream's files.

A patch can't rename a skill. If saving says `stale`, `vendor/` changed since the copy was made (usually an update): copy your edits aside, `--discard`, and start again.

**Big rewrites, or you no longer want upstream's changes: `nak fork`.**

`nak fork <skill>` shows where it moves (`core/<skill>/`, or `agents/<agent>/<skill>/` for a one-agent skill) and the audit. Show it, then run it with `--yes` once the user agrees. The name stays, the lock entry and patch go, and upstream updates stop. After forking, edit the files in `core/<skill>/` directly, like any of the user's own skills.

**After either one:** make sure the skill has a `tests.yaml` (prompts that should and shouldn't trigger it; copy the shape of another skill's) and run `nak test <skill>`. Report pass or fail. Then `nak plan`, and `nak apply` once the user has seen the plan, so agents get the new version.

## 5. Keep up to date

- `nak outdated` lists each imported skill as `current`, `behind`, `path_gone` or `source_gone`.
- For `behind`, run `nak update <skill>` without `--yes`. It shows the diff, the audit and `nak test` on the new version, with the patch reapplied. Summarize what changed upstream and whether it's safe, then take it with `--yes` if the user agrees.
- If the patch no longer applies, offer a fork or a fresh `nak patch` on the new version.
- For `path_gone` or `source_gone`, offer `nak deprecate <skill> --reason "..."`. Never delete a skill.

## Rules

- Show every audit and every diff before a `--yes`. The user approves each one.
- Never edit `vendor/`, `patches/` or `skills.lock` by hand.
- Names are unique across the kit. If `nak add` says `name_taken`, report it; don't rename upstream's files to get around it.
- Commits are local. Don't push unless the user asks.

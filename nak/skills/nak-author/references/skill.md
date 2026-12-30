# Writing a new skill

## Create it

```
nak new skill <name> --description "<what it does>. Use when <situations>."
```

- Names are lowercase with hyphens and unique across the whole kit; the command refuses a name in use.
- A skill that only works in one agent: add `--agent claude` (or `codex`, `antigravity`). Its name needs that agent's prefix (`cc-`, `cx-`, `ag-`). Everything else goes in `core/` and must work in every agent.

It writes `SKILL.md` and `tests.yaml` and prints the folder.

## Write SKILL.md

- **The description decides when it's used.** Agents see only the name and description until they load the skill. Lead with what it does, then when to use it, then what it's not for if a neighbouring skill could be confused with it. One line, no command names (an agent that sees a command in the description may run it without loading the skill).
- **The body is instructions for an agent that has never seen this task.** Concrete steps in order, the commands to run, how to check the result, and what to do when something fails. Short beats complete: only what the agent wouldn't do right on its own.
- Longer reference material goes in `references/<topic>.md`, linked from the body. Scripts go in `scripts/`, use relative paths, and are plain bash or Python.

## Write tests.yaml

```yaml
should_trigger:
  - "a real request a person would type, that this skill should handle"
  - "another, worded differently"
should_not_trigger:
  - "a nearby request that belongs to another skill"
  - "something unrelated"
```

Use the user's real wording, never the skill's name. Two or three of each.

## Check it

1. `nak audit <name>` if it has scripts or shell commands. Show the user every confirm finding.
2. `nak test <name>` runs the prompts in each signed-in agent. It costs model calls; tell the user before running it. If a should-trigger case fails, sharpen the description, not the test.
3. Decide with the user: always on (add it to a profile, `profiles/<name>.txt`; costs context in every session) or in the library, where `help` finds it on request (do nothing). Most skills belong in the library.
4. `nak plan`, show it, then `nak apply --yes` once the user agrees.

# Writing a hook

A hook is a script the agent app runs automatically at a fixed point. The model doesn't choose whether it runs, so it turns a rule into a guarantee. Use one only for a rule that must always hold; anything that needs judgment is a skill.

## Create it

```
nak new hook <name> --event <event> --about "<one line: what it enforces>"
```

| Event | When it runs | Typical use |
| --- | --- | --- |
| `before-shell` | before the agent runs a shell command | block a dangerous command |
| `after-edit` | after the agent edits a file | format or lint it, send problems back |
| `session-start` | when a session starts | one line of context |
| `stop` | when the agent says it's done | run the tests, keep it going if they fail |
| `skill-loaded` | when a skill loads (Claude Code only) | logging |

Options: `--lang sh` for bash instead of Python, `--agents claude,codex` to limit it, `--match agent=Matcher` for the agent's own matcher, `--timeout <seconds>`.

It writes `hooks/<name>.py` (or `.sh`) from a template and adds the `hooks/hooks.yaml` entry turned **off**.

## Write the script

- The template reads one JSON object on stdin: `agent`, `event`, `tool`, `command`, `path`, `skill`, `cwd`, and the agent's own payload as `raw`. The same script works in every agent.
- Exit 0 allows. Exit 2 blocks, with a short reason on stderr (the agent sees it). Any other exit counts as the hook failing, and the action is allowed.
- At `session-start`, what it prints goes to the agent as context. Print nothing when there's nothing to say.
- Keep it fast and quiet: it runs on every matching event. No network calls unless the user asked for them.

## Check it

1. `nak audit hooks/<name>.py` and show the user the findings.
2. `nak hook <name> --agent claude --event <event> --sample` feeds it a made-up payload (a shell command `echo nak-sample`, or an edit of `sample.txt`). To test a case it should block, pipe your own payload instead: `echo '{"tool_name": "Bash", "tool_input": {"command": "..."}}' | nak hook <name> --agent claude --event before-shell`. Exit 2 means it would block.
3. Show the user the script. Only after they've read it: `nak enable --hook <name>`.
4. `nak plan`, show it, then `nak apply --yes` once the user agrees. Codex runs a new or changed hook only after the user trusts it in its `/hooks` review; tell them.

`nak disable --hook <name>` turns it off again.

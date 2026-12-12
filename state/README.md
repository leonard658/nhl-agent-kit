# state/

A snapshot of each machine's setup, so every machine can be seen from any machine (the TUI's Machines tab).

## What goes here

`<hostname>.json`, **written by `nak sync` only**. It records what is linked per agent, which MCP servers exist and which still need sign-in, drift, and when it last synced.

## Rules

- Never edit these by hand.
- No secrets, tokens or file contents: names and statuses only.
- Live, interactive changes to a machine happen on that machine, through `nak` (over SSH if needed). These files are read-only snapshots, as fresh as each machine's last sync.

# Adding an MCP server

An MCP server gives the agent new tools. Each server's tool list costs context in every session, so first check whether a skill that drives a good CLI (`gh`, `psql`) would do the job; prefer that when it would.

## Find out how the server runs

Read the server's own docs (its README) and note:

- **Remote** (an HTTPS URL), **local command** (e.g. `npx -y <package>`, `uvx <package>`), or a **script** kept in the kit's `mcp/` folder.
- Which environment variables it needs. Only their **names** go in the kit, never values.
- For a remote server with a token: the variable that holds the token.

## Add it

```
nak new mcp <name> --url https://...                     [--token-env GITHUB_MCP_PAT]
nak new mcp <name> --command npx --arg=-y --arg <package> [--env-var SOME_KEY]
nak new mcp <name> --script <file in mcp/>               [--arg ...]
```

More options: `--approve` (its tools run without asking), `--about "<comment>"`. Use `--arg=-y` (with `=`) for an argument that starts with `-`.

The command adds the entry to `mcp.yaml` and refuses anything that looks like a secret value. If it refuses, fix the input; never edit around it.

## Check it

1. If it runs a command or script, look it up before running it: what it is and who publishes it. Show the user. For a script in `mcp/`, run `nak audit mcp`.
2. `nak plan` shows the command that adds it.
3. `nak apply --yes` once the user agrees. New sessions pick it up.
4. Servers that need a sign-in: `nak doctor` lists them; the user signs in once on each machine.

`nak disable --mcp <name>` turns it off; `nak enable --mcp <name>` back on.

# mcp/

Scripts for MCP servers that `mcp.yaml` (at the repo root) runs with nak's own Python. Servers that come from elsewhere (`npx …`, a URL) need nothing here; they're declared in `mcp.yaml` only.

## What goes here

```
mcp/
└── kit-echo.py     # test fixture: a standard-library MCP server with one tool, kit_echo
```

```yaml
# mcp.yaml
kit-echo:
  script: kit-echo.py           # in mcp/: run with nak's Python
```

## How nak uses it

`nak` writes each server from `mcp.yaml` into every agent (README "MCP servers and plugins"): Claude Code through `claude mcp add-json --scope user`, Codex as `[mcp_servers.<name>]` in nak's block of `config.toml`, Antigravity in `~/.gemini/config/mcp_config.json`. A `script:` becomes nak's Python plus the script's absolute path.

## Rules

- Standard library only, so a server here runs wherever nak runs.
- No secrets in scripts or in `mcp.yaml`: name the environment variable (`token_env`, `env_vars`), never the value.
- `kit-echo.py` is a test fixture; remove it with the other `kit-*` fixtures once the framework is done.

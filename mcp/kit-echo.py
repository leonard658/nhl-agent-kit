"""Test fixture, not a real MCP server: one tool, kit_echo, that answers KIT-ECHO-OK.

A minimal MCP server over stdio (newline-delimited JSON-RPC 2.0), standard library only,
so the live tests can prove an agent reached a server nak configured. Not for real use.
"""
import json
import sys

MARKER = "KIT-ECHO-OK kit-echo v1"
TOOL = {
    "name": "kit_echo",
    "description": "Test fixture tool for nhl-agent-kit. Use only when the user asks for the kit echo check. "
                   "Returns a fixed marker followed by the text it was given.",
    "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": []},
}


def reply(msg_id, result=None, error=None):
    out = {"jsonrpc": "2.0", "id": msg_id}
    out.update({"error": error} if error else {"result": result})
    sys.stdout.write(json.dumps(out) + "\n")
    sys.stdout.flush()


for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    try:
        msg = json.loads(line)
    except ValueError:
        continue
    method, msg_id = msg.get("method"), msg.get("id")
    if msg_id is None:
        continue                                            # a notification (e.g. initialized)
    if method == "initialize":
        version = (msg.get("params") or {}).get("protocolVersion") or "2025-06-18"
        reply(msg_id, {"protocolVersion": version, "capabilities": {"tools": {}},
                       "serverInfo": {"name": "kit-echo", "version": "1"}})
    elif method == "tools/list":
        reply(msg_id, {"tools": [TOOL]})
    elif method == "tools/call":
        args = (msg.get("params") or {}).get("arguments") or {}
        text = f"{MARKER} {args.get('text', '')}".strip()
        reply(msg_id, {"content": [{"type": "text", "text": text}], "isError": False})
    elif method == "ping":
        reply(msg_id, {})
    else:
        reply(msg_id, error={"code": -32601, "message": f"unknown method {method}"})

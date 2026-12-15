"""Test fixture, not a real hook: blocks any shell command containing KIT-BLOCK-ME.

Off in hooks.yaml (enabled: false); the live tests turn it on in a scratch copy of the
repo. Input: nak hook's neutral JSON on stdin. Exit 2 blocks, with the reason on stderr.
Each block is also logged to $NAK_STATE_DIR/kit-block.log, so a test can tell the hook
did it (an agent's own sandbox can refuse a command too).
"""
import json
import os
import sys

payload = json.load(sys.stdin)
if "KIT-BLOCK-ME" in (payload.get("command") or ""):
    try:
        d = os.environ.get("NAK_STATE_DIR")
        if d:
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "kit-block.log"), "a", encoding="utf-8") as f:
                f.write(json.dumps({"agent": payload.get("agent"), "command": payload.get("command")}) + "\n")
    except OSError:
        pass
    sys.stderr.write("kit-block: blocked a command containing KIT-BLOCK-ME\n")
    sys.exit(2)

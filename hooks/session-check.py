"""nak's own hook: at session start, tell the agent what in the kit needs attention.

Runs `nak doctor --quick --json` with nak's own Python (NAK_PYTHON, NAK_REPO from nak hook)
and prints one line only when the kit itself has something waiting (changes not applied,
drift since the last apply, errors), so a clean setup costs no context. Never blocks;
any problem is ignored.
"""
import json
import os
import subprocess
import sys

try:
    r = subprocess.run([os.environ["NAK_PYTHON"], "-m", "nak", "--repo", os.environ["NAK_REPO"], "doctor", "--quick",
                        "--json"], capture_output=True, text=True, encoding="utf-8", timeout=30, stdin=subprocess.DEVNULL)
    body = json.loads(r.stdout)
    checks = body["data"]["checks"] if body.get("ok") else []
except Exception:
    sys.exit(0)
KIT = ("repo", "plan", "drift", "vendor")              # the kit's own state, not the user's agent settings
notes = [c["message"] for c in checks if c["level"] != "ok" and c["name"] in KIT]
if notes:
    more = f" (+{len(notes) - 1} more; run nak doctor)" if len(notes) > 1 else ""
    print(f"nak: {notes[0]}{more}")

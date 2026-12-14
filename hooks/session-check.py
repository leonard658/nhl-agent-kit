"""nak's own hook: at session start, tell the agent if the kit has changes not applied.

Runs `nak plan --json` with nak's own Python (NAK_PYTHON, NAK_REPO from nak hook) and
prints one line only when something is waiting, so a clean setup costs no context.
Never blocks; any problem is ignored.
"""
import json
import os
import subprocess
import sys

try:
    r = subprocess.run([os.environ["NAK_PYTHON"], "-m", "nak", "--repo", os.environ["NAK_REPO"], "plan", "--json"],
                       capture_output=True, text=True, encoding="utf-8", timeout=20, stdin=subprocess.DEVNULL)
    body = json.loads(r.stdout)
except Exception:
    sys.exit(0)
if not body.get("ok"):
    print(f"nak: the agent kit has a problem ({body['error']['message']}); run nak plan to see it.")
else:
    d = body["data"]
    n = len(d["changes"]) + sum(1 for f in d.get("files", []) if f["kind"] != "nak")
    if n:
        print(f"nak: {n} change(s) from the agent kit aren't applied on this machine yet; run nak apply.")

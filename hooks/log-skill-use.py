"""nak's own hook: appends one line per skill load to ~/.local/state/nak/usage.jsonl.

nak hook gives it {"agent", "skill", ...} on stdin and NAK_STATE_DIR in the environment.
`nak doctor` and the TUI read the file to count uses (and find skills unused for 60 days).
Never blocks: any problem is ignored, so a skill always loads.
"""
import json
import os
import sys
import time
from pathlib import Path

try:
    payload = json.load(sys.stdin)
    if payload.get("skill"):
        d = Path(os.environ["NAK_STATE_DIR"])
        d.mkdir(parents=True, exist_ok=True)
        line = {"time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "agent": payload.get("agent"),
                "skill": payload["skill"]}
        with open(d / "usage.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(line) + "\n")
except Exception:
    pass

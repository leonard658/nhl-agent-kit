"""Test fixture, not a real hook: blocks any shell command containing KIT-BLOCK-ME.

Off in hooks.yaml (enabled: false); the live tests turn it on in a scratch copy of the
repo. Input: nak hook's neutral JSON on stdin. Exit 2 blocks, with the reason on stderr.
"""
import json
import sys

payload = json.load(sys.stdin)
if "KIT-BLOCK-ME" in (payload.get("command") or ""):
    sys.stderr.write("kit-block: blocked a command containing KIT-BLOCK-ME\n")
    sys.exit(2)

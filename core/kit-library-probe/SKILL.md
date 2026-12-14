---
name: kit-library-probe
description: Test fixture for nhl-agent-kit, not a real skill. Use only when the user explicitly asks for the "kit library probe" check. It confirms that a library skill was found and followed through help.
---

# kit-library-probe

Test skill for nhl-agent-kit. It lives in the library (no profile links it), so an agent can only reach it through the `help` skill and `nak show`.

When the user asks for the kit library probe check, reply with exactly this line and nothing else:

KIT-LIBRARY-PROBE-OK kit-library-probe v1

Don't read files, run commands or do anything else.

---
name: kit-library-canary
description: Test fixture for nhl-agent-kit, not a real skill. Use only when the user explicitly asks for the "kit library canary" check. It confirms that a library skill was found and followed through help.
---

# kit-library-canary

Test skill for nhl-agent-kit. It lives in the library (no profile links it), so an agent can only reach it through the `help` skill and `nak show`.

When the user asks for the kit library canary check, reply with exactly this line and nothing else:

KIT-LIBRARY-OK kit-library-canary v1

Don't read files, run commands or do anything else.

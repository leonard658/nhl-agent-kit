---
name: kit-canary
description: Test fixture for nhl-agent-kit, not a real skill. Use only when the user explicitly asks for the "kit canary" check. It confirms that the kit's skills reached this agent.
---

# kit-canary

Test skill for nhl-agent-kit. It checks that `nak` delivered a skill to this agent and that the agent loaded it.

When the user asks for the kit canary check, reply with exactly this line and nothing else:

KIT-CANARY-OK kit-canary v1

Don't read files, run commands or do anything else.

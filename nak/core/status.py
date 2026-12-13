"""Which agents are installed on this machine and which are signed in. Read-only.

Each agent's `auth` command in targets.toml reports sign-in without calling a model:
exit 0 means signed in, anything else means not. Signing in is optional: nak links
skills for every agent either way; this only tells you (and the TUI's Agents tab, and
the live checks) which agents can actually run right now.
"""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass

from nak.core.state import Agent

TIMEOUT = 20


@dataclass(frozen=True)
class AgentStatus:
    id: str
    name: str
    cli: str
    installed: bool             # the agent's CLI is on PATH
    signed_in: bool | None      # None: not installed, no auth command, or the check didn't answer
    detail: str                 # what the agent said, or why we couldn't tell

    @property
    def state(self) -> str:
        if not self.installed:
            return "not installed"
        return {True: "signed in", False: "signed out", None: "unknown"}[self.signed_in]

    def to_dict(self) -> dict:
        return {**asdict(self), "state": self.state}


def _first_line(text: str) -> str:
    for line in text.splitlines():
        line = line.strip()
        if line and not line.upper().startswith("WARNING"):
            return line[:160]
    return ""


def agent_status(agent: Agent, env: dict | None = None, timeout: float = TIMEOUT) -> AgentStatus:
    env = dict(os.environ if env is None else env)
    exe = shutil.which(agent.cli, path=env.get("PATH"))
    base = dict(id=agent.id, name=agent.name, cli=agent.cli)
    if exe is None:
        return AgentStatus(**base, installed=False, signed_in=None, detail=f"`{agent.cli}` not found on PATH")
    auth = agent.config.get("auth")
    if not auth:
        return AgentStatus(**base, installed=True, signed_in=None, detail="no auth command in targets.toml")
    cmd = shlex.split(auth)
    tool = shutil.which(cmd[0], path=env.get("PATH"))
    if tool is None:
        return AgentStatus(**base, installed=True, signed_in=None, detail=f"`{cmd[0]}` not found on PATH")
    try:
        r = subprocess.run([tool, *cmd[1:]], env=env, stdin=subprocess.DEVNULL, capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return AgentStatus(**base, installed=True, signed_in=None, detail=f"`{auth}` didn't answer in {timeout:g}s")
    except OSError as e:
        return AgentStatus(**base, installed=True, signed_in=None, detail=f"`{auth}` failed to start: {e}")
    said = _first_line(r.stdout) or _first_line(r.stderr)
    return AgentStatus(**base, installed=True, signed_in=r.returncode == 0, detail=said)


def all_status(agents: dict[str, Agent], env: dict | None = None, timeout: float = TIMEOUT) -> dict[str, AgentStatus]:
    """Every agent at once (in parallel: each check starts a CLI)."""
    with ThreadPoolExecutor(max_workers=max(1, len(agents))) as pool:
        futures = {a: pool.submit(agent_status, agent, env, timeout) for a, agent in agents.items()}
        return {a: f.result() for a, f in futures.items()}

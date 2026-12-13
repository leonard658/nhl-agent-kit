"""Live check that kit-canary loads in each real agent (opt-in: pytest -m live).

The reply alone proves nothing: an agent with a shell can search the disk, find
this repo and read core/kit-canary/SKILL.md itself (Claude Code did exactly that).
So each case reads the agent's own event stream and requires evidence that the
skill came from the agent's skill folder:

  claude       only the Skill tool is available (--tools Skill, no MCP servers), the
               init event lists kit-canary, and a Skill call names kit-canary
  antigravity  a read_file call on the installed copy of SKILL.md (it has no tool limit,
               so the check is also that no tool call touched this repo)

Each agent also runs once with no skill installed (a control): it must not trigger
or produce the marker.

For now the skill goes in each agent's project-scope skill folder inside a temp
project, so the real home is never written. Runs with the real environment (real
home) because agents keep their sign-in there.
"""
import json
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[1]
SKILL = REPO / "core" / "kit-canary"
MARKER = "KIT-CANARY-OK kit-canary v1"


@dataclass
class Evidence:
    reply: str = ""
    delivered: bool | None = None       # None = this agent doesn't report its skills
    triggered: bool = False
    tool_calls: list = field(default_factory=list)


def _events(stdout: str):
    for line in stdout.splitlines():
        try:
            yield json.loads(line)
        except ValueError:
            continue


def claude_evidence(stdout: str, skill_md: Path) -> Evidence:
    ev = Evidence()
    for e in _events(stdout):
        if e.get("type") == "system" and e.get("subtype") == "init":
            ev.delivered = "kit-canary" in (e.get("skills") or [])
        elif e.get("type") == "assistant":
            for c in e["message"]["content"]:
                if c.get("type") == "tool_use":
                    ev.tool_calls.append((c["name"], c["input"]))
                    if c["name"] == "Skill" and c["input"].get("skill") == "kit-canary":
                        ev.triggered = True
        elif e.get("type") == "result":
            ev.reply = e.get("result") or ""
    return ev


def antigravity_evidence(stdout: str, skill_md: Path) -> Evidence:
    ev = Evidence()
    want = str(skill_md.resolve()).lower()
    for e in _events(stdout):
        step = e.get("step_update") or {}
        if step.get("tool_name") and step.get("state") == "DONE":
            params = step.get("tool_info", {}).get("parameters", {})
            ev.tool_calls.append((step["tool_name"], params))
            if step["tool_name"] == "read_file" and str(Path(params.get("Path", ""))).lower() == want:
                ev.triggered = True
        if e.get("event") == "result":
            ev.reply = e["result"].get("response") or ""
    return ev


# agent -> (project-scope skill folder, command, evidence parser). Test-only knowledge for
# now; it moves into targets.toml if nak ever writes project scope.
AGENTS = {
    "claude": (".claude/skills",
               lambda p: ["claude", "-p", p, "--model", "haiku", "--tools", "Skill", "--strict-mcp-config",
                          "--output-format", "stream-json", "--verbose"],
               claude_evidence),
    "antigravity": (".agents/skills",
                    lambda p: ["agy", "-p", p, "--output-format", "stream-json"],
                    antigravity_evidence),
}
# Codex (`.agents/skills`, `codex exec --json`) is added once it's signed in and its
# event stream has been inspected; see BUILD-ORDER.md.

_tests = yaml.safe_load((SKILL / "tests.yaml").read_text(encoding="utf-8"))
CASES = [(agent, kind, prompt, True)
         for agent in AGENTS
         for kind in ("should_trigger", "should_not_trigger")
         for prompt in _tests[kind]]
CASES += [(agent, "control_no_skill", _tests["should_trigger"][0], False) for agent in AGENTS]


def run_agent(agent: str, prompt: str, project: Path, env: dict) -> Evidence:
    folder, command, parse = AGENTS[agent]
    cmd = command(prompt)
    exe = shutil.which(cmd[0], path=env.get("PATH"))
    if exe is None:
        pytest.skip(f"{agent} CLI not installed")
    cmd[0] = exe
    run = subprocess.run(cmd, cwd=project, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                         text=True, encoding="utf-8", errors="replace", timeout=300)
    if run.returncode != 0 and not run.stdout.strip():
        pytest.fail(f"{agent} failed (exit {run.returncode}): {run.stderr.strip()[-400:]}")
    return parse(run.stdout, project / folder / "kit-canary" / "SKILL.md")


@pytest.mark.live
@pytest.mark.parametrize("agent,kind,prompt,installed", CASES)
def test_canary(agent, kind, prompt, installed, tmp_path, real_env):
    project = tmp_path / "project"
    project.mkdir()
    if installed:
        shutil.copytree(SKILL, project / AGENTS[agent][0] / "kit-canary")
    ev = run_agent(agent, prompt, project, real_env)
    detail = f"reply={ev.reply[:200]!r} tools={ev.tool_calls}"

    assert not any(str(REPO).lower() in json.dumps(args).lower() for _, args in ev.tool_calls), \
        f"a tool call touched the repo, so the reply can't prove the skill loaded: {detail}"
    if ev.delivered is not None:
        assert ev.delivered == installed, f"skill listed by the agent: {ev.delivered}, installed: {installed}"
    if kind == "should_trigger":
        assert ev.triggered, f"no evidence the skill was loaded from the skill folder: {detail}"
        assert MARKER in ev.reply, detail
    else:
        assert not ev.triggered, f"skill loaded but shouldn't have: {detail}"
        assert MARKER not in ev.reply, detail

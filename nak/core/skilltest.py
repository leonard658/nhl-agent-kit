"""nak test: does a skill trigger when it should, and only then? Runs the real agents.

    report = skilltest.run_tests("fix-root-cause", folder, agents, env=os.environ)

A skill's tests.yaml:

    should_trigger:     [prompts that must load the skill]
    should_not_trigger: [prompts that must not]

Each signed-in agent that has a runner in nak/liveproof.py gets a scratch project
holding only a copy of the skill in its project-scope skills folder (targets.toml
`project_skills`), and runs every prompt headless. Whether the skill loaded is read
from the agent's own event stream (liveproof's evidence rules), never from the reply.
Every agent also runs a control: the first should_trigger prompt with the skill absent,
which must not trigger. If the skill is installed for real in the agent's user folder,
the control can't tell anything and is skipped with a note.

No tool call may name the repo: the reply could then come from the agent reading the
repo itself. The scratch project is deleted afterwards. Codex runs in one shared test
home, ~/.nak-test/codex-home (liveproof.codex_home: its Windows sandbox is set up once,
not once per run), whose sign-in copy is removed after each run. Event streams are kept under
~/.local/state/nak/tests/<skill>/<when>/ for a look afterwards.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from nak.core import paths
from nak.core.errors import CoreError
from nak.core.state import Agent

KINDS = ("should_trigger", "should_not_trigger")


class TestError(CoreError):
    pass


def load_cases(folder: Path) -> dict[str, list[str]]:
    import yaml
    f = folder / "tests.yaml"
    if not f.is_file():
        raise TestError("no_tests", f"{folder.name} has no tests.yaml (every skill needs one; see README \"Testing skills\")")
    try:
        data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        raise TestError("bad_tests", f"{f}: {e}") from None
    if not isinstance(data, dict):
        raise TestError("bad_tests", f"{f}: expected should_trigger / should_not_trigger lists")
    unknown = sorted(set(data) - set(KINDS))
    if unknown:
        raise TestError("bad_tests", f"{f}: unknown key(s) {', '.join(unknown)}")
    out = {}
    for k in KINDS:
        v = data.get(k) or []
        if not isinstance(v, list) or not all(isinstance(p, str) and p.strip() for p in v):
            raise TestError("bad_tests", f"{f}: {k} must be a list of prompts")
        out[k] = v
    if not out["should_trigger"]:
        raise TestError("bad_tests", f"{f}: needs at least one should_trigger prompt")
    return out


@dataclass
class Case:
    agent: str
    kind: str                   # should_trigger | should_not_trigger | control
    prompt: str
    status: str = "pending"     # passed | failed | skipped
    detail: str = ""
    triggered: bool | None = None
    delivered: bool | None = None
    tool_calls: list = field(default_factory=list)
    reply: str = ""
    log: str = ""

    def to_dict(self) -> dict:
        return {"agent": self.agent, "kind": self.kind, "prompt": self.prompt, "status": self.status,
                "detail": self.detail, "triggered": self.triggered, "delivered": self.delivered,
                "tool_calls": [[n, a] for n, a in self.tool_calls][:20], "reply": self.reply[:500], "log": self.log}


# ---------------------------------------------------------------- one agent run

def _project_folder(agent: Agent) -> str | None:
    return agent.config.get("project_skills")


def _evidence(agent_id: str, prompt: str, project: Path, env: dict, skill: str, folder_rel: str,
              codex_auth: Path):
    """Run one prompt in one agent; liveproof.Evidence. Raises liveproof.AgentMissing."""
    from nak import liveproof
    skill_md = project / folder_rel / skill / "SKILL.md"
    if agent_id == "claude":
        return liveproof.claude(prompt, project, env, skill=skill)
    if agent_id == "antigravity":
        return liveproof.antigravity(prompt, project, env, skill_md)
    if agent_id == "codex":
        with liveproof.codex_home(codex_auth) as home:      # shared test home; sign-in copy removed after
            return liveproof.codex(prompt, project, {**env, "CODEX_HOME": str(home)}, skill_md,
                                   project / folder_rel, skill=skill)
    raise liveproof.AgentMissing(f"nak test has no runner for {agent_id}")


RUNNERS = {"claude", "antigravity", "codex"}


def _installed_for_real(agent: Agent, skill: str) -> bool:
    return os.path.lexists(agent.skills / skill)


def _run_agent(agent: Agent, skill: str, folder: Path, cases: dict[str, list[str]], env: dict, repo: Path,
               work: Path, logs: Path, evidence=_evidence) -> list[Case]:
    from nak import liveproof
    rel = _project_folder(agent)
    todo = [Case(agent.id, k, p) for k in KINDS for p in cases[k]]
    todo.append(Case(agent.id, "control", cases["should_trigger"][0]))
    real = _installed_for_real(agent, skill)
    codex_auth = Path(env["CODEX_HOME"]) if env.get("CODEX_HOME") else paths.home() / ".codex"
    for i, c in enumerate(todo):
        if c.kind == "control" and real:
            c.status, c.detail = "skipped", f"{skill} is installed for real in {agent.skills}, so a control can't tell anything"
            continue
        project = work / f"{agent.id}-{i}" / "project"
        project.mkdir(parents=True)
        if c.kind != "control":
            shutil.copytree(folder, project / rel / skill)
        aenv = liveproof.agent_env(env, project, repo)
        try:
            ev = evidence(agent.id, c.prompt, project, aenv, skill, rel, codex_auth)
        except liveproof.AgentMissing as e:
            c.status, c.detail = "skipped", str(e)
            continue
        c.triggered, c.delivered, c.tool_calls, c.reply = ev.triggered, ev.delivered, ev.tool_calls, ev.reply
        log = logs / f"{agent.id}-{i:02d}-{c.kind}.jsonl"
        try:
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text(ev.raw, encoding="utf-8")
            c.log = str(log)
        except OSError:
            pass
        c.status, c.detail = _judge(c, ev, repo)
    return todo


def _judge(c: Case, ev, repo: Path) -> tuple[str, str]:
    from nak import liveproof
    if ev.error:
        return "failed", f"the agent failed: {ev.error}"
    if any(liveproof.mentions_repo(a, repo) for _, a in ev.tool_calls):
        return "failed", "a tool call named the repo, so this run proves nothing"
    want = c.kind == "should_trigger"
    if c.kind == "should_trigger" and ev.delivered is False:
        return "failed", "the agent didn't list the skill (not delivered)"
    if ev.triggered != want:
        if want:
            return "failed", "no evidence the skill loaded from its skill folder"
        return "failed", "the skill loaded but shouldn't have" if c.kind != "control" else \
            "triggered with the skill absent: the evidence rule is broken"
    return "passed", "loaded from the skill folder" if want else "not loaded"


# ---------------------------------------------------------------- all agents

def run_tests(skill: str, folder: Path, agents: dict[str, Agent], env: dict | None = None,
              repo: Path | None = None, only: str | None = None, statuses=None, evidence=_evidence) -> dict:
    """Run a skill's tests.yaml in every signed-in agent (or `only` that one).
    statuses: {agent id: AgentStatus} (default: checked now)."""
    from nak.core import status as statusmod
    env = dict(os.environ if env is None else env)
    repo = repo or paths.repo_root()
    cases = load_cases(folder)
    if only is not None and only not in agents:
        raise TestError("unknown_agent", f"no agent '{only}' in targets.toml ({', '.join(agents)})")
    chosen = {a: ag for a, ag in agents.items() if only in (None, a)}
    statuses = statuses or statusmod.all_status(chosen, env)
    per_agent, runnable = {}, {}
    for a, ag in chosen.items():
        s = statuses[a]
        if a not in RUNNERS or not _project_folder(ag):
            per_agent[a] = {"status": "skipped", "detail": "nak test can't run this agent yet "
                                                          "(no runner, or no project_skills in targets.toml)"}
        elif not s.signed_in:
            per_agent[a] = {"status": "skipped", "detail": f"{s.state}: {s.detail}"}
        else:
            per_agent[a] = {"status": "ran", "detail": ""}
            runnable[a] = ag
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    logs = paths.home() / ".local" / "state" / "nak" / "tests" / skill / stamp
    work = Path(tempfile.mkdtemp(prefix="nak-test-"))
    try:
        with ThreadPoolExecutor(max_workers=max(1, len(runnable))) as pool:
            futures = {a: pool.submit(_run_agent, ag, skill, folder, cases, env, repo, work / a, logs, evidence)
                       for a, ag in runnable.items()}
            results = [c for a in runnable for c in futures[a].result()]
    finally:
        shutil.rmtree(work, ignore_errors=True)
    ran = [c for c in results if c.status != "skipped"]
    failed = [c for c in ran if c.status == "failed"]
    return {"skill": skill, "agents": per_agent, "cases": [c.to_dict() for c in results],
            "ran": len(ran), "failed": len(failed), "passed": (not failed) if ran else None,
            "logs": str(logs) if ran else None}

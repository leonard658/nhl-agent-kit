"""Live proof of phase 2 (opt-in: pytest -m live): each real agent finds a library skill
through help and follows it, with the library skill never linked.

Setup per case, in a temp project used as nak's home (like test_live_canary.py):
  - `nak --home <project> apply` links the default profile (help, kit-canary) into the
    project-scope skill folders. kit-library-probe stays in the library.
  - `nak` is reached through a shim folder outside the repo and the project, first on PATH
    (Codex's in ~/.nak-test, which its sandbox users can read); nak's own config and state
    are moved out of the project after install. The
    agent's environment has every other mention of the repo removed, so the only way
    to the library is the nak command.

Evidence (nak/liveproof.py help_chain), from the agent's own event stream:
  help loaded from the skill folder (Claude: a Skill call; Codex and Antigravity: a read
  of the installed help/SKILL.md), then `nak list --library`, then
  `nak show kit-library-probe`, no tool call opening kit-library-probe/SKILL.md or
  naming the repo, and the marker in the reply.

Claude Code gets only the Skill and Bash tools; Bash is allowed for `nak` and runs in
dontAsk mode, which denies other commands except Claude Code's read-only built-ins
(pwd, ls, find still ran in a control). The repo guard covers those.
Control: with help disabled (`nak disable help`) the agent must not show the library
skill or print the marker (Claude, Codex; Antigravity found nak on PATH by itself, so its
control only checks the evidence rule never credits help). help's should_not_trigger
prompts must not load help.
"""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from nak import liveproof
from nak.conftest import REAL_HOME
from nak.core import state as statemod
from nak.core import status as statusmod

REPO = Path(__file__).resolve().parents[1]
LIB = "kit-library-probe"
MARKER = "KIT-LIBRARY-PROBE-OK kit-library-probe v1"
FOLDER = {"claude": ".claude/skills", "codex": ".agents/skills", "antigravity": ".agents/skills"}
INSTALL_MODE = {"antigravity": "copy"}
CLAUDE_ALLOWED = ["Bash(nak:*)"]
# Controls where the agent must not reach the library at all. Antigravity can't be limited
# to some tools: in a control run it read the .nak-copy marker of its kit-canary copy, ran
# `Get-Command nak` and used it. nak is meant to be on PATH, so that is allowed; its control
# only checks that the evidence rule (help first) never credits help.
STRICT_CONTROL = ("claude", "codex")

_tests = yaml.safe_load((REPO / "core" / "help" / "tests.yaml").read_text(encoding="utf-8"))
CASES = [(agent, kind, prompt, True)
         for agent in FOLDER
         for kind in ("should_trigger", "should_not_trigger")
         for prompt in _tests[kind]]
CASES += [(agent, "control_no_help", _tests["should_trigger"][0], False) for agent in FOLDER]

LOGS = Path(os.environ.get("NAK_LIVE_LOGS", "")) if os.environ.get("NAK_LIVE_LOGS") else None
_signed_in: dict = {}


def require_signed_in(agent: str, env: dict):
    if agent not in _signed_in:
        _signed_in[agent] = statusmod.agent_status(statemod.load_agents(REPO)[agent], env)
    s = _signed_in[agent]
    if not s.signed_in:
        pytest.skip(f"{agent}: {s.state} ({s.detail})")


def nak_cli(project: Path, env: dict, *argv) -> dict:
    run = subprocess.run([sys.executable, "-m", "nak", "--home", str(project), "--repo", str(REPO), *argv, "--json"],
                         cwd=project, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                         encoding="utf-8")
    body = json.loads(run.stdout)
    assert run.returncode == 0, run.stdout + run.stderr
    return body["data"]


def shim(bin_dir: Path) -> Path:
    """`nak` on PATH, for cmd/PowerShell (nak.cmd) and bash (nak), outside the repo and the
    workspace. Rewritten on each call; the content depends only on this Python."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    py = Path(sys.executable)
    (bin_dir / "nak.cmd").write_text(f'@"{py}" -m nak %*\r\n', encoding="utf-8")
    (bin_dir / "nak").write_text(f'#!/bin/sh\nexec "{py.as_posix()}" -m nak "$@"\n', encoding="utf-8", newline="\n")
    os.chmod(bin_dir / "nak", 0o755)
    return bin_dir


def setup(tmp_path: Path, real_env: dict, agent: str, with_help: bool) -> tuple[Path, dict]:
    project = tmp_path / "project"
    project.mkdir()
    env = liveproof.agent_env(real_env, project, REPO)
    require_signed_in(agent, env)
    if not with_help:
        nak_cli(project, env, "disable", "help")
    mode = ["--mode", INSTALL_MODE[agent]] if agent in INSTALL_MODE else []
    d = nak_cli(project, env, "apply", "--yes", *mode)
    liveproof.strip_to_skills(project)          # roles, hooks etc. would be project-scope config here
    assert d["applied"]
    for folder in set(FOLDER.values()):
        assert os.path.lexists(project / folder / "kit-canary")
        assert os.path.lexists(project / folder / "help") == with_help
        assert not os.path.lexists(project / folder / LIB)                  # library only

    # Nothing of nak's may lie in the workspace except the skill links: an agent that can't
    # be limited to some tools (Antigravity) explored it in a control run, found nak's config
    # and the shim, and reached the library without help. So nak's config and state move
    # out, and the agent's nak reads them there.
    nak_home = tmp_path / "nak-home"
    nak_home.mkdir()
    for d in (".config", ".local"):                 # .config exists only after nak disable
        if (project / d).exists():
            shutil.move(project / d, nak_home / d)
    assert sorted(p.name for p in project.iterdir()) == [".agents", ".claude", ".gemini"]
    if agent == "codex":
        # Codex reads only .agents/skills. The other agents' folders hold more routes to the
        # repo: a Codex control searched the workspace, found the repo path in the .nak-copy
        # marker of Antigravity's kit-canary copy (.gemini) and read the library from there.
        liveproof._prune_to(project, [project / FOLDER[agent]])
    env["NAK_HOME"] = str(nak_home)
    # The shim stays out of the workspace: when it was inside, Codex's control listed the
    # workspace, read the shim (which names the repo's python) and reached the library
    # without help. Codex's Windows sandbox runs commands as users that can't read the rest
    # of %TEMP%, so Codex's shim goes in ~/.nak-test, which Codex grants them read access to
    # (the shared test CODEX_HOME lives there).
    bin_dir = (liveproof.test_codex_dir(Path(REAL_HOME) / ".codex").parent / "nak-bin"
               if agent == "codex" else tmp_path / "bin")
    env["PATH"] = str(shim(bin_dir)) + os.pathsep + env["PATH"]
    return project, env


def run_agent(agent: str, prompt: str, project: Path, env: dict, with_help: bool) -> liveproof.Evidence:
    help_md = project / FOLDER[agent] / "help" / "SKILL.md"
    try:
        if agent == "claude":
            return liveproof.claude(prompt, project, env, skill="help", tools="Skill,Bash", allowed=CLAUDE_ALLOWED)
        if agent == "antigravity":
            return liveproof.antigravity(prompt, project, env, help_md)
        with liveproof.codex_home(Path(REAL_HOME) / ".codex") as home:
            env = {**env, "CODEX_HOME": str(home)}
            if not with_help and liveproof.codex_listed(prompt, project, env, "help"):
                pytest.skip("help is installed for real in ~/.agents/skills; the control can't run")
            return liveproof.codex(prompt, project, env, help_md, project / FOLDER[agent], skill="help")
    except liveproof.AgentMissing as e:
        pytest.skip(str(e))


def keep_log(name: str, ev: liveproof.Evidence, chain):
    if LOGS:
        LOGS.mkdir(parents=True, exist_ok=True)
        (LOGS / f"{name}.jsonl").write_text(ev.raw, encoding="utf-8")
        (LOGS / f"{name}.summary.json").write_text(json.dumps(
            {"reply": ev.reply, "delivered": ev.delivered, "tool_calls": ev.tool_calls,
             "chain": chain.__dict__}, indent=2, default=str), encoding="utf-8")


@pytest.mark.live
@pytest.mark.parametrize("agent,kind,prompt,with_help", CASES)
def test_help_finds_library_skill(agent, kind, prompt, with_help, tmp_path, real_env, request):
    project, env = setup(tmp_path, real_env, agent, with_help)
    ev = run_agent(agent, prompt, project, env, with_help)
    help_md = project / FOLDER[agent] / "help" / "SKILL.md"
    chain = liveproof.help_chain(agent, ev, help_md, LIB, MARKER, project)
    keep_log(re.sub(r"[^\w.,=\[\]-]+", "_", request.node.name)[:120], ev, chain)
    detail = f"chain={chain} reply={ev.reply[:200]!r} tools={ev.tool_calls}"
    assert not ev.error, f"{agent} itself failed before doing anything: {ev.error}"

    assert not any(liveproof.mentions_repo(args, REPO) for _, args in ev.tool_calls), \
        f"a tool call named the repo: {detail}"
    if ev.delivered is not None:
        assert ev.delivered == with_help, f"help listed by the agent: {ev.delivered}, linked: {with_help}"
    if kind == "should_trigger":
        assert chain.followed, f"help -> nak list --library -> nak show {LIB} -> marker not proven: {detail}"
    elif kind == "should_not_trigger":
        assert not chain.help_loaded and not chain.shown and not chain.marker, detail
    else:                                                   # control: help disabled
        assert not chain.followed, detail                   # the rule never credits help
        if agent in STRICT_CONTROL:
            assert not chain.shown and not chain.marker, detail

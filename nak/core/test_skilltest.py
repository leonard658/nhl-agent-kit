"""nak test with fake agents: case list, controls, judging, skips, cleanup, the command.
The real agents run in nak/test_live_nak_test.py."""
import json
import os
from pathlib import Path

import pytest

from nak import liveproof
from nak.core import skilltest, state
from nak.core.status import AgentStatus

SKILL = "---\nname: {name}\ndescription: Test fixture.\n---\nSay FX-OK.\n"


def make_skill(root, name="fx", tests="should_trigger: [\"do the fx check\"]\nshould_not_trigger: [\"rename x\"]\n"):
    d = root / name
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(SKILL.format(name=name))
    if tests is not None:
        (d / "tests.yaml").write_text(tests)
    return d


def signed_in(agents, which=None):
    return {a: AgentStatus(a, a, a, True, which is None or a in which, "ok" if which is None or a in which else "Not logged in")
            for a in agents}


class Fake:
    """Evidence that follows the rules: the skill triggers iff it's installed and the prompt asks."""
    def __init__(self, triggers=lambda agent, prompt, installed: installed and "fx check" in prompt, **kw):
        self.triggers, self.kw, self.calls = triggers, kw, []

    def __call__(self, agent_id, prompt, project, env, skill, rel, codex_auth):
        installed = (project / rel / skill / "SKILL.md").is_file()
        self.calls.append({"agent": agent_id, "prompt": prompt, "installed": installed, "project": project,
                           "env": env, "rel": rel})
        ev = liveproof.Evidence(reply="FX-OK" if installed else "", triggered=self.triggers(agent_id, prompt, installed),
                                raw='{"type":"x"}\n')
        for k, v in self.kw.items():
            setattr(ev, k, v(agent_id, prompt, installed) if callable(v) else v)
        return ev


def run(fake_repo, folder, fake=None, only=None, which=None):
    st = state.load()
    fake = fake or Fake()
    return skilltest.run_tests(folder.name, folder, st.agents, env=dict(os.environ), repo=fake_repo, only=only,
                               statuses=signed_in(st.agents, which), evidence=fake), fake


def test_all_cases_and_controls_pass(fake_repo, tmp_path):
    d, fake = run(fake_repo, make_skill(tmp_path))
    assert d["passed"] is True and d["ran"] == 9 and d["failed"] == 0
    kinds = [(c["agent"], c["kind"]) for c in d["cases"]]
    for a in ("claude", "codex", "antigravity"):
        assert kinds.count((a, "should_trigger")) == kinds.count((a, "should_not_trigger")) == kinds.count((a, "control")) == 1
    control = [c for c in fake.calls if not c["installed"]]
    assert len(control) == 3 and all(c["prompt"] == "do the fx check" for c in control)


def test_skill_copied_into_project_scope_folder(fake_repo, tmp_path):
    _, fake = run(fake_repo, make_skill(tmp_path))
    rels = {c["agent"]: c["rel"] for c in fake.calls}
    assert rels == {"claude": ".claude/skills", "codex": ".agents/skills", "antigravity": ".agents/skills"}
    assert all(not c["project"].exists() for c in fake.calls)          # scratch projects deleted


def test_env_has_no_repo_and_pwd_is_project(fake_repo, tmp_path, monkeypatch):
    monkeypatch.setenv("WHERE_REPO", str(fake_repo))
    _, fake = run(fake_repo, make_skill(tmp_path))
    for c in fake.calls:
        assert "WHERE_REPO" not in c["env"] and c["env"]["PWD"] == str(c["project"])


def test_not_triggering_fails(fake_repo, tmp_path):
    d, _ = run(fake_repo, make_skill(tmp_path), Fake(triggers=lambda a, p, i: False))
    failed = [c for c in d["cases"] if c["status"] == "failed"]
    assert d["passed"] is False and {c["kind"] for c in failed} == {"should_trigger"}
    assert failed[0]["detail"] == "no evidence the skill loaded from its skill folder"


def test_overtriggering_fails(fake_repo, tmp_path):
    d, _ = run(fake_repo, make_skill(tmp_path), Fake(triggers=lambda a, p, i: i))
    failed = [c for c in d["cases"] if c["status"] == "failed"]
    assert {c["kind"] for c in failed} == {"should_not_trigger"} and d["failed"] == 3


def test_control_triggering_fails(fake_repo, tmp_path):
    d, _ = run(fake_repo, make_skill(tmp_path), Fake(triggers=lambda a, p, i: "fx check" in p))
    failed = [c for c in d["cases"] if c["status"] == "failed"]
    assert [c["kind"] for c in failed] == ["control"] * 3 and "evidence rule is broken" in failed[0]["detail"]


def test_tool_call_naming_repo_fails(fake_repo, tmp_path):
    d, _ = run(fake_repo, make_skill(tmp_path),
               Fake(tool_calls=lambda a, p, i: [("Bash", {"command": f"cat {fake_repo}/core/fx/SKILL.md"})]))
    assert d["failed"] == 9 and all("named the repo" in c["detail"] for c in d["cases"])


def test_not_delivered_fails(fake_repo, tmp_path):
    d, _ = run(fake_repo, make_skill(tmp_path), Fake(delivered=False))
    assert {c["kind"] for c in d["cases"] if c["status"] == "failed"} == {"should_trigger"}


def test_agent_error_fails(fake_repo, tmp_path):
    d, _ = run(fake_repo, make_skill(tmp_path), Fake(error="plan model not specified"))
    assert d["failed"] == 9 and "plan model not specified" in d["cases"][0]["detail"]


def test_signed_out_agents_skipped(fake_repo, tmp_path):
    d, fake = run(fake_repo, make_skill(tmp_path), which={"claude"})
    assert d["agents"]["codex"]["status"] == "skipped" and "signed out" in d["agents"]["codex"]["detail"]
    assert {c["agent"] for c in fake.calls} == {"claude"} and d["ran"] == 3


def test_nothing_signed_in_means_not_run(fake_repo, tmp_path):
    d, fake = run(fake_repo, make_skill(tmp_path), which=set())
    assert d["passed"] is None and d["ran"] == 0 and fake.calls == []


def test_only_one_agent(fake_repo, tmp_path):
    d, fake = run(fake_repo, make_skill(tmp_path), only="codex")
    assert list(d["agents"]) == ["codex"] and {c["agent"] for c in fake.calls} == {"codex"}


def test_missing_runner_or_project_folder_skips(fake_repo, tmp_path):
    t = (fake_repo / "targets.toml").read_text()
    (fake_repo / "targets.toml").write_text(t.replace('project_skills = ".claude/skills"\n', ""))
    d, fake = run(fake_repo, make_skill(tmp_path))
    assert d["agents"]["claude"]["status"] == "skipped" and "claude" not in {c["agent"] for c in fake.calls}


def test_agent_missing_skips_case(fake_repo, tmp_path):
    def boom(*a):
        raise liveproof.AgentMissing("codex is not signed in (no ~/.codex/auth.json)")
    d, _ = run(fake_repo, make_skill(tmp_path), boom, only="codex")
    assert d["ran"] == 0 and d["passed"] is None and all(c["status"] == "skipped" for c in d["cases"])


def test_control_skipped_when_installed_for_real(fake_repo, tmp_path, fake_home):
    (fake_home / ".claude" / "skills" / "fx").mkdir(parents=True)
    d, _ = run(fake_repo, make_skill(tmp_path))
    ctl = {c["agent"]: c for c in d["cases"] if c["kind"] == "control"}
    assert ctl["claude"]["status"] == "skipped" and "installed for real" in ctl["claude"]["detail"]
    assert ctl["codex"]["status"] == "passed"


def test_logs_kept(fake_repo, tmp_path, fake_home):
    d, _ = run(fake_repo, make_skill(tmp_path))
    logs = Path(d["logs"])
    assert logs.is_relative_to(fake_home) and len(list(logs.glob("*.jsonl"))) == 9


@pytest.mark.parametrize("tests,code", [
    (None, "no_tests"),
    ("should_trigger: []\n", "bad_tests"),
    ("should_trigger: not-a-list\n", "bad_tests"),
    ("should_trigger: [ok]\nextra: [x]\n", "bad_tests"),
    ("should_trigger: [ok\n", "bad_tests"),
    ("should_trigger: [\"\"]\n", "bad_tests"),
])
def test_bad_tests_yaml(fake_repo, tmp_path, tests, code):
    with pytest.raises(skilltest.TestError) as e:
        run(fake_repo, make_skill(tmp_path, tests=tests))
    assert e.value.code == code


# ---------------------------------------------------------------- the command

def test_command(fake_repo, nak, monkeypatch):
    fake = Fake(triggers=lambda a, p, i: i and "kit canary" in p)
    real = skilltest.run_tests
    monkeypatch.setattr(skilltest, "run_tests", lambda *a, **k: real(
        *a, **{**k, "evidence": fake, "statuses": signed_in(state.load().agents, {"claude"})}))
    code, out, _ = nak("test", "kit-canary")
    assert code == 0 and "PASS  claude" in out and "codex: skipped" in out and "5/5 passed" in out
    fake.triggers = lambda a, p, i: False
    code, out, _ = nak("test", "kit-canary", "--json")
    assert code == 1 and json.loads(out)["data"]["passed"] is False


def test_command_errors(fake_repo, nak):
    assert json.loads(nak("test", "nope", "--json")[1])["error"]["code"] == "unknown_skill"
    assert json.loads(nak("test", "kit-canary", "--agent", "zz", "--json")[1])["error"]["code"] == "unknown_agent"

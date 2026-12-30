"""nak test with a fake agent: case list, controls, judging, skips, cleanup, the command.
The real agents run in nak/test_live_nak_test.py."""
import json
import os
from pathlib import Path

import pytest

from nak import liveproof
from nak.core import skilltest, state, status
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
    def __init__(self, triggers=lambda prompt, installed: installed and "fx check" in prompt, **kw):
        self.triggers, self.kw, self.calls = triggers, kw, []

    def __call__(self, prompt, project, env, skill):
        installed = (project / ".claude" / "skills" / skill / "SKILL.md").is_file()
        self.calls.append({"prompt": prompt, "installed": installed, "project": project, "env": env})
        ev = liveproof.Evidence(reply="FX-OK" if installed else "", triggered=self.triggers(prompt, installed),
                                raw='{"type":"x"}\n')
        for k, v in self.kw.items():
            setattr(ev, k, v(prompt, installed) if callable(v) else v)
        return ev


@pytest.fixture
def run(fake_repo, monkeypatch):
    def go(folder, fake=None, signed=True):
        st = state.load()
        fake = fake or Fake()
        monkeypatch.setitem(skilltest.RUNNERS, "claude", fake)
        return skilltest.run_tests(folder.name, folder, st.agents, env=dict(os.environ), repo=fake_repo,
                                   statuses=signed_in(st.agents, None if signed else set())), fake
    return go


def test_all_cases_and_the_control_pass(run, tmp_path):
    d, fake = run(make_skill(tmp_path))
    assert d["passed"] is True and d["ran"] == 3 and d["failed"] == 0
    assert [c["kind"] for c in d["cases"]] == ["should_trigger", "should_not_trigger", "control"]
    assert [c["prompt"] for c in fake.calls if not c["installed"]] == ["do the fx check"]
    assert all(not c["project"].exists() for c in fake.calls)          # scratch projects deleted


def test_env_has_no_repo_and_pwd_is_project(run, fake_repo, tmp_path, monkeypatch):
    monkeypatch.setenv("WHERE_REPO", str(fake_repo))
    _, fake = run(make_skill(tmp_path))
    for c in fake.calls:
        assert "WHERE_REPO" not in c["env"] and c["env"]["PWD"] == str(c["project"])


def test_not_triggering_fails(run, tmp_path):
    d, _ = run(make_skill(tmp_path), Fake(triggers=lambda p, i: False))
    failed = [c for c in d["cases"] if c["status"] == "failed"]
    assert d["passed"] is False and {c["kind"] for c in failed} == {"should_trigger"}
    assert failed[0]["detail"] == "no evidence the skill loaded from its skill folder"


def test_overtriggering_fails(run, tmp_path):
    d, _ = run(make_skill(tmp_path), Fake(triggers=lambda p, i: i))
    failed = [c for c in d["cases"] if c["status"] == "failed"]
    assert {c["kind"] for c in failed} == {"should_not_trigger"} and d["failed"] == 1


def test_control_triggering_fails(run, tmp_path):
    d, _ = run(make_skill(tmp_path), Fake(triggers=lambda p, i: "fx check" in p))
    failed = [c for c in d["cases"] if c["status"] == "failed"]
    assert [c["kind"] for c in failed] == ["control"] and "evidence rule is broken" in failed[0]["detail"]


def test_tool_call_naming_repo_fails(run, fake_repo, tmp_path):
    d, _ = run(make_skill(tmp_path),
               Fake(tool_calls=lambda p, i: [("Bash", {"command": f"cat {fake_repo}/core/fx/SKILL.md"})]))
    assert d["failed"] == 3 and all("named the repo" in c["detail"] for c in d["cases"])


def test_not_delivered_fails(run, tmp_path):
    d, _ = run(make_skill(tmp_path), Fake(delivered=False))
    assert {c["kind"] for c in d["cases"] if c["status"] == "failed"} == {"should_trigger"}


def test_agent_error_fails(run, tmp_path):
    d, _ = run(make_skill(tmp_path), Fake(error="plan model not specified"))
    assert d["failed"] == 3 and "plan model not specified" in d["cases"][0]["detail"]


def test_not_signed_in_means_not_run(run, tmp_path):
    d, fake = run(make_skill(tmp_path), signed=False)
    assert d["passed"] is None and d["ran"] == 0 and fake.calls == []
    assert d["agents"]["claude"]["status"] == "skipped" and "signed out" in d["agents"]["claude"]["detail"]


def test_an_agent_without_a_runner_is_skipped(two_agents, tmp_path, monkeypatch):
    fake = Fake()
    monkeypatch.setitem(skilltest.RUNNERS, "claude", fake)
    st = state.load()
    folder = make_skill(tmp_path)
    d = skilltest.run_tests("fx", folder, st.agents, repo=two_agents, statuses=signed_in(st.agents))
    assert d["agents"]["other"] == {"status": "skipped", "detail": "nak test has no runner for this agent"}
    assert {c["agent"] for c in d["cases"]} == {"claude"}
    d = skilltest.run_tests("fx", folder, st.agents, repo=two_agents, only="other", statuses=signed_in(st.agents))
    assert list(d["agents"]) == ["other"] and d["ran"] == 0


def test_agent_missing_skips_case(run, tmp_path):
    def boom(*a):
        raise liveproof.AgentMissing("claude is not installed")
    d, _ = run(make_skill(tmp_path), boom)
    assert d["ran"] == 0 and d["passed"] is None and all(c["status"] == "skipped" for c in d["cases"])


def test_control_skipped_when_installed_for_real(run, tmp_path, fake_home):
    (fake_home / ".claude" / "skills" / "fx").mkdir(parents=True)
    d, _ = run(make_skill(tmp_path))
    [ctl] = [c for c in d["cases"] if c["kind"] == "control"]
    assert ctl["status"] == "skipped" and "installed for real" in ctl["detail"]


def test_logs_kept(run, tmp_path, fake_home):
    d, _ = run(make_skill(tmp_path))
    logs = Path(d["logs"])
    assert logs.is_relative_to(fake_home) and len(list(logs.glob("*.jsonl"))) == 3


@pytest.mark.parametrize("tests,code", [
    (None, "no_tests"),
    ("should_trigger: []\n", "bad_tests"),
    ("should_trigger: not-a-list\n", "bad_tests"),
    ("should_trigger: [ok]\nextra: [x]\n", "bad_tests"),
    ("should_trigger: [ok\n", "bad_tests"),
    ("should_trigger: [\"\"]\n", "bad_tests"),
])
def test_bad_tests_yaml(run, tmp_path, tests, code):
    with pytest.raises(skilltest.TestError) as e:
        run(make_skill(tmp_path, tests=tests))
    assert e.value.code == code


# ---------------------------------------------------------------- the command

def test_command(fake_repo, nak, monkeypatch):
    fake = Fake(triggers=lambda p, i: i and "kit canary" in p)
    monkeypatch.setitem(skilltest.RUNNERS, "claude", fake)
    monkeypatch.setattr(status, "all_status", lambda agents, env=None: signed_in(agents))
    code, out, _ = nak("test", "kit-canary")
    assert code == 0 and "PASS  claude" in out and "5/5 passed" in out
    fake.triggers = lambda p, i: False
    code, out, _ = nak("test", "kit-canary", "--json")
    assert code == 1 and json.loads(out)["data"]["passed"] is False


def test_command_errors(fake_repo, nak):
    assert json.loads(nak("test", "nope", "--json")[1])["error"]["code"] == "unknown_skill"
    assert json.loads(nak("test", "kit-canary", "--agent", "zz", "--json")[1])["error"]["code"] == "unknown_agent"

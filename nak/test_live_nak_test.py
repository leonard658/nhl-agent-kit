"""Live check of `nak test` itself (opt-in: pytest -m live).

1. `nak test kit-canary` in every signed-in agent must pass: each should_trigger prompt
   loads the skill from the scratch project's skills folder, each should_not_trigger
   prompt doesn't, and the no-skill control doesn't.
2. A copy of kit-canary whose tests.yaml is wrong on purpose (its trigger prompt listed
   under should_not_trigger, an unrelated prompt under should_trigger) must FAIL in every
   agent that runs: proof that nak test can fail, not just pass.

Runs nak as a subprocess with the real home (agents keep their sign-in there); nak test
writes only to a temp folder and ~/.local/state/nak/tests/.
"""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


def nak_test(skill: str, env: dict, repo: Path = REPO, timeout=1800) -> tuple[int, dict]:
    r = subprocess.run([sys.executable, "-m", "nak", "--repo", str(repo), "test", skill, "--json"],
                       env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
                       timeout=timeout)
    return r.returncode, json.loads(r.stdout)


@pytest.mark.live
def test_nak_test_kit_canary_passes(real_env):
    code, body = nak_test("kit-canary", real_env)
    d = body["data"]
    ran = [a for a, s in d["agents"].items() if s["status"] == "ran"]
    if not ran:
        pytest.skip("no agent signed in")
    bad = [c for c in d["cases"] if c["status"] == "failed"]
    assert code == 0 and d["passed"] is True, json.dumps(bad, indent=1)[:4000]
    for a in ran:
        kinds = {c["kind"] for c in d["cases"] if c["agent"] == a and c["status"] == "passed"}
        assert kinds == {"should_trigger", "should_not_trigger", "control"}, (a, kinds)


@pytest.mark.live
def test_nak_test_catches_wrong_tests(real_env, tmp_path):
    repo = tmp_path / "repo"
    (repo / "core").mkdir(parents=True)
    shutil.copy(REPO / "targets.toml", repo / "targets.toml")
    (repo / "profiles").mkdir()
    (repo / "profiles" / "default.txt").write_text("")
    d = repo / "core" / "kit-canary"
    shutil.copytree(REPO / "core" / "kit-canary", d)
    (d / "tests.yaml").write_text('should_trigger:\n  - "what does a canary deployment mean?"\n'
                                  'should_not_trigger:\n  - "run the kit canary check"\n', encoding="utf-8")
    code, body = nak_test("kit-canary", real_env, repo)
    dd = body["data"]
    ran = [a for a, s in dd["agents"].items() if s["status"] == "ran"]
    if not ran:
        pytest.skip("no agent signed in")
    assert code == 1 and dd["passed"] is False
    for a in ran:
        failed = {c["kind"] for c in dd["cases"] if c["agent"] == a and c["status"] == "failed"}
        assert failed == {"should_trigger", "should_not_trigger"}, (a, failed)

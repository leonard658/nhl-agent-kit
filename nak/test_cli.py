import json
import os
import re
from pathlib import Path

import pytest

from nak import __version__
from nak.cli import COMMANDS, EXIT_NOT_BUILT

# The minimum arguments each command needs to parse.
ARGS = {"show": ["kit-canary"], "enable": ["--hook", "x"], "disable": ["--hook", "x"],
        "profile": ["default"], "run": ["claude", "--dry-run"], "add": ["./no-such-folder", "--skill", "x"],
        "update": ["kit-canary"], "audit": ["kit-canary"], "test": ["kit-canary", "--agent", "no-such-agent"],   # never starts a real agent
        "deprecate": ["kit-canary"], "doctor": ["--quick"], "restore": ["kit-canary"],
        "patch": ["kit-canary"], "fork": ["kit-canary"], "guide": ["skill-scout"], "author": ["skill", "--dry-run"],
        "new": ["skill", "kit-new"]}


def test_version(nak):
    with pytest.raises(SystemExit) as e:
        nak("--version")
    assert e.value.code == 0


@pytest.mark.parametrize("command", [c for c in COMMANDS if c != "hook"])   # hook speaks each agent's protocol
def test_every_command_takes_json(nak, fake_repo, command):
    code, out, err = nak(command, *ARGS.get(command, []), "--json")
    body = json.loads(out)
    assert body["command"] == command
    assert set(body) == {"ok", "command", "error"} or set(body) == {"ok", "command", "data"}
    if not body["ok"]:
        assert body["error"]["code"] and body["error"]["message"]


def test_json_before_the_command_is_kept(nak, fake_repo):
    code, out, _ = nak("--json", "plan")
    assert json.loads(out)["command"] == "plan"


def test_unbuilt_command_exit_code_and_message():
    """Every command is built now; the contract for one that isn't still holds."""
    import argparse
    from nak.cli import NakError, not_built
    with pytest.raises(NakError) as e:
        not_built(argparse.Namespace(command="future"))
    assert e.value.exit_code == EXIT_NOT_BUILT == 3      # literal 3: the documented contract
    assert "not built yet" in e.value.message


def test_bare_nak_is_the_tui(nak):
    code, out, _ = nak("--json")
    assert json.loads(out)["command"] == "tui"


def test_unknown_command_is_a_usage_error(nak):
    with pytest.raises(SystemExit) as e:
        nak("frobnicate")
    assert e.value.code == 2


def test_home_and_repo_flags_set_the_env(nak, tmp_path, monkeypatch):
    monkeypatch.setenv("NAK_REPO", "placeholder")    # so monkeypatch restores it afterwards
    nak("--home", str(tmp_path / "h"), "plan", "--repo", str(tmp_path / "r"))
    assert os.environ["NAK_HOME"] == str(tmp_path / "h")
    assert os.environ["NAK_REPO"] == str(tmp_path / "r")


def test_cli_commands_match_the_readme_reference():
    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
    table = readme[readme.index("## CLI reference"):readme.index("## Testing skills")]
    documented = set(re.findall(r"`nak (\w+)", table)) | {"tui"}     # bare `nak` is the TUI
    assert set(COMMANDS) == documented


def test_version_string_matches_package():
    assert __version__ == "0.1.0"

import json
import shutil

import pytest

from nak.core import state as statemod
from nak.core.state import parse_frontmatter


def j(nak, *argv):
    code, out, _ = nak(*argv, "--json")
    return code, json.loads(out)


# ---------------------------------------------------------------- nak new skill

def test_new_core_skill_loads_and_commits_nothing(fake_repo, nak):
    code, d = j(nak, "new", "skill", "deploy-check", "--description", "Checks a deploy: health, logs, rollback.")
    assert code == 0, d
    assert d["data"]["path"] == "core/deploy-check"
    folder = fake_repo / "core" / "deploy-check"
    fm = parse_frontmatter((folder / "SKILL.md").read_text())
    assert fm == {"name": "deploy-check", "description": "Checks a deploy: health, logs, rollback."}
    assert "should_trigger" in (folder / "tests.yaml").read_text()
    st = statemod.load()
    assert "deploy-check" in st.skills and not st.errors
    assert all(st.skills["deploy-check"] not in v for v in st.active.values())   # library until enabled


def test_new_skill_without_description_is_a_todo(fake_repo, nak):
    code, d = j(nak, "new", "skill", "later")
    assert code == 0 and d["data"]["todo"]
    assert statemod.load().skills["later"].description.startswith("TODO")


def test_new_skill_text_lists_next_steps(fake_repo, nak):
    code, out, _ = nak("new", "skill", "thing")
    assert code == 0 and "created core/thing/" in out and "nak test thing" in out


def test_new_agent_skill_needs_the_prefix(fake_repo, nak):
    code, d = j(nak, "new", "skill", "thing", "--agent", "claude")
    assert code == 1 and d["error"]["code"] == "bad_name" and "cc-thing" in d["error"]["message"]
    code, d = j(nak, "new", "skill", "cc-thing", "--agent", "claude")
    assert code == 0 and d["data"]["path"] == "agents/claude/cc-thing"
    s = statemod.load().skills["cc-thing"]
    assert s.agent == "claude"
    code, d = j(nak, "new", "skill", "cc-x", "--agent", "nobody")
    assert d["error"]["code"] == "unknown_agent"


@pytest.mark.parametrize("name", ["Bad", "two--hyphens", "trail-", "has space", "x_y"])
def test_new_skill_bad_names(fake_repo, nak, name):
    code, d = j(nak, "new", "skill", name)
    assert code == 1 and d["error"]["code"] == "bad_name"


def test_new_skill_names_are_unique(fake_repo, nak):
    taken = ["kit-canary", "skill-scout"]                           # a repo skill, one nak ships
    (fake_repo / "roles").mkdir()
    (fake_repo / "roles" / "a-role.md").write_text("---\nname: a-role\ndescription: x\n---\n")
    (fake_repo / "skills.lock").write_text(
        '[from-lock]\nsource = "github.com/o/r"\npath = "p"\nref = "' + "a" * 40 + '"\nhash = "sha256:x"\nowner = "o"\n')
    shutil.copytree(fake_repo / "core" / "kit-canary", fake_repo / "deprecated" / "core" / "old-one")
    md = fake_repo / "deprecated" / "core" / "old-one" / "SKILL.md"
    md.write_text(md.read_text().replace("name: kit-canary", "name: old-one"))
    for name in taken + ["a-role", "from-lock", "old-one"]:
        code, d = j(nak, "new", "skill", name)
        assert code == 1 and d["error"]["code"] == "name_taken", name
    assert not (fake_repo / "core" / "a-role").exists()


def test_new_skill_multiline_description_refused(fake_repo):
    from nak.core import ops
    from nak.core.errors import CoreError
    with pytest.raises(CoreError) as e:
        ops.new_skill("x-y", description="one\ntwo")
    assert e.value.code == "bad_description"
    assert not (fake_repo / "core" / "x-y").exists()


def test_new_skill_quotes_awkward_descriptions(fake_repo, nak):
    desc = '"Quoted" start: and a # hash'
    code, d = j(nak, "new", "skill", "awkward", "--description", desc)
    assert code == 0
    assert statemod.load().skills["awkward"].description == desc


# ---------------------------------------------------------------- nak new hook

def test_new_hook_is_off_audited_and_runs(fake_repo, nak):
    code, d = j(nak, "new", "hook", "no-env", "--event", "before-shell", "--about", "Blocks commands that read .env")
    assert code == 0, d
    data = d["data"]
    assert data["script"] == "hooks/no-env.py" and data["enabled"] is False
    assert any(f["code"] == "script" for f in data["findings"])            # audited: a script to read
    from nak.core import hooks
    problems = []
    loaded = {h.name: h for h in hooks.load_hooks(fake_repo, problems)}
    assert not problems and loaded["no-env"].enabled is False
    code, out, _ = nak("plan", "--json")
    assert "no-env" not in out                                              # off: nothing written
    # the template runs and allows
    assert run_hook(nak, "no-env", "claude", "before-shell") == 0


def run_hook(nak, name, agent, event):
    try:
        nak("hook", name, "--agent", agent, "--event", event, "--sample")
    except SystemExit as e:
        return e.code
    raise AssertionError("nak hook always exits")


def test_new_hook_enable_shows_in_plan(fake_repo, nak):
    j(nak, "new", "hook", "guard", "--event", "before-shell")
    code, d = j(nak, "enable", "--hook", "guard")
    assert code == 0 and d["data"]["changed"], d
    text = (fake_repo / "hooks" / "hooks.yaml").read_text()
    assert "enabled: false" not in text
    code, out, _ = nak("plan", "--json")
    assert "guard" in out
    code, d = j(nak, "disable", "--hook", "guard")
    assert d["data"]["changed"] and "enabled: false" in (fake_repo / "hooks" / "hooks.yaml").read_text()


def test_new_hook_sh_and_options(fake_repo, nak):
    code, d = j(nak, "new", "hook", "fmt", "--event", "after-edit", "--lang", "sh", "--agents", "claude,codex",
                "--match", "codex=^apply_patch$", "--timeout", "10")
    assert code == 0, d
    import yaml
    entry = yaml.safe_load((fake_repo / "hooks" / "hooks.yaml").read_text())["fmt"]
    assert entry == {"event": "after-edit", "script": "fmt.sh", "match": {"codex": "^apply_patch$"},
                     "agents": ["claude", "codex"], "timeout": 10, "enabled": False}
    assert (fake_repo / "hooks" / "fmt.sh").read_text().startswith("#!/usr/bin/env bash")


def test_new_hook_refusals(fake_repo, nak):
    code, d = j(nak, "new", "hook", "x", "--event", "before-shell", "--agents", "nobody")
    assert d["error"]["code"] == "unknown_agent"
    code, out, err = nak("new", "hook", "x", "--event", "before-shell", "--match", "nonsense", "--json")
    assert code == 2
    j(nak, "new", "hook", "dup", "--event", "stop")
    code, d = j(nak, "new", "hook", "dup", "--event", "stop")
    assert d["error"]["code"] == "exists"
    assert not (fake_repo / "hooks" / "x.py").exists()


def test_new_hook_rolls_back_when_yaml_is_broken(fake_repo, nak):
    (fake_repo / "hooks").mkdir()
    (fake_repo / "hooks" / "hooks.yaml").write_text("old:\n  event: stop\n  script: missing.py\n")
    code, d = j(nak, "new", "hook", "fresh", "--event", "stop")
    assert code == 1 and d["error"]["code"] == "yaml_edit"
    assert (fake_repo / "hooks" / "hooks.yaml").read_text() == "old:\n  event: stop\n  script: missing.py\n"
    assert not (fake_repo / "hooks" / "fresh.py").exists()


def test_toggle_usage_errors(fake_repo, nak):
    code, out, _ = nak("enable", "--json")
    assert code == 2
    code, out, _ = nak("enable", "kit-canary", "--hook", "x", "--json")
    assert code == 2
    code, d = j(nak, "enable", "--hook", "nothing")
    assert code == 1 and d["error"]["code"] == "unknown_entry"


# ---------------------------------------------------------------- nak new mcp

def test_new_mcp_command_server(fake_repo, nak):
    code, d = j(nak, "new", "mcp", "ctx", "--command", "npx", "--arg=-y", "--arg", "@upstash/context7-mcp",
                "--env-var", "CONTEXT7_KEY", "--approve", "--agents", "claude,codex")
    assert code == 0, d
    import yaml
    data = yaml.safe_load((fake_repo / "mcp.yaml").read_text())
    assert data["ctx"] == {"command": "npx", "args": ["-y", "@upstash/context7-mcp"], "env_vars": ["CONTEXT7_KEY"],
                           "approve": True, "agents": ["claude", "codex"]}
    assert (fake_repo / "mcp.yaml").read_text().startswith("# MCP servers")
    code, out, _ = nak("plan", "--json")
    assert "ctx" in out
    code, d = j(nak, "disable", "--mcp", "ctx")
    assert d["data"]["changed"]
    code, out, _ = nak("plan", "--json")
    assert "ctx" not in out


def test_new_mcp_url_with_token_name(fake_repo, nak):
    code, d = j(nak, "new", "mcp", "gh", "--url", "https://api.githubcopilot.com/mcp/", "--token-env", "GITHUB_MCP_PAT",
                "--tools", "search_code,get_issue")
    assert code == 0, d
    assert d["data"]["entry"]["tools"] == ["search_code", "get_issue"]


def test_new_mcp_refusals(fake_repo, nak):
    code, d = j(nak, "new", "mcp", "bad", "--url", "https://x", "--token-env", "ghp_reallyAToken123")
    assert code == 1 and d["error"]["code"] == "yaml_edit" and "NAME" in d["error"]["message"]
    assert not (fake_repo / "mcp.yaml").exists()                    # put back: there was none
    code, d = j(nak, "new", "mcp", "s", "--script", "nope.py")
    assert d["error"]["code"] == "yaml_edit"
    code, d = j(nak, "new", "mcp", "u", "--url", "https://x", "--arg", "a")
    assert d["error"]["code"] == "bad_server"
    with pytest.raises(SystemExit) as e:
        nak("new", "mcp", "none", "--json")
    assert e.value.code == 2

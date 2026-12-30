import hashlib
import os
from pathlib import Path

import pytest

from nak.core import state
from nak.core.state import StateError, parse_frontmatter
from nak.conftest import REAL_HOME, REPO

AGENT_IDS = {"claude"}


def add_skill(repo: Path, rel: str, name: str | None = None, desc: str = "Does a thing.") -> Path:
    d = repo / rel
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(f"---\nname: {name or d.name}\ndescription: {desc}\n---\n\nBody.\n")
    return d


def write_profile(repo: Path, name: str, *lines: str):
    (repo / "profiles" / f"{name}.txt").write_text("\n".join(lines) + "\n")


def names(skills) -> list[str]:
    return [s.name for s in skills]


def codes(st, level=None) -> set[str]:
    return {p.code for p in st.problems if level is None or p.level == level}


# ---------------------------------------------------------------- agents

def test_agents_come_from_targets_toml_under_the_fake_home(fake_repo, fake_home):
    st = state.load()
    assert set(st.agents) == AGENT_IDS
    home = fake_home.resolve()
    assert st.agents["claude"].skills == home / ".claude" / "skills"
    assert st.agents["claude"].cli == "claude"
    for a in st.agents.values():
        for p in a.paths.values():
            assert p.is_relative_to(home)
            assert not p.is_relative_to(REAL_HOME / p.relative_to(home).parts[0])


def test_nak_home_wins_over_the_os_home(fake_repo, tmp_path, monkeypatch):
    # fake_home points NAK_HOME and HOME at the same folder; split them so code that
    # uses the OS home instead of paths.home() is caught.
    other = tmp_path / "nak-home"
    other.mkdir()
    monkeypatch.setenv("NAK_HOME", str(other))
    (other / ".config" / "nak").mkdir(parents=True)
    (other / ".config" / "nak" / "profile").write_text("empty\n")
    write_profile(fake_repo, "empty")
    st = state.load()
    assert st.home == other.resolve()
    assert st.agents["claude"].skills == other.resolve() / ".claude" / "skills"
    assert names(st.active["claude"]) == []                 # read from NAK_HOME's config


def test_missing_targets_toml_is_a_state_error(fake_repo):
    (fake_repo / "targets.toml").unlink()
    with pytest.raises(StateError) as e:
        state.load()
    assert e.value.code == "no_targets"


@pytest.mark.parametrize("old, new, fragment", [
    ('skills       = "~/.claude/skills"\n', "", "missing skills"),
    ('cli          = "claude"\n', "", "missing cli"),
    ('auth         =', "auth_typo    =", "missing auth"),
    ('session_add      = "add-dir"', "", "missing session_add"),
    ('"~/.claude/skills"', '"/abs/a"', "must start with ~/"),
    ('session_add      = "add-dir"', 'session_add = "telepathy"', "session_add must be one of add-dir"),
    ('"@{path}"', '"copy"', "import must be a line with {path}"),
    ("[claude]\n", "[claude\n", ""),
    ("[claude]\n", "x = 1\n[claude]\n", "must be a [section]"),
    (None, "", "no agents"),
])
def test_broken_targets_toml_is_a_state_error(fake_repo, old, new, fragment):
    f = fake_repo / "targets.toml"
    text = f.read_text(encoding="utf-8")
    assert old is None or old in text
    f.write_text(new if old is None else text.replace(old, new), encoding="utf-8")
    with pytest.raises(StateError) as e:
        state.load()
    assert e.value.code == "bad_targets" and fragment in e.value.message


def test_a_second_agent_is_only_a_targets_section(two_agents, fake_home):
    st = state.load()
    assert set(st.agents) == {"claude", "other"} and st.problems == []
    assert st.agents["other"].skills == fake_home.resolve() / ".other" / "skills"
    assert names(st.active["other"]) == ["kit-canary"]


# ---------------------------------------------------------------- finding skills

def test_finds_the_canary(fake_repo):
    st = state.load()
    s = st.skills["kit-canary"]
    assert s.source == "core" and s.agent is None and not s.deprecated
    assert s.path == fake_repo.resolve() / "core" / "kit-canary"
    assert s.description.startswith("Test fixture for nhl-agent-kit")
    assert st.errors == []


def test_finds_every_source(fake_repo):
    add_skill(fake_repo, "agents/claude/cc-only")
    add_skill(fake_repo, "vendor/someone/their-skill")
    add_skill(fake_repo, "deprecated/core/old-skill")
    add_skill(fake_repo, "deprecated/vendor/someone/old-vendor")
    add_skill(fake_repo, "deprecated/agents/claude/cc-old")
    st = state.load()
    assert set(st.skills) == {"kit-canary", "cc-only", "their-skill"}
    assert st.skills["cc-only"].agent == "claude"
    assert st.skills["their-skill"].source == "vendor" and st.skills["their-skill"].owner == "someone"
    assert set(st.deprecated) == {"old-skill", "old-vendor", "cc-old"}
    assert all(s.deprecated for s in st.deprecated.values())
    assert st.errors == []


def test_readmes_and_hidden_folders_are_not_skills(fake_repo):
    (fake_repo / "core" / "README.md").write_text("# core\n")
    add_skill(fake_repo, "core/.hidden")
    st = state.load()
    assert set(st.skills) == {"kit-canary"}
    assert st.problems == []


def test_folder_without_skill_md_is_a_warning(fake_repo):
    (fake_repo / "core" / "half-made").mkdir()
    st = state.load()
    assert "half-made" not in st.skills
    assert codes(st, "warning") == {"no_skill_md"}


def test_duplicate_names_are_an_error_and_neither_copy_is_used(fake_repo):
    add_skill(fake_repo, "vendor/someone/kit-canary")
    st = state.load()
    assert "kit-canary" not in st.skills
    assert "duplicate_skill" in codes(st, "error")
    assert st.active["claude"] == []


def test_duplicate_with_a_deprecated_skill_is_an_error(fake_repo):
    add_skill(fake_repo, "deprecated/core/kit-canary")
    assert "duplicate_skill" in codes(state.load(), "error")


def test_name_must_match_folder(fake_repo):
    add_skill(fake_repo, "core/folder-name", name="other-name")
    st = state.load()
    assert "folder-name" not in st.skills and "other-name" not in st.skills
    assert "name_mismatch" in codes(st, "error")


@pytest.mark.parametrize("text", [
    "no frontmatter at all\n",
    "---\nname: broken\n",                         # never closed
    "---\nname: broken\n---\n",                    # no description
    "---\ndescription: x\n---\n",                  # no name
])
def test_broken_skill_md_is_an_error(fake_repo, text):
    d = fake_repo / "core" / "broken"
    d.mkdir()
    (d / "SKILL.md").write_text(text)
    st = state.load()
    assert "broken" not in st.skills
    assert "bad_skill" in codes(st, "error")


def test_agent_folder_not_in_targets_is_a_warning(fake_repo):
    add_skill(fake_repo, "agents/nope/np-x")
    st = state.load()
    assert "unknown_agent_folder" in codes(st, "warning")
    assert all("np-x" not in names(v) for v in st.active.values())


# ---------------------------------------------------------------- frontmatter

@pytest.mark.parametrize("text, expected", [
    ("---\nname: a\ndescription: plain words\n---\n", "plain words"),
    ("---\nname: a\ndescription: plain # comment\n---\n", "plain"),
    ("---\nname: a\ndescription: has: a colon\n---\n", "has: a colon"),
    ("---\nname: a\ndescription: 'it''s quoted # not a comment'\n---\n", "it's quoted # not a comment"),
    ('---\nname: a\ndescription: "say \\"hi\\""\n---\n', 'say "hi"'),
    ("---\nname: a\ndescription: >\n  folded\n  lines\n\n  para two\n---\n", "folded lines\npara two"),
    ("---\nname: a\ndescription: >-\n  folded\n  lines\n---\n", "folded lines"),
    ("---\nname: a\ndescription: |\n  line one\n  line two\n---\n", "line one\nline two"),
    ("---\nname: a\ndescription: starts here\n  and continues\n---\n", "starts here and continues"),
    ("\ufeff---\r\nname: a\r\ndescription: crlf and bom\r\n---\r\n", "crlf and bom"),
])
def test_frontmatter_values(text, expected):
    fm = parse_frontmatter(text)
    assert fm["name"] == "a"
    assert fm["description"] == expected


def test_frontmatter_nested_values_and_other_keys():
    fm = parse_frontmatter("---\nname: a\nmetadata:\n  x: 1\n  y: 2\nallowed-tools: Read\ndescription: d\n---\nbody: no\n")
    assert fm == {"name": "a", "metadata": "", "allowed-tools": "Read", "description": "d"}


def test_frontmatter_missing():
    assert parse_frontmatter("# just markdown\n") is None
    assert parse_frontmatter("---\nname: a\n") is None


# ---------------------------------------------------------------- active set

def test_default_profile_activates_the_canary_for_every_agent(fake_repo):
    st = state.load()
    assert st.profile == "default"
    assert {a: names(v) for a, v in st.active.items()} == {a: ["kit-canary"] for a in AGENT_IDS}


def test_agent_only_skill_goes_only_to_its_agent(two_agents):
    add_skill(two_agents, "agents/claude/cc-only")
    write_profile(two_agents, "default", "kit-canary", "cc-only")
    st = state.load()
    assert names(st.active["claude"]) == ["cc-only", "kit-canary"]
    assert names(st.active["other"]) == ["kit-canary"]
    assert st.problems == []


def test_library_skills_are_not_active(fake_repo):
    add_skill(fake_repo, "core/library-skill")
    st = state.load()
    assert "library-skill" in st.skills
    assert all("library-skill" not in names(v) for v in st.active.values())


def test_profile_comments_and_blank_lines(fake_repo):
    add_skill(fake_repo, "core/other")
    write_profile(fake_repo, "default", "# header", "", "kit-canary   # trailing comment", "  other  ")
    st = state.load()
    assert names(st.active["claude"]) == ["kit-canary", "other"]
    assert st.problems == []


def test_selected_profile_comes_from_local_config(fake_repo, fake_home):
    add_skill(fake_repo, "core/web-skill")
    write_profile(fake_repo, "web", "web-skill")
    (fake_home / ".config" / "nak").mkdir(parents=True)
    (fake_home / ".config" / "nak" / "profile").write_text("web\n")
    st = state.load()
    assert st.profile == "web"
    assert names(st.active["claude"]) == ["web-skill"]


def test_missing_profile_is_an_error(fake_repo, fake_home):
    (fake_home / ".config" / "nak").mkdir(parents=True)
    (fake_home / ".config" / "nak" / "profile").write_text("nope")
    st = state.load()
    assert "no_profile" in codes(st, "error")


def test_missing_default_profile_is_an_error(fake_repo):
    (fake_repo / "profiles" / "default.txt").unlink()
    assert "no_profile" in codes(state.load(), "error")


def test_unknown_skill_in_profile_is_an_error(fake_repo):
    write_profile(fake_repo, "default", "kit-canary", "typo-skill")
    st = state.load()
    assert "unknown_skill" in codes(st, "error")
    assert names(st.active["claude"]) == ["kit-canary"]


def test_two_names_on_one_profile_line_is_an_error(fake_repo):
    write_profile(fake_repo, "default", "kit-canary other")
    assert "bad_profile_line" in codes(state.load(), "error")


def test_deprecated_skill_in_profile_is_a_warning_and_not_linked(fake_repo):
    add_skill(fake_repo, "deprecated/core/old-skill")
    write_profile(fake_repo, "default", "kit-canary", "old-skill")
    st = state.load()
    assert codes(st) == {"deprecated_skill"}
    assert st.errors == []
    assert names(st.active["claude"]) == ["kit-canary"]


# ---------------------------------------------------------------- safety

def _tree(*roots: Path) -> str:
    h = hashlib.sha256()
    for root in roots:
        for dirpath, dirs, files in os.walk(root):
            dirs.sort()
            for n in sorted(dirs + files):
                p = Path(dirpath, n)
                st = p.lstat()
                h.update(f"{p}|{st.st_size}|{st.st_mtime_ns}\n".encode())
                if p.is_file():
                    h.update(p.read_bytes())
    return h.hexdigest()


def test_load_never_writes(fake_repo, fake_home):
    add_skill(fake_repo, "agents/claude/cc-only")
    write_profile(fake_repo, "default", "kit-canary", "cc-only")
    before = _tree(fake_repo, fake_home)
    state.load()
    assert _tree(fake_repo, fake_home) == before


def test_load_creates_nothing_in_an_empty_home(fake_repo, fake_home):
    before = _tree(fake_repo, fake_home)
    state.load()
    assert list(fake_home.iterdir()) == []
    assert _tree(fake_repo, fake_home) == before


def test_the_real_repo_loads_cleanly():
    st = state.load(REPO)
    assert st.errors == [], [p.message for p in st.errors]
    assert "kit-canary" in st.skills and "kit-library-probe" in st.skills
    assert {a: names(v) for a, v in st.active.items()} == {a: ["help", "kit", "kit-canary"] for a in AGENT_IDS}
    for name in ("kit-narrow", "kit-swap"):                 # the fixture profiles load cleanly too
        assert state.load(REPO, profile=name).errors == []
    assert all(s.name != "kit-library-probe" for v in st.active.values() for s in v)   # library only

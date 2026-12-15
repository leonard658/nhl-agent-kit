"""nak new: scaffolds for the kit's own content (a new skill; hooks and MCP servers).

Each scaffold checks the name against everything that shares the namespace, writes the
smallest files that load cleanly, re-reads the repo to prove they do, and commits
nothing (like nak deprecate: the user reviews and commits). Writing the real content is
the user's or an agent's job, guided by the nak-author skill (nak/skills/nak-author).
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

from nak.core.errors import CoreError
from nak.core.state import State

NAME = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")

SKILL_MD = """---
name: {name}
description: {description}
---

# {name}

TODO: the steps the agent follows, written for an agent that has never seen this task.
Keep it agent-neutral{neutral}: no agent-specific tool names or syntax.
"""

TESTS_YAML = """# Prompts that should and shouldn't make an agent load {name} (nak test {name}).
# Real requests a person would type, not the skill's name. should_not_trigger: close
# neighbours that belong to another skill, plus something unrelated.
should_trigger:
  - "TODO: a request this skill should handle"
should_not_trigger:
  - "TODO: a nearby request that belongs to another skill"
  - "rename this variable to snake_case: userName = 1"
"""


def check_name(st: State, name: str, kind: str = "skill") -> None:
    """Names are unique across skills (live, deprecated, downloaded, shipped with nak) and roles."""
    from nak.core import bundled
    from nak.core import lock as lockmod
    if not NAME.match(name):
        raise CoreError("bad_name", f"'{name}' isn't a valid {kind} name: lowercase letters, digits and single hyphens")
    where = None
    if name in st.skills or name in st.deprecated:
        s = st.skills.get(name) or st.deprecated.get(name)
        where = s.path.relative_to(st.repo).as_posix()
    elif name in lockmod.read(st.repo):
        where = "skills.lock"
    elif name in bundled.names():
        where = "nak/skills, shipped with nak"
    elif (st.repo / "roles" / f"{name}.md").is_file():
        where = f"roles/{name}.md"
    if where:
        raise CoreError("name_taken", f"'{name}' is already used ({where}); skill and role names are unique across the repo")


def new_skill(st: State, name: str, agent: str | None = None, description: str | None = None) -> dict:
    """core/<name>/ (or agents/<agent>/<name>/, whose name needs the agent's prefix from
    targets.toml) with a SKILL.md and a tests.yaml template."""
    from nak.core import plan as planmod
    from nak.core import state as statemod
    check_name(st, name)
    if agent is not None:
        if agent not in st.agents:
            raise CoreError("unknown_agent", f"no agent '{agent}' in targets.toml ({', '.join(st.agents)})")
        prefix = st.agents[agent].config.get("prefix")
        if prefix and not name.startswith(prefix):
            raise CoreError("bad_name", f"skills for {agent} only start with '{prefix}' (agents/README.md): try {prefix}{name}")
        folder = st.repo / "agents" / agent / name
    else:
        folder = st.repo / "core" / name
    desc = (description or "").strip() or f"TODO: what {name} does, then when to use it."
    if "\n" in desc:
        raise CoreError("bad_description", "the description is one line")
    rel = folder.relative_to(st.repo).as_posix()
    with planmod.lock():
        if folder.exists():
            raise CoreError("exists", f"{rel} already exists")
        folder.mkdir(parents=True)
        try:
            (folder / "SKILL.md").write_text(
                SKILL_MD.format(name=name, description=_yaml_line(desc),
                                neutral="" if agent else " (it runs in every agent)"),
                encoding="utf-8", newline="\n")
            (folder / "tests.yaml").write_text(TESTS_YAML.format(name=name), encoding="utf-8", newline="\n")
            again = statemod.load()
            if name not in again.skills:
                why = "; ".join(p.message for p in again.problems if name in p.message) or "it didn't load"
                raise CoreError("bad_skill", f"the new skill didn't load: {why}")
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
    return {"kind": "skill", "name": name, "path": rel, "files": [f"{rel}/SKILL.md", f"{rel}/tests.yaml"],
            "todo": desc.startswith("TODO")}


def _yaml_line(text: str) -> str:
    """A one-line YAML scalar: plain when that's safe, else double-quoted."""
    if re.search(r"(^[\s\-?:,\[\]{}#&*!|>'\"%@`])|(: )|( #)|(\s$)", text):
        return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return text

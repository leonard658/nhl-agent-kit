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


def check_group(st: State, group: str | None, root: Path) -> str | None:
    """A category path for a new skill ("frontend" or "frontend/react"), cleaned up; None for
    none. Each part is named like a skill, isn't a skill's name, and isn't inside a skill folder."""
    if group is None or not group.strip("/"):
        return None
    group = group.strip().strip("/")
    d = root
    for part in group.split("/"):
        if not NAME.match(part):
            raise CoreError("bad_group", f"'{group}' isn't a valid group: parts are lowercase letters, "
                                         "digits and single hyphens, split by /")
        if part in st.skills or part in st.deprecated:
            raise CoreError("bad_group", f"'{part}' is a skill's name; pick another name for the group")
        d = d / part
        if (d / "SKILL.md").exists():
            raise CoreError("bad_group", f"{d.relative_to(st.repo).as_posix()} is a skill; a skill can't hold others")
    return group


def new_skill(st: State, name: str, agent: str | None = None, description: str | None = None,
              group: str | None = None) -> dict:
    """core/[<group>/]<name>/ (or agents/<agent>/[<group>/]<name>/, whose name needs the
    agent's prefix from targets.toml) with a SKILL.md and a tests.yaml template."""
    from nak.core import plan as planmod
    from nak.core import state as statemod
    check_name(st, name)
    if agent is not None:
        if agent not in st.agents:
            raise CoreError("unknown_agent", f"no agent '{agent}' in targets.toml ({', '.join(st.agents)})")
        prefix = st.agents[agent].config.get("prefix")
        if prefix and not name.startswith(prefix):
            raise CoreError("bad_name", f"skills for {agent} only start with '{prefix}' (agents/README.md): try {prefix}{name}")
        root = st.repo / "agents" / agent
    else:
        root = st.repo / "core"
    group = check_group(st, group, root)
    folder = (root / group if group else root) / name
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


# ---------------------------------------------------------------- hooks

HOOK_PY = '''"""{name}: {about}

Runs at {event} through `nak hook`, which gives this script one neutral JSON object on
stdin: agent, event, tool, command, path, skill, cwd, and the agent's own payload as raw.
Exit 0 allows (at session-start, stdout becomes context for the agent). Exit 2 blocks,
with the reason on stderr. Any other exit counts as a failure and the action is allowed.
Keep it fast: it runs on every matching event. Try it with:
    nak hook {name} --agent claude --event {event} --sample
"""
import json
import sys

payload = json.load(sys.stdin)
{body}
'''

HOOK_SH = '''#!/usr/bin/env bash
# {name}: {about}
#
# Runs at {event} through `nak hook`, which gives this script one neutral JSON object on
# stdin: agent, event, tool, command, path, skill, cwd, and the agent's own payload as raw.
# Exit 0 allows (at session-start, stdout becomes context for the agent). Exit 2 blocks,
# with the reason on stderr. Any other exit counts as a failure and the action is allowed.
# Keep it fast: it runs on every matching event. Try it with:
#     nak hook {name} --agent claude --event {event} --sample
payload="$(cat)"
{body}
exit 0
'''

HOOK_BODY_PY = {
    "before-shell": '''command = payload.get("command") or ""
# TODO: block what this hook is for, e.g.:
# if "git push --force" in command:
#     sys.stderr.write("{name}: force pushes are blocked\\n")
#     sys.exit(2)''',
    "after-edit": '''path = payload.get("path") or ""
# TODO: check or format the edited file. Print problems to stderr and exit 2 to send
# them back to the agent.''',
    "session-start": "# TODO: print one short line of context for the agent, or nothing.",
    "stop": "# TODO: e.g. run the tests; exit 2 with the failures on stderr so the agent keeps going.",
    "skill-loaded": '''skill = payload.get("skill") or ""
# TODO: react to a skill loading (Claude Code only reports this event).''',
}

HOOK_BODY_SH = {
    "before-shell": '''# TODO: block what this hook is for, e.g.:
# case "$payload" in *"git push --force"*) echo "{name}: force pushes are blocked" >&2; exit 2;; esac''',
    "after-edit": '# TODO: check or format the edited file (its path is in the JSON as "path").',
    "session-start": "# TODO: echo one short line of context for the agent, or nothing.",
    "stop": "# TODO: e.g. run the tests; exit 2 with the failures on stderr so the agent keeps going.",
    "skill-loaded": "# TODO: react to a skill loading (Claude Code only reports this event).",
}


def _known_agents(st: State, agents) -> None:
    for a in agents:
        if a not in st.agents:
            raise CoreError("unknown_agent", f"no agent '{a}' in targets.toml ({', '.join(st.agents)})")


def new_hook(st: State, name: str, event: str, lang: str = "py", match: dict | None = None,
             agents: list[str] | None = None, timeout: int | None = None, about: str | None = None) -> dict:
    """hooks/<name>.py|.sh from a template, and a hooks.yaml entry with enabled: false (a
    new hook does nothing until it's read, tried with --sample and turned on)."""
    from nak.core import audit as auditmod
    from nak.core import hooks as hooksmod
    from nak.core import plan as planmod
    from nak.core import yamltext
    if not NAME.match(name):
        raise CoreError("bad_name", f"'{name}' isn't a valid hook name: lowercase letters, digits and single hyphens")
    if event not in hooksmod.EVENTS:
        raise CoreError("bad_event", f"event must be one of {', '.join(hooksmod.EVENTS)}")
    if lang not in ("py", "sh"):
        raise CoreError("bad_lang", "a hook script is py (nak's Python) or sh (bash)")
    _known_agents(st, list(agents or []) + list((match or {}).keys()))
    if timeout is not None and timeout < 1:
        raise CoreError("bad_timeout", "timeout is a number of seconds, at least 1")
    about = (about or "").strip() or "TODO: what this hook enforces."
    hooks_dir = st.repo / "hooks"
    script = hooks_dir / f"{name}.{lang}"
    yaml_file = hooks_dir / "hooks.yaml"
    entry: dict = {"event": event, "script": script.name}
    if match:
        entry["match"] = dict(match)
    if agents:
        entry["agents"] = list(agents)
    if timeout is not None:
        entry["timeout"] = timeout
    entry["enabled"] = False
    with planmod.lock():
        if script.exists():
            raise CoreError("exists", f"hooks/{script.name} already exists")
        text = yaml_file.read_text(encoding="utf-8") if yaml_file.is_file() else ""
        new = yamltext.append_entry(text, name, entry, None if about.startswith("TODO") else about)
        tpl, bodies = (HOOK_PY, HOOK_BODY_PY) if lang == "py" else (HOOK_SH, HOOK_BODY_SH)
        hooks_dir.mkdir(exist_ok=True)
        script.write_text(tpl.format(name=name, about=about, event=event, body=bodies[event].format(name=name)),
                          encoding="utf-8", newline="\n")

        def check():
            problems = []
            hooksmod.load_hooks(st.repo, problems)
            return [p for p in problems if p.level == "error"]
        yamltext.write_checked(yaml_file, new, check, extra=[script])
    findings = auditmod._audit_file(script, f"hooks/{script.name}")
    return {"kind": "hook", "name": name, "event": event, "script": f"hooks/{script.name}", "enabled": False,
            "files": [f"hooks/{script.name}", "hooks/hooks.yaml"],
            "findings": [f.to_dict() for f in findings], "counts": auditmod.summary(findings)}


# ---------------------------------------------------------------- MCP servers

MCP_HEAD = "# MCP servers nak writes into each agent (README \"MCP servers and plugins\", nak/core/mcp.py).\n"


def new_mcp(st: State, name: str, url: str | None = None, command: str | None = None, args: list[str] | None = None,
            script: str | None = None, token_env: str | None = None, env_vars: list[str] | None = None,
            tools: list[str] | None = None, approve: bool = False, agents: list[str] | None = None,
            about: str | None = None) -> dict:
    """A new mcp.yaml entry, checked by the same loader nak plan uses (which refuses
    anything that looks like a secret value). On by default: nothing runs until nak apply."""
    from nak.core import mcp as mcpmod
    from nak.core import plan as planmod
    from nak.core import yamltext
    if not NAME.match(name):
        raise CoreError("bad_name", f"'{name}' isn't a valid server name: lowercase letters, digits and single hyphens")
    if sum(1 for x in (url, command, script) if x) != 1:
        raise CoreError("bad_server", "give exactly one of --url, --command or --script")
    if args and not command and not script:
        raise CoreError("bad_server", "--arg goes with --command or --script")
    _known_agents(st, agents or [])
    entry: dict = {}
    for k, v in (("url", url), ("command", command), ("script", script), ("args", list(args or [])),
                 ("token_env", token_env), ("env_vars", list(env_vars or [])), ("tools", list(tools or [])),
                 ("approve", True if approve else None), ("agents", list(agents or []))):
        if v:
            entry[k] = v
    f = st.repo / "mcp.yaml"
    with planmod.lock():
        text = f.read_text(encoding="utf-8") if f.is_file() else MCP_HEAD
        new = yamltext.append_entry(text, name, entry, (about or "").strip() or None)

        def check():
            problems = []
            mcpmod.load_servers(st.repo, problems)
            return [p for p in problems if p.level == "error"]
        yamltext.write_checked(f, new, check)
    return {"kind": "mcp", "name": name, "entry": entry, "files": ["mcp.yaml"], "enabled": True}


# ---------------------------------------------------------------- nak author (agent sessions)

# topic -> (bundled skill, its guide topic or None, what the agent is asked to do)
TOPICS = {
    "skill": ("nak-author", "skill", "write a new skill for the kit"),
    "hook":  ("nak-author", "hook", "add a new hook to the kit"),
    "mcp":   ("nak-author", "mcp", "add an MCP server to the kit"),
    "find":  ("skill-scout", None, "find a skill from someone else's repo and bring it into the kit"),
    "patch": ("skill-scout", None, "patch the downloaded skill"),
    "fork":  ("skill-scout", None, "fork the downloaded skill into core/"),
}
NEEDS_NAME = ("patch", "fork")


def _plain(text: str) -> str:
    """One line with nothing a Windows .cmd shim (cmd.exe) would re-read: npm installs
    the agents that way, so quotes, % and ^ in an argument can break it."""
    text = text.replace('"', "'").replace("%", " percent").replace("^", "")
    return " ".join(text.split())


def author_prompt(topic: str, name: str | None, brief: str | None, skill_loaded: bool) -> str:
    if topic not in TOPICS:
        raise CoreError("bad_topic", f"topic must be one of {', '.join(TOPICS)}")
    if topic in NEEDS_NAME and not name:
        raise CoreError("needs_name", f"nak author {topic} needs the downloaded skill's name")
    if name and not re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]*$", name):
        raise CoreError("bad_name", f"'{name}' isn't a skill, hook or server name")
    skill, guide_topic, task = TOPICS[topic]
    if topic in NEEDS_NAME:
        task = f"{task} {name}"
    elif name:
        task = f"{task}, named {name}"
    if skill_loaded:
        head = f"Use the {skill} skill to {task}."
    else:
        cmd = f"nak guide {skill}" + (f" {guide_topic}" if guide_topic else "")
        head = f"Run `{cmd}` and follow what it prints to {task}."
    if skill == "nak-author" and skill_loaded:
        head += f" Its {guide_topic} guide is references/{guide_topic}.md in the skill (or `nak guide nak-author {guide_topic}`)."
    more = f" What I want: {brief.strip()}" if brief and brief.strip() else " Ask me what it should do first."
    return _plain(head + more)


def set_entry_enabled(st: State, kind: str, name: str, on: bool) -> dict:
    """Turn a hooks.yaml or mcp.yaml entry on or off (its `enabled` key); nak plan shows
    what that changes in each agent."""
    from nak.core import hooks as hooksmod
    from nak.core import mcp as mcpmod
    from nak.core import plan as planmod
    from nak.core import yamltext
    if kind == "hook":
        f, load = st.repo / "hooks" / "hooks.yaml", (lambda ps: hooksmod.load_hooks(st.repo, ps))
    elif kind == "mcp":
        f, load = st.repo / "mcp.yaml", (lambda ps: mcpmod.load_servers(st.repo, ps))
    else:
        raise CoreError("bad_kind", f"unknown kind '{kind}'")
    rel = f.relative_to(st.repo).as_posix()
    with planmod.lock():
        if not f.is_file():
            raise CoreError("unknown_entry", f"no {rel}, so no {kind} named '{name}'")
        text = f.read_text(encoding="utf-8")
        try:
            new = yamltext.set_enabled(text, name, on)
        except CoreError as e:
            if e.code == "unknown_entry":
                raise CoreError("unknown_entry", f"no {kind} named '{name}' in {rel}") from None
            raise
        if new == text:
            return {"kind": kind, "name": name, "on": on, "changed": False, "file": rel}

        def check():
            problems = []
            load(problems)
            return [p for p in problems if p.level == "error"]
        yamltext.write_checked(f, new, check)
    return {"kind": kind, "name": name, "on": on, "changed": True, "file": rel}

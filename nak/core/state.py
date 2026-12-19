"""Read the repo and this machine's choices into one in-memory model. Never writes.

    state = load()
    state.agents["claude"].skills          # where Claude Code reads skills (home-expanded)
    state.skills["kit-canary"]             # every live skill in core/, agents/, vendor/
    state.active["claude"]                 # the skills that should be linked for Claude Code
    state.errors                           # anything that must stop a plan

Skill sources:
    core/<skill>/SKILL.md                  every agent
    agents/<agent>/<skill>/SKILL.md        that agent only
    vendor/<owner>/<skill>/SKILL.md        every agent, or the `agents` list in skills.lock
    deprecated/{core,agents/<a>,vendor/<o>}/<skill>/   never active

Under core/ and agents/<agent>/, skills can sit in category folders at any depth
(core/frontend/react/<skill>/). A folder with a SKILL.md is a skill and nak looks no
further inside it; a folder without one is a category. The path between the root and
the skill is its group ("frontend/react"). Agents' skill folders stay flat: a skill is
linked by its name, wherever it sits in the repo.

Active set for an agent = the selected profile, then the lines of the local
enabled file in order (later lines win), keeping only skills available to it.
A line ending in "/" names a group: every live skill in it and in the groups below it.

A profile is profiles/<name>.txt (one skill per line) or profiles/<name>.toml, which
can also hold what a session gets besides skills (used by nak run):

    skills = ["help", "kit"]
    tools  = ["read", "grep", "glob"]   # neutral tool names: the only tools a session gets
    mcp    = ["context7"]               # MCP servers from mcp.yaml (phase 8)
"""
from __future__ import annotations

import dataclasses
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from nak.core import paths
from nak.core.errors import CoreError

PROFILE_DEFAULT = "default"
NEUTRAL_TOOLS = ("read", "grep", "glob", "edit", "write", "shell", "web")
PROFILE_KEYS = ("skills", "tools", "mcp")
REQUIRED_AGENT_KEYS = ("name", "cli", "skills")
PATH_KEYS = ("skills", "agents", "settings", "hooks", "mcp", "instructions")


class StateError(CoreError):
    """The repo can't be read at all (missing or broken targets.toml)."""


@dataclass(frozen=True)
class Problem:
    level: str                  # "error": a plan must refuse; "warning": shown, not blocking
    code: str
    message: str
    path: Path | None = None


@dataclass(frozen=True)
class Agent:
    id: str
    name: str
    cli: str
    skills: Path                # home-expanded
    paths: dict[str, Path]      # every path key present (skills, agents, settings, ...), home-expanded
    config: dict                # the raw targets.toml section


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    path: Path                  # the skill folder
    source: str                 # "core" | "agents" | "vendor"
    agent: str | None = None    # set for agents/<agent>/ skills
    owner: str | None = None    # set for vendor/<owner>/ skills
    deprecated: bool = False
    only: tuple[str, ...] | None = None     # vendor skills: skills.lock `agents` scope
    group: str | None = None    # category path under core/ or agents/<agent>/ ("frontend/react")

    def available_to(self, agent_id: str) -> bool:
        return (not self.deprecated and (self.agent is None or self.agent == agent_id)
                and (self.only is None or agent_id in self.only))

    @property
    def scope(self) -> str | None:
        """Which agents can have it, for messages: "claude" or "claude, codex"; None = every agent."""
        if self.agent:
            return self.agent
        return ", ".join(self.only) if self.only is not None else None


@dataclass
class State:
    repo: Path
    home: Path
    agents: dict[str, Agent]
    skills: dict[str, Skill]            # live skills by name (duplicates and broken ones left out)
    deprecated: dict[str, Skill]
    profile: str
    active: dict[str, list[Skill]]      # agent id -> skills to link, sorted by name
    problems: list[Problem] = field(default_factory=list)
    session: dict = field(default_factory=dict)     # the profile's tools / mcp lists (.toml profiles)

    @property
    def errors(self) -> list[Problem]:
        return [p for p in self.problems if p.level == "error"]

    @property
    def warnings(self) -> list[Problem]:
        return [p for p in self.problems if p.level == "warning"]


# ---------------------------------------------------------------- local config

def config_dir() -> Path:
    """This machine's own choices, never committed: ~/.config/nak/."""
    return paths.home() / ".config" / "nak"


# ---------------------------------------------------------------- targets.toml

def load_agents(repo: Path) -> dict[str, Agent]:
    f = repo / "targets.toml"
    if not f.is_file():
        raise StateError("no_targets", f"{f} not found")
    try:
        data = tomllib.loads(f.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise StateError("bad_targets", f"{f}: {e}") from None
    agents = {}
    for agent_id, cfg in data.items():
        if not isinstance(cfg, dict):
            raise StateError("bad_targets", f"{f}: '{agent_id}' must be a [section]")
        missing = [k for k in REQUIRED_AGENT_KEYS if not cfg.get(k)]
        if missing:
            raise StateError("bad_targets", f"{f}: [{agent_id}] is missing {', '.join(missing)}")
        agent_paths = {}
        for k in PATH_KEYS:
            v = cfg.get(k)
            if v and v != "cli":
                if not isinstance(v, str) or not v.startswith("~/"):
                    raise StateError("bad_targets", f"{f}: [{agent_id}] {k} must start with ~/ (got {v!r})")
                agent_paths[k] = paths.expand(v)
        agents[agent_id] = Agent(agent_id, cfg["name"], cfg["cli"], agent_paths["skills"], agent_paths, cfg)
    if not agents:
        raise StateError("bad_targets", f"{f}: no agents defined")
    return agents


# ---------------------------------------------------------------- SKILL.md

def parse_frontmatter(text: str) -> dict[str, str] | None:
    """Top-level scalar keys of a YAML frontmatter block; None if there is none.

    Handles what SKILL.md files use: plain, 'single' and "double" quoted values,
    > and | block scalars, plain values continued on indented lines, # comments.
    Nested mappings and lists come back as "".
    """
    text = text.lstrip("\ufeff").replace("\r\n", "\n")
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        return None
    try:
        end = next(i for i in range(1, len(lines)) if lines[i].strip() in ("---", "..."))
    except StopIteration:
        return None
    body = lines[1:end]

    out: dict[str, str] = {}
    i = 0
    key_re = re.compile(r"^([A-Za-z_][\w.-]*)\s*:(?:\s+(.*))?$")
    while i < len(body):
        m = key_re.match(body[i])
        i += 1
        if not m:
            continue
        key, raw = m.group(1), (m.group(2) or "").strip()
        cont = []                                   # following indented (or blank) lines
        while i < len(body) and (body[i][:1] in (" ", "\t") or not body[i].strip()):
            cont.append(body[i])
            i += 1
        while cont and not cont[-1].strip():
            cont.pop()
        out[key] = _scalar(raw, cont)
    return out


def _scalar(raw: str, cont: list[str]) -> str:
    if raw[:1] in (">", "|"):
        indents = [len(l) - len(l.lstrip()) for l in cont if l.strip()]
        cut = min(indents) if indents else 0
        block = [l[cut:] if l.strip() else "" for l in cont]
        if raw[0] == "|":
            return "\n".join(block).strip("\n")
        paras, cur = [], []
        for l in block:
            if l:
                cur.append(l.strip())
            else:
                paras.append(" ".join(cur))
                cur = []
        paras.append(" ".join(cur))
        return "\n".join(paras).strip()
    if raw[:1] in ("'", '"'):
        q = raw[0]
        joined = " ".join([raw] + [l.strip() for l in cont if l.strip()])
        close = _closing_quote(joined, q)
        inner = joined[1:close] if close else joined[1:]
        if q == "'":
            return inner.replace("''", "'")
        return re.sub(r'\\(["\\nt])', lambda m: {"n": "\n", "t": "\t"}.get(m.group(1), m.group(1)), inner)
    if not raw and cont:                           # nested mapping or list
        return ""
    parts = [raw] + [l.strip() for l in cont if l.strip()]
    value = " ".join(p for p in parts if p)
    return re.split(r"\s+#", value, maxsplit=1)[0].strip()


def _closing_quote(s: str, q: str) -> int | None:
    i = 1
    while i < len(s):
        if q == "'" and s[i] == "'":
            if s[i + 1:i + 2] == "'":
                i += 2
                continue
            return i
        if q == '"':
            if s[i] == "\\":
                i += 2
                continue
            if s[i] == '"':
                return i
        i += 1
    return None


# ---------------------------------------------------------------- finding skills

def _skill_dirs(repo: Path, agent_ids: set[str], problems: list[Problem]):
    """Yield (folder, source, agent, owner, deprecated, group) for every candidate skill folder."""
    def children(d: Path):
        return sorted(c for c in d.iterdir() if c.is_dir() and not c.name.startswith(".")) if d.is_dir() else []

    def walk(root: Path, source, agent, deprecated, group=()):
        """Skill folders under root (those with a SKILL.md), through category folders."""
        for c in children(root):
            if (c / "SKILL.md").exists() or c.is_symlink() or _is_junction(c):
                # a skill (or a link, never followed: find_skills reports it if it isn't one)
                yield c, source, agent, None, deprecated, "/".join(group) or None
                continue
            sub = list(walk(c, source, agent, deprecated, group + (c.name,)))
            yield from sub
            if not sub:
                yield c, source, agent, None, deprecated, "/".join(group) or None   # warned as no SKILL.md

    for prefix, deprecated in ((repo, False), (repo / "deprecated", True)):
        yield from walk(prefix / "core", "core", None, deprecated)
        for a in children(prefix / "agents"):
            if not deprecated and a.name not in agent_ids:
                problems.append(Problem("warning", "unknown_agent_folder",
                                        f"agents/{a.name}/ has no [{a.name}] in targets.toml; its skills are never linked", a))
            yield from walk(a, "agents", a.name, deprecated)
        for o in children(prefix / "vendor"):
            for d in children(o):
                yield d, "vendor", None, o.name, deprecated, None


def _is_junction(p: Path) -> bool:
    import os
    return bool(getattr(os.path, "isjunction", lambda _: False)(p))


def find_skills(repo: Path, agent_ids: set[str], problems: list[Problem]) -> tuple[dict[str, Skill], dict[str, Skill]]:
    found: dict[str, list[Skill]] = {}
    for d, source, agent, owner, deprecated, group in _skill_dirs(repo, agent_ids, problems):
        rel = d.relative_to(repo).as_posix()
        md = d / "SKILL.md"
        if not md.is_file():
            problems.append(Problem("warning", "no_skill_md", f"{rel}/ has no SKILL.md and no skills inside; ignored", d))
            continue
        fm = parse_frontmatter(md.read_text(encoding="utf-8", errors="replace"))
        if fm is None:
            problems.append(Problem("error", "bad_skill", f"{rel}/SKILL.md has no frontmatter", md))
            continue
        name, desc = fm.get("name", "").strip(), fm.get("description", "").strip()
        if not name or not desc:
            problems.append(Problem("error", "bad_skill",
                                    f"{rel}/SKILL.md frontmatter needs name and description", md))
            continue
        if name != d.name:
            problems.append(Problem("error", "name_mismatch",
                                    f"{rel}/SKILL.md says name '{name}' but the folder is '{d.name}'", md))
            continue
        found.setdefault(name, []).append(Skill(name, desc, d, source, agent, owner, deprecated, group=group))

    scopes = _lock_scopes(repo, agent_ids, problems)
    from nak.core import bundled
    reserved = bundled.names()
    live, retired = {}, {}
    for name, copies in sorted(found.items()):
        if name in reserved:
            where = ", ".join(c.path.relative_to(repo).as_posix() for c in copies)
            problems.append(Problem("error", "reserved_name",
                                    f"skill name '{name}' belongs to a skill nak ships (nak/skills/); rename {where}"))
            continue
        if len(copies) > 1:
            where = ", ".join(c.path.relative_to(repo).as_posix() for c in copies)
            problems.append(Problem("error", "duplicate_skill",
                                    f"skill name '{name}' is used more than once: {where}"))
            continue
        s = copies[0]
        if s.source == "vendor" and name in scopes:
            s = dataclasses.replace(s, only=scopes[name])
        (retired if s.deprecated else live)[name] = s
    return live, retired


def _lock_scopes(repo: Path, agent_ids: set[str], problems: list[Problem]) -> dict[str, tuple[str, ...]]:
    """skills.lock `agents` lists. A broken lock stops plans (the scope can't be known)."""
    from nak.core import lock
    try:
        entries = lock.read(repo)
    except CoreError as e:
        problems.append(Problem("error", e.code, e.message, repo / lock.FILE))
        return {}
    out = {}
    for name, e in entries.items():
        if e.agents is None:
            continue
        unknown = [a for a in e.agents if a not in agent_ids]
        if unknown:
            problems.append(Problem("warning", "unknown_agent",
                                    f"skills.lock [{name}] agents names {', '.join(unknown)}, not in targets.toml"))
        out[name] = tuple(e.agents)
    return out


# ---------------------------------------------------------------- active set

def _read_list(f: Path) -> list[tuple[int, str]]:
    """(line number, text) for each non-empty line, # comments removed."""
    return _parse_list(f.read_text(encoding="utf-8"))


def _parse_list(text: str) -> list[tuple[int, str]]:
    out = []
    for n, line in enumerate(text.lstrip("\ufeff").splitlines(), 1):
        line = line.split("#", 1)[0].strip()
        if line:
            out.append((n, line))
    return out


def selected_profile() -> str:
    f = config_dir() / "profile"
    if f.is_file():
        name = f.read_text(encoding="utf-8").strip()
        if name:
            return name
    return PROFILE_DEFAULT


def is_group_ref(ref: str) -> bool:
    """"frontend/" (or "frontend/react/") names a group; anything else is a skill name."""
    return ref.endswith("/") and ref.strip("/") != ""


def groups(skills) -> set[str]:
    """Every group the skills sit in, with the groups above it ("a/b" gives "a" and "a/b")."""
    out = set()
    for s in (skills.values() if isinstance(skills, dict) else skills):
        if s.group:
            parts = s.group.split("/")
            out.update("/".join(parts[:i]) for i in range(1, len(parts) + 1))
    return out


def in_group(skill: Skill, group: str) -> bool:
    """True if the skill sits in this group or one below it."""
    group = group.strip("/")
    return bool(skill.group) and (skill.group == group or skill.group.startswith(group + "/"))


def expand(ref: str, skills: dict[str, Skill]) -> list[str]:
    """The skills (by name) a group reference covers."""
    return sorted(n for n, s in skills.items() if in_group(s, ref))


def _check_ref(ref, where, skills, deprecated, problems) -> list[str] | None:
    """Skill names a profile or enabled line names; None (with a problem) if it names nothing known."""
    if is_group_ref(ref):
        if ref.strip("/") in groups(skills) | groups(deprecated):
            return expand(ref, skills)
        problems.append(Problem("error", "unknown_group", f"{where}: no group named '{ref}'"))
        return None
    return [ref] if _check_name(ref, where, skills, deprecated, problems) else None


def _check_name(name, where, skills, deprecated, problems) -> bool:
    if name in skills:
        return True
    if name in deprecated:
        problems.append(Problem("warning", "deprecated_skill", f"{where}: '{name}' is deprecated; not linked"))
    else:
        problems.append(Problem("error", "unknown_skill", f"{where}: no skill named '{name}'"))
    return False


def active_sets(repo, agents, skills, deprecated, profile, problems,
                enabled: str | None = None) -> dict[str, list[Skill]]:
    # wanted[agent] = set of names
    wanted = {a: set() for a in agents}

    for where, line in profile_skills(repo, profile, problems):
        for name in _check_ref(line, where, skills, deprecated, problems) or []:
            for a in agents:
                wanted[a].add(name)

    ef = config_dir() / "enabled"
    if enabled is None and ef.is_file():
        enabled = ef.read_text(encoding="utf-8")
    if enabled is not None:
        for n, line in _parse_list(enabled):
            where = f"{ef}:{n}"
            parts = line.split()
            off = parts[0].startswith("-")
            name = parts[0].lstrip("+-")
            if len(parts) > 2 or not name.strip("/"):
                problems.append(Problem("error", "bad_enabled_line",
                                        f"{where}: expected '[+|-]<skill or group/> [<agent>]'", ef))
                continue
            targets = list(agents)
            if len(parts) == 2:
                if parts[1] not in agents:
                    problems.append(Problem("error", "unknown_agent", f"{where}: no agent '{parts[1]}' in targets.toml", ef))
                    continue
                targets = [parts[1]]
            if is_group_ref(name):
                for n in _check_ref(name, where, skills, deprecated, problems) or []:
                    for a in targets:
                        (wanted[a].discard if off else wanted[a].add)(n)
                continue
            if not off and not _check_name(name, where, skills, deprecated, problems):
                continue
            if not off and len(parts) == 2 and not skills[name].available_to(parts[1]):
                problems.append(Problem("warning", "wrong_agent",
                                        f"{where}: '{name}' is only for {skills[name].scope}; not linked for {parts[1]}", ef))
            for a in targets:
                (wanted[a].discard if off else wanted[a].add)(name)

    return {a: sorted((skills[n] for n in names if n in skills and skills[n].available_to(a)),
                      key=lambda s: s.name)
            for a, names in wanted.items()}


# ---------------------------------------------------------------- profiles

def profile_file(repo: Path, name: str) -> Path | None:
    for ext in (".txt", ".toml"):
        f = repo / "profiles" / f"{name}{ext}"
        if f.is_file():
            return f
    return None


def _profile_toml(f: Path, problems: list[Problem]) -> dict | None:
    try:
        data = tomllib.loads(f.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        problems.append(Problem("error", "bad_profile", f"profiles/{f.name}: {e}", f))
        return None
    bad = sorted(set(data) - set(PROFILE_KEYS))
    if bad:
        problems.append(Problem("error", "bad_profile", f"profiles/{f.name}: unknown key(s) {', '.join(bad)} "
                                                        f"(a profile has {', '.join(PROFILE_KEYS)})", f))
        return None
    for k in PROFILE_KEYS:
        v = data.get(k, [])
        if not isinstance(v, list) or not all(isinstance(x, str) and x.strip() for x in v):
            problems.append(Problem("error", "bad_profile", f"profiles/{f.name}: {k} must be a list of names", f))
            return None
    unknown = [t for t in data.get("tools", []) if t not in NEUTRAL_TOOLS]
    if unknown:
        problems.append(Problem("error", "bad_profile", f"profiles/{f.name}: unknown tool(s) {', '.join(unknown)} "
                                                        f"(neutral names: {', '.join(NEUTRAL_TOOLS)})", f))
        return None
    return data


def profile_skills(repo: Path, name: str, problems: list[Problem]) -> list[tuple[str, str]]:
    """(where, skill name) for each skill a profile lists; problems for a missing or broken one."""
    if len([e for e in (".txt", ".toml") if (repo / "profiles" / f"{name}{e}").is_file()]) > 1:
        problems.append(Problem("error", "duplicate_profile", f"profiles/{name}.txt and profiles/{name}.toml both exist"))
        return []
    f = profile_file(repo, name)
    if f is None:
        problems.append(Problem("error", "no_profile", f"profile '{name}' not found ({repo / 'profiles' / name}.txt or .toml)"))
        return []
    if f.suffix == ".toml":
        data = _profile_toml(f, problems)
        return [(f"profiles/{f.name}", s) for s in (data or {}).get("skills", [])]
    out = []
    for n, line in _read_list(f):
        where = f"profiles/{f.name}:{n}"
        if len(line.split()) != 1:
            problems.append(Problem("error", "bad_profile_line", f"{where}: one skill name (or group/) per line", f))
        else:
            out.append((where, line))
    return out


def profile_session(repo: Path, name: str) -> dict:
    """A .toml profile's tools / mcp lists ({} for .txt profiles or broken files)."""
    f = profile_file(repo, name)
    if f is None or f.suffix != ".toml":
        return {}
    data = _profile_toml(f, []) or {}
    return {k: data[k] for k in ("tools", "mcp") if k in data}


# ---------------------------------------------------------------- entry point

def profile_names(repo: Path) -> list[str]:
    d = repo / "profiles"
    if not d.is_dir():
        return []
    return sorted({f.stem for f in d.iterdir() if f.is_file() and f.suffix in (".txt", ".toml")})


def load(repo: Path | None = None, profile: str | None = None, enabled: str | None = None) -> State:
    """profile: work out the active set for this profile instead of the selected one
    (used to preview `nak profile <name>` and for `nak run --profile`).
    enabled: the text of ~/.config/nak/enabled to use instead of the file (pending
    changes, previewed before they're written)."""
    repo = (repo or paths.repo_root()).resolve()
    agents = load_agents(repo)
    problems: list[Problem] = []
    skills, deprecated = find_skills(repo, set(agents), problems)
    profile = profile or selected_profile()
    active = active_sets(repo, agents, skills, deprecated, profile, problems, enabled)
    return State(repo, paths.home(), agents, skills, deprecated, profile, active, problems,
                 profile_session(repo, profile))

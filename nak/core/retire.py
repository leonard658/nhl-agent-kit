"""Retiring and restoring skills and agents. Never deletes anything.

    retire.deprecate(st, "old-skill", reason="...", replaced_by="new-skill")
    retire.restore(st, "old-skill")
    retire.deprecate_agent(st, "someagent", reason="...")
    retire.restore_agent(st, "someagent")

A retired skill moves from <where>/<skill>/ to deprecated/<where>/<skill>/ (core/,
agents/<a>/ or vendor/<o>/, category folders included) with a DEPRECATED.md beside its
SKILL.md; category folders it leaves empty are removed:

    ---
    date: 2026-12-14
    reason: replaced by a better one
    replaced_by: new-skill          # or null
    from: core/old-skill            # where restore puts it back
    profiles: [default]             # profiles it was in (restore puts it back in them)
    ---

Profiles that listed it get the replacement instead (if given and not already there),
or lose the line. Its links go on the next nak apply. A retired agent's folder
agents/<a>/ moves to deprecated/agents/<a>/, and its [a] section leaves targets.toml;
the section's text is kept in that folder's DEPRECATED.md so restore can put it back.
These are repo edits: commit them yourself.
"""
from __future__ import annotations

import os
import re
import shutil
import tomllib
from datetime import date
from pathlib import Path

from nak.core.errors import CoreError
from nak.core.state import State, profile_names

DEPRECATED_MD = "DEPRECATED.md"


class RetireError(CoreError):
    pass


def _front(meta: dict, body: str) -> str:
    import yaml
    return "---\n" + yaml.safe_dump(meta, sort_keys=False, allow_unicode=True) + "---\n\n" + body


def read_info(folder: Path) -> dict:
    """DEPRECATED.md's frontmatter ({} if it has none)."""
    import yaml
    f = folder / DEPRECATED_MD
    if not f.is_file():
        return {}
    text = f.read_text(encoding="utf-8").replace("\r\n", "\n")
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    if not m:
        return {}
    try:
        data = yaml.safe_load(m.group(1))
    except yaml.YAMLError:
        return {}
    if not isinstance(data, dict):
        return {}
    if isinstance(data.get("date"), date):
        data["date"] = data["date"].isoformat()
    return data


def _profile_lines(repo: Path, name: str) -> dict[str, list[str]]:
    """profile -> its lines (kept as written), for .txt profiles that list `name`."""
    out = {}
    for p in profile_names(repo):
        f = repo / "profiles" / f"{p}.txt"
        if not f.is_file():
            continue
        lines = f.read_text(encoding="utf-8").splitlines()
        if any(l.split("#", 1)[0].strip() == name for l in lines):
            out[p] = lines
    return out


def _toml_profiles(repo: Path, name: str) -> dict[str, list[str]]:
    """profile -> its skills list, for .toml profiles that list `name`."""
    out = {}
    for p in profile_names(repo):
        f = repo / "profiles" / f"{p}.toml"
        if f.is_file():
            try:
                skills = tomllib.loads(f.read_text(encoding="utf-8")).get("skills", [])
            except tomllib.TOMLDecodeError:
                continue
            if name in skills:
                out[p] = list(skills)
    return out


def _edit_toml_skills(f: Path, old: str | None, new: str | None, expect: list[str]):
    """Change one quoted name in a .toml profile's skills list (old -> new, or drop old, or
    append new when old is None), keeping the rest of the file as written. Refuses if the
    result doesn't parse to `expect`."""
    text = f.read_text(encoding="utf-8")
    m = re.search(r"(?ms)^skills\s*=\s*\[(.*?)\]", text)
    if not m:
        raise RetireError("bad_profile", f"profiles/{f.name}: no skills = [...] list to edit")
    body = m.group(1)
    items = [x for x in re.split(r",", body)]
    names = [x.strip().strip("\"'") for x in items]
    if old is not None:
        i = next((k for k, x in enumerate(names) if x == old), None)
        if i is None:
            raise RetireError("bad_profile", f"profiles/{f.name}: '{old}' not found in skills")
        if new is None:
            del items[i]
        else:
            items[i] = items[i].replace(old, new, 1)
    else:
        items = [x for x in items if x.strip()] + [f' "{new}"']
    joined = ",".join(items)
    out = text[:m.start(1)] + joined + text[m.end(1):]
    try:
        got = tomllib.loads(out).get("skills", [])
    except tomllib.TOMLDecodeError:
        got = None
    if got != expect:
        raise RetireError("bad_profile", f"profiles/{f.name}: couldn't edit its skills list safely; edit it by hand")
    f.write_text(out, encoding="utf-8")


def _write_lines(f: Path, lines: list[str]):
    tmp = f.with_name(f".{f.name}.nak-tmp")
    tmp.write_text("".join(l + "\n" for l in lines), encoding="utf-8")
    os.replace(tmp, f)


# ---------------------------------------------------------------- skills

def _prune(folder: Path, levels: int):
    """Remove up to `levels` empty category folders above a skill folder that just moved."""
    d = folder.parent
    for _ in range(levels):
        if not d.is_dir() or any(d.iterdir()):
            return
        d.rmdir()
        d = d.parent


def _levels(group: str | None) -> int:
    return len(group.split("/")) if group else 0


def deprecate(st: State, name: str, reason: str, replaced_by: str | None = None, today: date | None = None) -> dict:
    from nak.core import plan as planmod
    if name in st.deprecated:
        raise RetireError("already_deprecated", f"'{name}' is already deprecated")
    if name not in st.skills:
        raise RetireError("unknown_skill", f"no skill named '{name}' (see nak list)")
    if not reason or not reason.strip():
        raise RetireError("no_reason", "say why with --reason (it goes in DEPRECATED.md)")
    if replaced_by is not None:
        if replaced_by == name:
            raise RetireError("bad_replacement", "a skill can't replace itself")
        if replaced_by not in st.skills:
            raise RetireError("bad_replacement", f"no live skill named '{replaced_by}' to replace it with")
    skill = st.skills[name]
    rel = skill.path.relative_to(st.repo)
    dest = st.repo / "deprecated" / rel
    with planmod.lock():
        if dest.exists():
            raise RetireError("exists", f"deprecated/{rel.as_posix()} already exists")
        touched = _profile_lines(st.repo, name)
        changed = {}
        for p, lines in touched.items():
            has_repl = replaced_by is not None and any(l.split("#", 1)[0].strip() == replaced_by for l in lines)
            new, swapped = [], False
            for l in lines:
                if l.split("#", 1)[0].strip() == name:
                    if replaced_by is not None and not has_repl and not swapped:
                        new.append(l.replace(name, replaced_by, 1))
                        swapped = True
                    continue
                new.append(l)
            changed[p] = "swapped" if swapped else "removed"
            _write_lines(st.repo / "profiles" / f"{p}.txt", new)
        tomls = _toml_profiles(st.repo, name)
        for p, skills in tomls.items():
            f = st.repo / "profiles" / f"{p}.toml"
            if replaced_by is not None and replaced_by not in skills:
                _edit_toml_skills(f, name, replaced_by, [replaced_by if s == name else s for s in skills])
                changed[p] = "swapped"
            else:
                _edit_toml_skills(f, name, None, [s for s in skills if s != name])
                changed[p] = "removed"
        touched = {**touched, **tomls}
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(skill.path), str(dest))
        _prune(skill.path, _levels(skill.group))
        meta = {"date": (today or date.today()).isoformat(), "reason": reason.strip(), "replaced_by": replaced_by,
                "from": rel.as_posix(), "profiles": sorted(touched)}
        body = f"# {name} is deprecated\n\n{reason.strip()}\n"
        if replaced_by:
            body += f"\nUse `{replaced_by}` instead.\n"
        (dest / DEPRECATED_MD).write_text(_front(meta, body), encoding="utf-8")
    return {"skill": name, "from": rel.as_posix(), "to": dest.relative_to(st.repo).as_posix(),
            "replaced_by": replaced_by, "profiles": changed}


def restore(st: State, name: str) -> dict:
    from nak.core import plan as planmod
    if name in st.skills:
        raise RetireError("not_deprecated", f"'{name}' isn't deprecated")
    if name not in st.deprecated:
        raise RetireError("unknown_skill", f"no deprecated skill named '{name}' (see nak list --deprecated)")
    folder = st.deprecated[name].path
    info = read_info(folder)
    back = folder.relative_to(st.repo / "deprecated")
    if info.get("from") and Path(info["from"]).as_posix() != back.as_posix():
        raise RetireError("moved", f"DEPRECATED.md says it came from {info['from']} but it sits in deprecated/{back.as_posix()}")
    dest = st.repo / back
    with planmod.lock():
        if dest.exists():
            raise RetireError("exists", f"{back.as_posix()} already exists; move it aside first")
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(folder), str(dest))
        _prune(folder, _levels(st.deprecated[name].group))
        (dest / DEPRECATED_MD).unlink(missing_ok=True)
        readded = []
        for p in info.get("profiles") or []:
            f = st.repo / "profiles" / f"{p}.txt"
            t = st.repo / "profiles" / f"{p}.toml"
            if f.is_file():
                lines = f.read_text(encoding="utf-8").splitlines()
                if not any(l.split("#", 1)[0].strip() == name for l in lines):
                    _write_lines(f, lines + [name])
                    readded.append(p)
            elif t.is_file():
                skills = tomllib.loads(t.read_text(encoding="utf-8")).get("skills", [])
                if name not in skills:
                    _edit_toml_skills(t, None, name, skills + [name])
                    readded.append(p)
    return {"skill": name, "to": back.as_posix(), "profiles": readded, "info": info}


# ---------------------------------------------------------------- agents

def _section_span(text: str, agent: str) -> tuple[int, int] | None:
    """[start, end) line indexes of the [agent] table, through the blank lines after it."""
    lines = text.splitlines()
    head = re.compile(rf"^\[\s*{re.escape(agent)}\s*\]\s*(#.*)?$")
    start = next((i for i, l in enumerate(lines) if head.match(l)), None)
    if start is None:
        return None
    end = next((i for i in range(start + 1, len(lines)) if re.match(r"^\[", lines[i])), len(lines))
    return start, end


def deprecate_agent(st: State, agent: str, reason: str | None = None, today: date | None = None) -> dict:
    from nak.core import plan as planmod
    if agent not in st.agents:
        raise RetireError("unknown_agent", f"no agent '{agent}' in targets.toml ({', '.join(st.agents)})")
    if len(st.agents) == 1:
        raise RetireError("last_agent", "it's the only agent in targets.toml")
    tf = st.repo / "targets.toml"
    text = tf.read_text(encoding="utf-8")
    span = _section_span(text, agent)
    if span is None:
        raise RetireError("bad_targets", f"couldn't find a [{agent}] line in targets.toml")
    lines = text.splitlines()
    section = "\n".join(lines[span[0]:span[1]]).rstrip("\n") + "\n"
    new = "\n".join(lines[:span[0]] + lines[span[1]:]).rstrip("\n") + "\n"
    before, after = tomllib.loads(text), tomllib.loads(new)
    if agent in after or {k: v for k, v in before.items() if k != agent} != after:
        raise RetireError("bad_targets", f"removing [{agent}] would change other agents; edit targets.toml by hand")
    src, dest = st.repo / "agents" / agent, st.repo / "deprecated" / "agents" / agent
    moved = src.exists()
    with planmod.lock():
        if dest.exists():
            raise RetireError("exists", f"deprecated/agents/{agent} already exists")
        if moved:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dest))
        else:
            dest.mkdir(parents=True)
        meta = {"date": (today or date.today()).isoformat(), "reason": (reason or "").strip() or None,
                "kind": "agent", "from": f"agents/{agent}"}
        body = (f"# {agent} is retired\n\nIts targets.toml section, which `nak restore --agent {agent}` puts back:\n\n"
                f"```toml\n{section}```\n")
        (dest / DEPRECATED_MD).write_text(_front(meta, body), encoding="utf-8")
        tmp = tf.with_name(".targets.toml.nak-tmp")
        tmp.write_text(new, encoding="utf-8")
        os.replace(tmp, tf)
    return {"agent": agent, "moved": moved, "to": f"deprecated/agents/{agent}",
            "section": section}


def restore_agent(st: State, agent: str) -> dict:
    from nak.core import plan as planmod
    if agent in st.agents:
        raise RetireError("not_deprecated", f"'{agent}' is in targets.toml")
    folder = st.repo / "deprecated" / "agents" / agent
    md = folder / DEPRECATED_MD
    if not md.is_file():
        raise RetireError("unknown_agent", f"no retired agent '{agent}' (deprecated/agents/{agent}/DEPRECATED.md)")
    m = re.search(r"```toml\n(.*?)```", md.read_text(encoding="utf-8").replace("\r\n", "\n"), re.S)
    if not m:
        raise RetireError("bad_deprecated", f"{md} has no targets.toml section to put back")
    section = m.group(1)
    tf = st.repo / "targets.toml"
    new = tf.read_text(encoding="utf-8").rstrip("\n") + "\n\n" + section
    if agent not in tomllib.loads(new):
        raise RetireError("bad_deprecated", f"the saved section doesn't define [{agent}]")
    dest = st.repo / "agents" / agent
    with planmod.lock():
        if dest.exists():
            raise RetireError("exists", f"agents/{agent} already exists")
        md.unlink()
        if any(folder.iterdir()):
            shutil.move(str(folder), str(dest))
        else:
            folder.rmdir()
        tmp = tf.with_name(".targets.toml.nak-tmp")
        tmp.write_text(new, encoding="utf-8")
        os.replace(tmp, tf)
    return {"agent": agent, "to": f"agents/{agent}" if dest.exists() else None}

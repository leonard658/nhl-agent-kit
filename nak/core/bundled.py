"""Skills that ship inside the nak package (nak/skills/), not in the repo's content.

They are nak's own tools for working on the kit (nak-author: new skills, hooks and MCP
servers; skill-scout: finding, importing and adapting other people's skills). They are
never linked into an agent, never in a profile, and can't be enabled or deprecated:
`nak author` loads one for a single session, `nak guide` prints one, and `nak list
--library` / `nak show` include them so the help skill finds them mid-session. Their
names are reserved: a repo skill or role with one of them is an error.
"""
from __future__ import annotations

from pathlib import Path

from nak.core.errors import CoreError


def bundled_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "skills"


def bundled_skills() -> dict:
    """name -> state.Skill (source "nak") for every well-formed nak/skills/<name>/SKILL.md."""
    from nak.core.state import Skill, parse_frontmatter
    out = {}
    root = bundled_dir()
    if not root.is_dir():
        return out
    for d in sorted(c for c in root.iterdir() if c.is_dir() and not c.name.startswith((".", "_"))):
        md = d / "SKILL.md"
        if not md.is_file():
            continue
        fm = parse_frontmatter(md.read_text(encoding="utf-8", errors="replace")) or {}
        name, desc = (fm.get("name") or "").strip(), (fm.get("description") or "").strip()
        if name == d.name and desc:
            out[name] = Skill(name, desc, d, "nak")
    return out


def names() -> set[str]:
    return set(bundled_skills())


def topics(skill_dir: Path) -> list[str]:
    ref = skill_dir / "references"
    return sorted(p.stem for p in ref.glob("*.md")) if ref.is_dir() else []


def guide(skill: str | None = None, topic: str | None = None) -> dict:
    """No skill: the bundled skills and their topics. A skill: its SKILL.md. A topic: that
    skill's references/<topic>.md. Reads only."""
    found = bundled_skills()
    if skill is None:
        return {"skills": [{"name": s.name, "description": s.description, "topics": topics(s.path)}
                           for s in found.values()]}
    s = found.get(skill)
    if s is None:
        raise CoreError("unknown_guide", f"no nak guide named '{skill}' ({', '.join(found) or 'none'})")
    if topic is None:
        f = s.path / "SKILL.md"
    else:
        if topic not in topics(s.path):
            have = ", ".join(topics(s.path)) or "none"
            raise CoreError("unknown_topic", f"{skill} has no topic '{topic}' ({have})")
        f = s.path / "references" / f"{topic}.md"
    return {"skill": skill, "topic": topic, "dir": str(s.path), "path": str(f),
            "text": f.read_text(encoding="utf-8")}

"""Project scope: what the repo you're working in gives each agent. Read-only, always.

    items = project.items(Path.cwd())

nak never writes a project's own config. Inside a repo (the nearest folder up from cwd
holding .git), these show next to your own setup, tagged [project]:

  skill         .claude/skills/<s>/SKILL.md
  role          .claude/agents/*.md
  mcp           .mcp.json mcpServers
  hooks         .claude/settings.json hooks
  instructions  CLAUDE.md at the root

These are Claude Code's places; another agent's go beside them in items().
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from nak.core import paths
from nak.core.state import parse_frontmatter


@dataclass(frozen=True)
class Item:
    kind: str
    name: str
    agents: tuple[str, ...]
    path: str               # relative to the project root

    def to_dict(self) -> dict:
        d = asdict(self)
        d["agents"] = list(self.agents)
        return d


def root(start: Path) -> Path | None:
    """The nearest folder at or above start that holds .git, stopping at home."""
    home = paths.home().resolve()
    p = start.resolve()
    for d in [p, *p.parents]:
        if (d / ".git").exists():
            return d
        if d == home:
            return None
    return None


def _skills(base: Path, agents: tuple[str, ...], rel: str) -> list[Item]:
    d = base / rel
    out = []
    if d.is_dir():
        for s in sorted(d.iterdir()):
            md = s / "SKILL.md"
            if md.is_file():
                fm = parse_frontmatter(md.read_text(encoding="utf-8", errors="replace")) or {}
                out.append(Item("skill", fm.get("name") or s.name, agents, f"{rel}/{s.name}"))
    return out


def _files(base: Path, rel: str, pattern: str, kind: str, agents: tuple[str, ...]) -> list[Item]:
    d = base / rel
    return [Item(kind, f.stem, agents, f"{rel}/{f.name}") for f in sorted(d.glob(pattern))] if d.is_dir() else []


def _json(f: Path) -> dict:
    try:
        d = json.loads(f.read_text(encoding="utf-8-sig"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def items(start: Path) -> dict:
    r = root(start)
    if r is None:
        return {"root": None, "items": []}
    out: list[Item] = []
    out += _skills(r, ("claude",), ".claude/skills")
    out += _files(r, ".claude/agents", "*.md", "role", ("claude",))
    for name in sorted(_json(r / ".mcp.json").get("mcpServers") or {}):
        out.append(Item("mcp", name, ("claude",), ".mcp.json"))
    for ev in sorted(_json(r / ".claude" / "settings.json").get("hooks") or {}):
        out.append(Item("hooks", ev, ("claude",), ".claude/settings.json"))
    if (r / "CLAUDE.md").is_file():
        out.append(Item("instructions", "CLAUDE.md", ("claude",), "CLAUDE.md"))
    return {"root": str(r), "items": [i.to_dict() for i in out]}

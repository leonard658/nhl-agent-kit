"""Project scope: what the repo you're working in gives each agent. Read-only, always.

    items = project.items(Path.cwd())

nak never writes a project's own config. Inside a repo (the nearest folder up from cwd
holding .git), these show next to your own setup, tagged [project]:

  skill         .claude/skills/<s>/SKILL.md (Claude Code), .agents/skills/<s>/SKILL.md
                (Codex, Antigravity)
  role          .claude/agents/*.md, .codex/agents/*.toml, .agents/agents/*.md
  mcp           .mcp.json mcpServers (Claude Code), .codex/config.toml [mcp_servers]
  hooks         .claude/settings.json hooks, .codex/hooks.json, .agents/hooks.json
  instructions  CLAUDE.md, AGENTS.md, GEMINI.md at the root
"""
from __future__ import annotations

import json
import tomllib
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
    out += _skills(r, ("codex", "antigravity"), ".agents/skills")
    out += _files(r, ".claude/agents", "*.md", "role", ("claude",))
    out += _files(r, ".codex/agents", "*.toml", "role", ("codex",))
    out += _files(r, ".agents/agents", "*.md", "role", ("antigravity",))
    for name in sorted(_json(r / ".mcp.json").get("mcpServers") or {}):
        out.append(Item("mcp", name, ("claude",), ".mcp.json"))
    cfg = r / ".codex" / "config.toml"
    if cfg.is_file():
        try:
            for name in sorted(tomllib.loads(cfg.read_text(encoding="utf-8")).get("mcp_servers") or {}):
                out.append(Item("mcp", name, ("codex",), ".codex/config.toml"))
        except tomllib.TOMLDecodeError:
            pass
    for ev in sorted(_json(r / ".claude" / "settings.json").get("hooks") or {}):
        out.append(Item("hooks", ev, ("claude",), ".claude/settings.json"))
    for ev in sorted(_json(r / ".codex" / "hooks.json").get("hooks") or {}):
        out.append(Item("hooks", ev, ("codex",), ".codex/hooks.json"))
    for name in sorted(_json(r / ".agents" / "hooks.json")):
        out.append(Item("hooks", name, ("antigravity",), ".agents/hooks.json"))
    for f, agents in (("CLAUDE.md", ("claude",)), ("AGENTS.md", ("codex", "antigravity")),
                      ("GEMINI.md", ("antigravity",))):
        if (r / f).is_file():
            out.append(Item("instructions", f, agents, f))
    return {"root": str(r), "items": [i.to_dict() for i in out]}

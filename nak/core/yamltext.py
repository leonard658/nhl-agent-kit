"""Small edits to hooks.yaml and mcp.yaml as text, so comments and layout survive.

PyYAML can read these files but not write them back with their comments, so nak edits
the text: it appends a new top-level entry, or sets one entry's `enabled` key. Every
edit is checked by parsing the result: only the intended entry may change, and the
caller's loader must accept it (else the file is put back). Entries written in flow
style (`name: {event: ...}`) can't be edited this way and are refused.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Callable

from nak.core.errors import CoreError


def _load(text: str) -> dict:
    import yaml
    data = yaml.safe_load(text) if text.strip() else {}
    return data or {}


def render_entry(name: str, mapping: dict, comment: str | None = None) -> str:
    """Block mappings (so set_enabled can edit them later), short lists inline: [a, b]."""
    import yaml

    class Dumper(yaml.SafeDumper):
        pass

    def flow_list(dumper, data):
        return dumper.represent_sequence("tag:yaml.org,2002:seq", data, flow_style=True)
    Dumper.add_representer(list, flow_list)
    body = yaml.dump({name: mapping}, Dumper=Dumper, sort_keys=False, default_flow_style=False,
                     allow_unicode=True, width=200)
    if comment:
        first, _, rest = body.partition("\n")
        body = f"{first:<31} # {comment}\n{rest}"
    return body


def append_entry(text: str, name: str, mapping: dict, comment: str | None = None) -> str:
    """text with a new top-level `name:` block at the end (one blank line before it)."""
    if name in _load(text):
        raise CoreError("exists", f"'{name}' is already listed")
    head = text.rstrip("\n")
    new = (head + "\n\n" if head else "") + render_entry(name, mapping, comment)
    got = _load(new)
    if got.get(name) != mapping or {k: v for k, v in got.items() if k != name} != _load(text):
        raise CoreError("yaml_edit", f"adding '{name}' would change other entries; nothing written")
    return new


def _block(lines: list[str], name: str) -> tuple[int, int]:
    """(first, end) line indexes of the top-level entry `name:`; end is exclusive and
    stops before trailing blank or comment lines."""
    start = None
    key = re.compile(rf"^{re.escape(name)}\s*:(.*)$")
    for i, line in enumerate(lines):
        m = key.match(line)
        if m:
            rest = m.group(1).split("#", 1)[0].strip()
            if rest:
                raise CoreError("yaml_layout", f"'{name}' is written on one line ({line.strip()}); "
                                               "edit it by hand or write it as a block")
            start = i
            break
    if start is None:
        raise CoreError("unknown_entry", f"no entry '{name}'")
    end = start + 1
    last = start
    while end < len(lines):
        line = lines[end]
        if line.strip() and not line[0].isspace() and not line.lstrip().startswith("#"):
            break
        if line.strip() and not line.lstrip().startswith("#"):
            last = end
        end += 1
    return start, last + 1


def set_enabled(text: str, name: str, on: bool) -> str:
    """text with entry `name` turned on or off. Off writes `enabled: false`; on removes
    an `enabled: false` line (true is the default) or sets an existing key to true."""
    before = _load(text)
    if name not in before:
        raise CoreError("unknown_entry", f"no entry '{name}'")
    if not isinstance(before[name], dict):
        raise CoreError("yaml_layout", f"'{name}' isn't a mapping")
    if bool(before[name].get("enabled", True)) == on:
        return text
    nl = "\r\n" if "\r\n" in text else "\n"
    lines = text.replace("\r\n", "\n").split("\n")
    start, end = _block(lines, name)
    key = re.compile(r"^(\s+)enabled\s*:\s*(true|false|yes|no|on|off)\b(.*)$", re.I)
    indents = [len(l) - len(l.lstrip()) for l in lines[start + 1:end] if l.strip() and not l.lstrip().startswith("#")]
    indent = min(indents) if indents else 2
    hit = next((i for i in range(start + 1, end) if key.match(lines[i])
                and len(key.match(lines[i]).group(1)) == indent), None)
    if hit is not None:
        m = key.match(lines[hit])
        comment = m.group(3)
        if on and not comment.strip():
            del lines[hit]
        else:
            lines[hit] = f"{m.group(1)}enabled: {'true' if on else 'false'}{comment}"
    elif on:
        raise CoreError("yaml_layout", f"'{name}' is off but nak can't find its enabled line; edit it by hand")
    else:
        lines.insert(end, " " * indent + "enabled: false")
    new = nl.join(lines)
    after = _load(new)
    want = dict(before[name])
    if on:
        want.pop("enabled", None)
        if "enabled" in after.get(name, {}):
            want["enabled"] = True
    else:
        want["enabled"] = False
    if after.get(name) != want or {k: v for k, v in after.items() if k != name} != \
            {k: v for k, v in before.items() if k != name}:
        raise CoreError("yaml_edit", f"turning '{name}' {'on' if on else 'off'} would change more than it; nothing written")
    return new


def write_checked(f: Path, new: str, check: Callable[[], list], extra: list[Path] = ()) -> None:
    """Write f, then run check() (returns the loader's error problems). On any error, put
    f back as it was and remove the extra files written for this change."""
    old = f.read_bytes() if f.is_file() else None
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(new, encoding="utf-8", newline="")
    try:
        errors = check()
    except BaseException:
        errors = None
    if errors is None or errors:
        if old is None:
            f.unlink(missing_ok=True)
        else:
            f.write_bytes(old)
        for x in extra:
            x.unlink(missing_ok=True)
        why = "; ".join(getattr(p, "message", str(p)) for p in errors or []) or "it didn't load"
        raise CoreError("yaml_edit", f"{f.name} wouldn't load after this change, so it was put back: {why}")

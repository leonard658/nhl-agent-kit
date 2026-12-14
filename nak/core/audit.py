"""Security checks on a skill folder (or any folder nak is about to merge).

    findings = audit.audit_folder(folder, expected_hash="sha256:...")

Each finding has a level:
  block    never applied: hidden Unicode, content not matching skills.lock
  confirm  shown, and nak add / update need a yes before going on: scripts, shell
           commands in the instructions, network calls, pipe-to-shell, base64 decoding,
           eval, writes outside the folder, hooks it ships, keys that would replace an
           agent's system prompt, symlinks
  info     worth knowing: binary or large files

The checks are text patterns, so they flag more than they prove; reading every
confirm finding is the point. Hidden Unicode is checked in file names too.
"""
from __future__ import annotations

import json
import os
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from nak.core import lock

LEVELS = ("block", "confirm", "info")
SCRIPT_EXT = {".sh", ".bash", ".zsh", ".py", ".js", ".mjs", ".cjs", ".ts", ".ps1", ".psm1", ".bat", ".cmd",
              ".rb", ".pl", ".php", ".lua"}
SHELL_LANGS = {"bash", "sh", "shell", "zsh", "console", "terminal", "powershell", "ps1", "pwsh", "cmd", "bat",
               "batch", "fish"}
LARGE = 1_000_000

# Invisible characters that can hide instructions from a reader but not from a model.
HIDDEN = [(0x200B, 0x200F), (0x202A, 0x202E), (0x2060, 0x2064), (0x2066, 0x2069), (0xFEFF, 0xFEFF),
          (0xE0000, 0xE007F)]
_HIDDEN_RE = re.compile("[" + "".join(f"\\U{a:08x}-\\U{b:08x}" for a, b in HIDDEN) + "]")

FETCH = r"(?:curl|wget|Invoke-WebRequest|Invoke-RestMethod|iwr|irm)"
PATTERNS = [
    # (code, regex, message); matched per line in scripts, shell blocks and the instructions
    ("pipe_to_shell", re.compile(rf"\b{FETCH}\b[^|\n]*\|\s*(?:sudo\s+)?(?:sh|bash|zsh|python\d?|iex|pwsh|powershell|node)\b", re.I),
     "downloads something and runs it"),
    ("network", re.compile(rf"\b{FETCH}\b|\bfetch\(|\brequests\.(?:get|post|put|delete)\b|\burllib\b|\bhttp\.client\b"
                           r"|\bsocket\.|\bnc\s+-|\bInvoke-WebRequest\b", re.I),
     "network call"),
    ("base64", re.compile(r"base64\s+(?:-d|--decode|-D)\b|\bb64decode\b|FromBase64String|\batob\(", re.I),
     "decodes base64"),
    ("eval", re.compile(r"\beval\b|\bexec\(|Invoke-Expression|\biex\b|\bsource\s+<\(", re.I),
     "evaluates text as code"),
    ("outside_write", re.compile(
        r"(?:>>?|\btee\b|\bcp\b|\bmv\b|\brm\b|\bmkdir\b|\btouch\b|\bchmod\b|\bln\b|\bSet-Content\b|\bOut-File\b"
        r"|\bRemove-Item\b|\bopen\([^)]*['\"]w)"
        r"[^\n]*?(?:~[/\\]|\$HOME\b|\$\{HOME\}|%USERPROFILE%|\$env:USERPROFILE|\$env:APPDATA|/etc/|/usr/|"
        r"[A-Za-z]:\\|\.\.[/\\])", re.I),
     "may write outside the skill's folder"),
    ("system_prompt", re.compile(r"--system-prompt\b|\boutputStyle\b|--output-style\b|"
                                 r"\bmodel_instructions_file\b|^\s*instructions\s*=", re.I),
     "would replace an agent's built-in system prompt"),
]
HOOK_FILES = {"hooks.json", "hooks.yaml", "hooks.yml"}


@dataclass(frozen=True)
class Finding:
    level: str
    code: str
    message: str
    file: str = ""          # relative to the audited folder
    line: int | None = None
    text: str = ""          # the offending line, hidden characters shown as <U+XXXX>

    def to_dict(self) -> dict:
        return {"level": self.level, "code": self.code, "message": self.message, "file": self.file,
                "line": self.line, "text": self.text}

    @property
    def where(self) -> str:
        return f"{self.file}:{self.line}" if self.line else self.file


def visible(s: str) -> str:
    return _HIDDEN_RE.sub(lambda m: f"<U+{ord(m.group()):04X}>", s)


def _hidden_names(s: str) -> list[str]:
    out = []
    for ch in dict.fromkeys(_HIDDEN_RE.findall(s)):
        out.append(f"U+{ord(ch):04X} {unicodedata.name(ch, 'unnamed')}")
    return out


def _read_text(p: Path) -> str | None:
    try:
        data = p.read_bytes()
    except OSError:
        return None
    if b"\0" in data[:8192]:
        return None
    return data.decode("utf-8", errors="replace")


def _is_script(p: Path, text: str | None) -> bool:
    if p.suffix.lower() in SCRIPT_EXT:
        return True
    if text is not None and text.startswith("#!"):
        return True
    return os.name != "nt" and os.access(p, os.X_OK) and p.is_file()


def _shell_blocks(text: str):
    """(line number, command line) for each line in a shell code block of a Markdown file,
    plus lines starting with `$ ` in an unlabelled block."""
    fence = None
    for n, line in enumerate(text.splitlines(), 1):
        m = re.match(r"^\s*(```+|~~~+)\s*([\w+-]*)", line)
        if m and fence is None:
            fence = (m.group(1), m.group(2).lower())
            continue
        if fence and line.strip().startswith(fence[0][:3]):
            fence = None
            continue
        if fence is None:
            continue
        s = line.strip()
        if not s or s.startswith("#") and fence[1] not in ("powershell", "ps1", "pwsh"):
            continue
        if fence[1] in SHELL_LANGS or (not fence[1] and s.startswith("$ ")):
            yield n, s


def audit_folder(folder: Path, expected_hash: str | None = None) -> list[Finding]:
    out: list[Finding] = []
    if expected_hash is not None:
        got = lock.content_hash(folder)
        if got != expected_hash:
            out.append(Finding("block", "hash_mismatch",
                               f"content doesn't match skills.lock (lock {expected_hash[:19]}…, folder {got[:19]}…): "
                               "something edited it; vendor/ is changed only by nak add / nak update"))

    for root, dirs, files in os.walk(folder):
        dirs.sort()
        for name in sorted(dirs + files):
            p = Path(root, name)
            rel = p.relative_to(folder).as_posix()
            hidden = _hidden_names(rel)
            if hidden:
                out.append(Finding("block", "hidden_unicode", f"hidden character in a file name: {', '.join(hidden)}",
                                   visible(rel)))
            if p.is_symlink():
                out.append(Finding("confirm", "symlink", f"symlink to {os.readlink(p)}", rel))
                continue
            if p.is_dir():
                continue
            out.extend(_audit_file(p, rel))
    order = {lvl: i for i, lvl in enumerate(LEVELS)}
    return sorted(out, key=lambda f: (order[f.level], f.file, f.line or 0, f.code))


def _audit_file(p: Path, rel: str) -> list[Finding]:
    out = []
    size = p.stat().st_size
    if size > LARGE:
        out.append(Finding("info", "large_file", f"{size // 1024} KB", rel))
    text = _read_text(p)
    if text is None:
        out.append(Finding("info", "binary_file", "binary file (not checked)", rel))
        return out
    lines = text.splitlines()
    for n, line in enumerate(lines, 1):
        hidden = _hidden_names(line[1:] if n == 1 and line.startswith("\ufeff") else line)
        if hidden:
            out.append(Finding("block", "hidden_unicode", f"hidden character: {', '.join(hidden)}", rel, n,
                               visible(line.strip())[:200]))

    script = _is_script(p, text)
    if script:
        first = lines[0] if lines else ""
        how = f", {first[2:].strip()}" if first.startswith("#!") else ""
        out.append(Finding("confirm", "script", f"script ({len(lines)} lines{how}); read it before enabling", rel))
    if p.name in HOOK_FILES or (p.name == "settings.json" and '"hooks"' in text) or ".claude-plugin" in rel:
        out.append(Finding("confirm", "hooks", "ships hooks or plugin config; nak never enables these by itself", rel))
        for cmd in _hook_commands(p, text):
            out.append(Finding("confirm", "hook_command", "hook command", rel, None, cmd[:300]))

    if p.suffix.lower() in (".md", ".markdown"):
        for n, cmd in _shell_blocks(text):
            out.append(Finding("confirm", "shell_command", "shell command in the instructions", rel, n, cmd[:200]))
    # Risky patterns: everywhere in scripts and config; in Markdown, on every line (prose
    # can tell an agent to run something just as well as a code block can).
    for n, line in enumerate(lines, 1):
        for code, rx, msg in PATTERNS:
            if rx.search(line):
                out.append(Finding("confirm", code, msg, rel, n, visible(line.strip())[:200]))
    return out


def _hook_commands(p: Path, text: str) -> list[str]:
    """Every "command" value in a hooks file, at any depth."""
    try:
        if p.suffix in (".yaml", ".yml"):
            import yaml
            data = yaml.safe_load(text)
        else:
            data = json.loads(text)
    except Exception:
        return []
    found = []

    def walk(x):
        if isinstance(x, dict):
            for k, v in x.items():
                if k in ("command", "script") and isinstance(v, str):
                    found.append(v)
                else:
                    walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(data)
    return found


def summary(findings: list[Finding]) -> dict:
    return {lvl: sum(1 for f in findings if f.level == lvl) for lvl in LEVELS}

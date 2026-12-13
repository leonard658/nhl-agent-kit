"""Where home and the repo are. Every path nak touches goes through here.

NAK_HOME replaces ~ everywhere, so tests and dry runs never touch the real
~/.claude, ~/.codex or ~/.gemini. NAK_REPO points at a different repo checkout.
"""
import os
from pathlib import Path


def home() -> Path:
    override = os.environ.get("NAK_HOME")
    return Path(override).resolve() if override else Path.home()


def expand(path: str) -> Path:
    """Expand a targets.toml path: a leading ~ means home() (honours NAK_HOME)."""
    if path == "~":
        return home()
    if path.startswith("~/"):
        return home() / path[2:]
    return Path(path)


def repo_root() -> Path:
    override = os.environ.get("NAK_REPO")
    if override:
        return Path(override).resolve()
    return Path(__file__).resolve().parents[2]   # nak/core/paths.py -> repo

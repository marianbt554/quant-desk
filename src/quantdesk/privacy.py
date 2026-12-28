"""Keeps personal data out of this public repository."""

from __future__ import annotations

from pathlib import Path


def inside_desk_checkout(path: Path) -> bool:
    """True if `path` is in a copy of this public repository, where a file of real
    holdings could be committed by mistake. Symlinks and `..` are resolved first."""
    return any((d / "src" / "quantdesk" / "cli.py").is_file() for d in path.resolve().parents)

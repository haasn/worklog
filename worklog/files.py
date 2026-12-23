"""Helpers for finding and durably writing local files."""

import os
import tempfile
from pathlib import Path


def xdg(name: str, default: str) -> Path:
    base = Path(os.environ.get(name, ''))
    return base if base.is_absolute() else Path.home() / default


def sync_dir(path: Path) -> None:
    fd = os.open(path, os.O_DIRECTORY | os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def replace_file(path: Path, content: bytes) -> None:
    """Replace a file atomically. Only its owner can read the new one."""
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        try:
            tmp.write(content)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(tmp.name, path)
            sync_dir(path.parent)
        finally:
            Path(tmp.name).unlink(missing_ok=True)

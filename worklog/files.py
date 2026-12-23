"""Helpers for finding and durably writing local files."""

import os
import tempfile
from functools import cache
from pathlib import Path


def xdg(name: str, default: str) -> Path:
    base = Path(os.environ.get(name, ''))
    return base if base.is_absolute() else Path.home() / default


@cache
def _in_worktree() -> bool:
    """Whether this code is in a linked Git worktree, so probably under development."""
    root = Path(__file__).resolve().parent.parent
    try:
        # A directory in the main worktree. Unlike a worktree, a submodule has no `commondir`.
        kind, _, target = (root / '.git').read_text().strip().partition(': ')
    except OSError:
        return False
    return kind == 'gitdir' and (root / target / 'commondir').is_file()


def check_writable(path: Path) -> None:
    """Protect real data from code in a worktree, which may only write below $WORKLOG_WRITABLE.

    This compares the actual locations, as a copy of the data can contain links to the original.
    """
    if not _in_worktree():
        return
    allowed = Path(os.environ.get('WORKLOG_WRITABLE', ''))
    if not allowed.is_absolute() or not path.resolve().is_relative_to(allowed.resolve()):
        raise ValueError(f'refusing to write to {path.resolve()} from a Git worktree; '
                         'set WORKLOG_WRITABLE to a directory which it may change')


def sync_dir(path: Path) -> None:
    fd = os.open(path, os.O_DIRECTORY | os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def replace_file(path: Path, content: bytes) -> None:
    """Replace a file atomically. Only its owner can read the new one."""
    check_writable(path)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        try:
            tmp.write(content)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(tmp.name, path)
            sync_dir(path.parent)
        finally:
            Path(tmp.name).unlink(missing_ok=True)

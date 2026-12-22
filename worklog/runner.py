import fcntl
import json
import os
import tempfile
from collections import Counter
from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path

from .config import SOURCES, Config
from .credentials import tokens_for
from .importers.forge import PublicForge
from .journal import Journal, sync_dir


def now() -> str:
    return datetime.now(UTC).isoformat(timespec='seconds')


@contextmanager
def locked(root: Path):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (root / 'import.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def read_state(path: Path) -> dict:
    try:
        state = json.loads(path.read_bytes())
    except FileNotFoundError:
        return {}
    if not isinstance(state, dict) or not isinstance(state.get('cursor', {}), dict):
        raise ValueError(f'invalid checkpoint: {path}')
    return state


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(mode=0o700, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        try:
            tmp.write(json.dumps(state, allow_nan=False).encode() + b'\n')
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(tmp.name, path)
            sync_dir(path.parent)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def run(config: Config, name: str, journal: Journal, *, rescan: bool = False,
        automatic: bool = False) -> Counter | None:
    """Poll under the caller's lock, or return None if an automatic poll is not due."""
    path = config.root / 'state' / f'{name}.json'
    state = read_state(path)
    interval = config.intervals.get(name)
    if interval is not None:
        attempt = now()
        if automatic and 'attempt' in state:
            elapsed = datetime.fromisoformat(attempt) - datetime.fromisoformat(state['attempt'])
            if elapsed.total_seconds() < interval:
                return None
        if not journal.dry_run:
            state['attempt'] = attempt
            save_state(path, state)
    counts = Counter()
    try:
        options = config.options.get(name, {})
        if issubclass(SOURCES[name], PublicForge) and 'username' not in options:
            raise ValueError(f'set username in [importers.{name}] first')
        importer = SOURCES[name](**options)
        if isinstance(importer, PublicForge):
            importer.use_tokens(tokens_for(name))
        revision = getattr(importer, 'revision', 1)
        # Replay everything once to add what an older version did not record.
        rescan = rescan or state.get('revision', 1) != revision
        # An importer may mutate its cursor while preparing the next batch.
        cursor = None if rescan else deepcopy(state.get('cursor'))
        for batch in importer.poll(config.machine, cursor):
            if not isinstance(batch.cursor, dict):
                raise ValueError('expected a cursor object')
            checkpoint = json.loads(json.dumps(batch.cursor, allow_nan=False))
            counts.update(journal.append(batch.events))
            if not journal.dry_run:
                updated = dict(state, cursor=checkpoint, revision=revision, checkpoint=now())
                save_state(path, updated)
                state = updated
    except Exception as exc:
        if not journal.dry_run:
            save_state(path, dict(state, error=type(exc).__name__, failed=now()))
        raise
    if not journal.dry_run:
        state.pop('error', None)
        state.pop('failed', None)
        save_state(path, dict(state, revision=revision, success=now()))
    return counts

"""Read modern fish history without executing it."""

import os
import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from io import BytesIO
from pathlib import Path

from ..model import Event
from . import Batch, Cursor
from .text import redact

# Only these words are part of an ID, as when nothing else was recorded.
# Changing them would import the history again under new IDs.
PROGRAMS = frozenset('''
    bash cargo cat cd clang cmake cp curl diff dnf docker echo emacs fd find fish
    gcc gh git go grep hg less ls make man meson mkdir mv ninja node npm nvim
    patch pip podman popd pushd pwd pytest python python3 rg rm rsync rustc sh
    ssh sudo systemctl tar tmux vi vim wget yarn zed zsh
'''.split())


METADATA = (b'  added_when:', b'  paths:', b'    - ')

# Importing another shell's history stamps it with the import time, hundreds
# of commands per second. Interactive use never comes close.
BULK = 20


def history_path() -> Path:
    base = Path(os.environ.get('XDG_DATA_HOME', ''))
    if not base.is_absolute():
        base = Path.home() / '.local/share'
    return base / 'fish/fish_history'


def entries(stream: BytesIO) -> Iterator[tuple[int, str]]:
    """Yield the time and text of each command."""
    # Fish escapes newlines in the command itself. Only the following `when`
    # line is required; optional metadata can arrive later.
    for line in stream:
        if not line.endswith(b'\n'):
            return
        if line.startswith(METADATA) or not line.strip():
            continue
        start = stream.tell() - len(line)
        if not line.startswith(b'- cmd: '):
            raise ValueError(f'invalid fish history entry at byte {start}')
        when = stream.readline()
        if not when.endswith(b'\n'):
            return
        if not when.startswith(b'  when: ') or not when[8:-1].isdigit():
            raise ValueError(f'invalid fish history timestamp at byte {start}')
        yield int(when[8:-1]), line[7:-1].decode('utf-8', 'replace')


def unescape(command: str) -> str:
    return re.sub(r'\\([\\n])', lambda match: '\n' if match[1] == 'n' else '\\', command)


@dataclass
class Fish:
    revision = 2

    path: str | None = None

    def poll(self, machine: str, cursor: Cursor | None) -> Iterator[Batch]:
        path = Path(self.path).expanduser() if self.path else history_path()
        snapshot = path.read_bytes()
        offset = 0
        digest = sha256()
        if cursor:
            end = cursor['offset']
            prefix = sha256(snapshot[:end])
            if end <= len(snapshot) and prefix.hexdigest() == cursor['digest']:
                offset = end
                digest = prefix
        if offset == len(snapshot):
            return
        if offset and all(line.startswith(METADATA) for line in snapshot[offset:].splitlines()):
            return

        # Fish can compact, reorder or merge histories from concurrent shells.
        # Rebuild tie counts on changed snapshots, but emit only the new suffix
        # unless the checkpointed prefix changed. Never hash arguments into IDs.
        totals = Counter(seconds for seconds, _ in entries(BytesIO(snapshot)))
        counts = Counter()
        stream = BytesIO(snapshot)
        events = []
        checkpoint = offset
        for seconds, command in entries(stream):
            words = command.split(None, 1)
            program = words[0] if words and words[0] in PROGRAMS else ''
            key = (seconds, program)
            counts[key] += 1
            end = stream.tell()
            if end <= offset:
                continue
            digest.update(snapshot[offset:end])
            offset = end
            if seconds == 0:  # Fish uses zero for unknown command times.
                continue
            if totals[seconds] > BULK:
                continue
            ts = datetime.fromtimestamp(seconds, UTC).isoformat()
            event = Event(v=1, machine=machine, source='fish', type='shell.command', ts=ts,
                          id=f'{machine}:{seconds}:{program}:{counts[key]}')
            if words := redact(unescape(command)).split(None, 1):
                event['data'] = dict(zip(('program', 'args'), words))
            events.append(event)
            if len(events) == 512:
                yield Batch(events, {'offset': offset, 'digest': digest.hexdigest()})
                checkpoint = offset
                events = []
        if offset > checkpoint:
            yield Batch(events, {'offset': offset, 'digest': digest.hexdigest()})

"""Import file-backed HEAD reflogs, one per Git worktree."""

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


def common_dir(repo: Path) -> Path:
    git = repo / '.git'
    if git.is_file():
        prefix, _, target = git.read_bytes().rstrip(b'\r\n').partition(b': ')
        if prefix != b'gitdir' or not target:
            raise ValueError(f'invalid gitfile in {repo}')
        git = repo / os.fsdecode(target)
        common = git / 'commondir'
        if common.is_file():
            git = git / os.fsdecode(common.read_bytes().rstrip(b'\r\n'))
    return git.resolve(strict=True)


def reflogs(root: Path) -> Iterator[tuple[str, Path]]:
    repos = [root] if (root / '.git').exists() else sorted(
        child for child in root.iterdir() if (child / '.git').exists())
    if not repos:
        raise ValueError(f'no Git repositories found in {root}')
    for git in sorted({common_dir(repo) for repo in repos}):
        if (git / 'reftable').is_dir():
            raise ValueError(f'reftable reflogs not supported: {git}')
        project = git.parent.name if git.name == '.git' else git.name
        for path in [git / 'logs/HEAD', *sorted(git.glob('worktrees/*/logs/HEAD'))]:
            if path.is_file():
                yield project, path


HEADER = re.compile(rb'([0-9a-f]{40}|[0-9a-f]{64}) ([0-9a-f]{40}|[0-9a-f]{64}) (.*) (\d+) [+-]\d{4}')
ACTIONS = re.compile(rb'(commit|checkout|rebase|reset|clone|pull|merge|cherry-pick|revert|am|bisect|branch|fetch)(?=[: (]|$)')


def action(message: bytes) -> str:
    if message.startswith(b'commit (amend):'):
        return 'amend'
    if message.startswith(b'rebase ('):
        for phase in ('start', 'finish', 'abort'):
            if message.startswith(f'rebase ({phase}):'.encode()):
                return f'rebase.{phase}'
        return 'rebase.step'
    match = ACTIONS.match(message)
    return match[1].decode() if match else 'update'


def mine(author: bytes, identities: frozenset[str] | None) -> bool:
    if identities is None:
        return True
    text = author.decode('utf-8', 'replace')
    email = text.rpartition('<')[2].rpartition('>')[0]
    return text in identities or email in identities


def changes(path: Path, machine: str, project: str, key: str, position: dict | None,
            identities: frozenset[str] | None = None):
    snapshot = path.read_bytes()
    offset = position['offset'] if position else 0
    digest = sha256(snapshot[:offset])
    if position and (offset > len(snapshot) or digest.hexdigest() != position['digest']):
        # Expiration and history edits can rewrite even the beginning of a log.
        offset = 0
        digest = sha256()
    if offset == len(snapshot):
        return

    # Rebuild occurrence numbers for identical transitions in the same second.
    counts = Counter()
    stream = BytesIO(snapshot)
    for line in stream:
        if not line.endswith(b'\n'):
            break
        header, _, message = line[:-1].partition(b'\t')
        match = HEADER.fullmatch(header)
        if not match:
            raise ValueError(f'invalid HEAD reflog at byte {stream.tell() - len(line)}')
        old, new, author, seconds = match.groups()
        kind = action(message)
        identity = sha256(b' '.join((old, new, seconds, kind.encode()))).hexdigest()
        counts[identity] += 1
        if stream.tell() <= offset:
            continue
        digest.update(line)
        position = {'offset': stream.tell(), 'digest': digest.hexdigest()}
        # Converted or copied repositories can carry other people's history.
        if not mine(author, identities):
            yield None, position
            continue
        ts = datetime.fromtimestamp(int(seconds), UTC)
        event = Event(v=1, machine=machine, source='git', type=f'git.{kind}',
                      id=f'{machine}:{key}:{identity}:{counts[identity]}',
                      ts=ts.isoformat(), project=project)
        yield event, position


@dataclass
class Git:
    path: str | None = None
    # Reflog identities to keep, as `Name <email>` or a bare email; None keeps all.
    identities: list[str] | None = None

    def __post_init__(self):
        if self.identities is not None and (
                not isinstance(self.identities, list)
                or not all(isinstance(i, str) and i.strip() for i in self.identities)):
            raise ValueError('git identities must be a list of names or emails')

    def poll(self, machine: str, cursor: Cursor | None) -> Iterator[Batch]:
        root = Path(self.path or '~/dev').expanduser()
        positions = dict(cursor or {})
        identities = None if self.identities is None else frozenset(self.identities)
        events = []
        pending = False
        for project, path in reflogs(root):
            key = sha256(os.fsencode(path)).hexdigest()
            for event, position in changes(path, machine, project, key, positions.get(key), identities):
                if event is not None:
                    events.append(event)
                positions[key] = position
                pending = True
                if len(events) == 512:
                    yield Batch(events, positions.copy())
                    events = []
                    pending = False
        if pending:
            yield Batch(events, positions)

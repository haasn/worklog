"""Import file-backed HEAD reflogs, one per Git worktree, and the commits of their author."""

import os
import re
import subprocess
from collections import Counter
from collections.abc import Container, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from io import BytesIO
from pathlib import Path

from ..model import TRUNKS, Event
from . import Batch, Cursor, FileSource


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


def repositories(root: Path) -> Iterator[tuple[str, Path]]:
    repos = [root] if (root / '.git').exists() else sorted(
        child for child in root.iterdir() if (child / '.git').exists())
    if not repos:
        raise ValueError(f'no Git repositories found in {root}')
    for git in sorted({common_dir(repo) for repo in repos}):
        if (git / 'reftable').is_dir():
            raise ValueError(f'reftable reflogs not supported: {git}')
        yield git.parent.name if git.name == '.git' else git.name, git


def reflogs(git: Path) -> Iterator[Path]:
    return (path for path in [git / 'logs/HEAD', *sorted(git.glob('worktrees/*/logs/HEAD'))] if path.is_file())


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


FROM = re.compile(rb'checkout: moving from (\S+) to ')
RETURNING = re.compile(rb'\((?:finish|abort)\): returning to refs/heads/(\S+)$')
DETACHED = re.compile(rb'[0-9a-f]{40}|[0-9a-f]{64}')


def current_branch(git: Path) -> tuple[bytes | None, bool]:
    """Return the branch of a worktree and whether it is being rebased."""
    prefix = b'refs/heads/'
    for name in ('rebase-merge/head-name', 'rebase-apply/head-name'):
        try:
            head = (git / name).read_bytes().strip()
        except (FileNotFoundError, NotADirectoryError):
            continue
        return head.removeprefix(prefix) if head.startswith(prefix) else None, True
    try:
        head = (git / 'HEAD').read_bytes().strip()
    except FileNotFoundError:
        return None, False
    prefix = b'ref: ' + prefix
    return head.removeprefix(prefix) if head.startswith(prefix) else None, False


def branches(messages: list[bytes], branch: bytes | None, rebasing: bool) -> list[str | None]:
    """Find the branch of each reflog entry from the current one.

    A checkout only reliably names the branch it left; its target can also be
    a tag or commit. So go backwards. A rebase detaches HEAD but belongs to the
    branch it returns to.
    """
    result = []
    for message in reversed(messages):
        if match := RETURNING.search(message):
            branch, rebasing = match[1], True
        result.append(branch.decode('utf-8', 'replace') if branch else None)
        if b'(start): ' in message:
            rebasing = False
        elif not rebasing and (match := FROM.match(message)):
            branch = None if DETACHED.fullmatch(match[1]) else match[1]
    return result[::-1]


# These create a commit, rather than move to one.
COMMITS = {'git.commit', 'git.amend', 'git.cherry-pick', 'git.revert', 'git.am', 'git.merge', 'git.rebase.step'}
COMPONENT = re.compile(r'(?:(?:fixup|squash|amend)! )*([^:]{1,60}): ')
TRAILERS = ('fixes', 'closes', 'see-also')
# Other details, which would have the same name.
RESERVED = {'subject', 'component', 'files', 'worktree'}
MAX_FILES = 64
FORMAT = '%x01%H%x02%s%x02%(trailers:only,unfold)'
# Refs can be updated long after their commits were made, such as by a fetch.
OVERLAP = timedelta(days=60)


def run_git(git: Path, *args: str, stdin: Iterable[str] = (), timeout: float | None = None) -> str:
    # Ignore any repository chosen by the caller, as in a hook.
    env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
    # Do not download objects missing from a partial clone.
    try:
        result = subprocess.run(['git', f'--git-dir={git}', *args], input='\n'.join([*stdin, '']).encode(),
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                env=env | {'GIT_NO_LAZY_FETCH': '1'}, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise ValueError(f'git {args[0]} took too long in {git}') from None
    if result.returncode:
        raise ValueError(f'git {args[0]} failed in {git}')
    return result.stdout.decode('utf-8', 'replace')


def parse_message(subject: str, trailers: str, wanted: Container[str]) -> dict[str, object]:
    details: dict[str, object] = {'subject': subject} if subject else {}
    if match := COMPONENT.match(subject):
        details['component'] = [part.strip() for part in match[1].split(',') if part.strip()]
    for line in trailers.splitlines():
        key, _, value = line.partition(':')
        if key.lower() in wanted and value.strip():
            details.setdefault(key.lower(), []).append(value.strip())
    return details


def describe(git: Path, commits: Iterable[str], wanted: Container[str]) -> dict[str, dict[str, object]]:
    """Read the subject, trailers and changed files of commits which still exist."""
    checked = run_git(git, 'cat-file', '--batch-check', stdin=dict.fromkeys(commits))
    present = [line.split()[0] for line in checked.splitlines() if line.split()[1] == 'commit']
    if not present:
        return {}
    log = run_git(git, 'log', '--no-walk=unsorted', '--stdin', '-z', '--name-only', '--no-renames', '--diff-merges=off',
                  '--no-show-signature', '--no-notes', '--no-color', '--encoding=UTF-8', f'--format={FORMAT}',
                  stdin=present)
    result = {}
    for record in re.split(r'\x01(?=[0-9a-f]{40,64}\x02)', log)[1:]:
        commit, subject, rest = record.split('\x02', 2)
        trailers, _, files = rest.partition('\0')
        details = parse_message(subject, trailers, wanted)
        if names := [name for name in files.removeprefix('\n').split('\0') if name]:
            details['files'] = names[:MAX_FILES]
        result[commit] = details
    return result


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

    git = path.parent.parent
    messages = [line.rstrip(b'\n').partition(b'\t')[2] for line in BytesIO(snapshot)]
    labels = branches(messages, *current_branch(git))
    # Rebuild occurrence numbers for identical transitions in the same second.
    counts = Counter()
    stream = BytesIO(snapshot)
    for line, branch in zip(stream, labels):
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
            yield None, position, None
            continue
        ts = datetime.fromtimestamp(int(seconds), UTC)
        event = Event(v=1, machine=machine, source='git', type=f'git.{kind}',
                      id=f'{machine}:{key}:{identity}:{counts[identity]}',
                      ts=ts.isoformat(), project=project)
        if branch:
            event['branch'] = branch
        if git.parent.name == 'worktrees':
            event['data'] = {'worktree': git.name}
        yield event, position, new.decode() if event['type'] in COMMITS else None


def unmerged(git: Path, identities: frozenset[str]) -> dict[str, str]:
    """Find a local branch for the author dates of commits without a copy in any trunk.

    Of several, it is the one with the fewest such commits, so the lowest in a stack.
    Once that is merged, only branches on top of it or backups may still have a copy.
    """
    # A pattern without wildcards would only match what is below it.
    trunks = [f'{name[:-1]}[{name[-1]}]' for name in sorted(TRUNKS)]
    refs = [option for name in trunks for option in (f'--branches={name}', f'--remotes=*/{name}')]
    merged = set(run_git(git, 'log', '--no-show-signature', '--format=%at', '--fixed-strings',
                         *(f'--author={identity}' for identity in sorted(identities)), *refs).split())
    log = run_git(git, 'log', '--no-show-signature', '--format=%H %at %P', '--branches', '--not', *refs)
    commits = {commit: (seconds, parents) for commit, seconds, *parents in map(str.split, log.splitlines())}
    found = []
    for line in run_git(git, 'for-each-ref', '--format=%(objectname) %(refname:lstrip=2)', 'refs/heads').splitlines():
        tip, name = line.split(' ', 1)
        pending, seen = [tip], set()
        while pending:
            commit = pending.pop()
            if commit in commits and commit not in seen:
                seen.add(commit)
                pending += commits[commit][1]
        found.append((len(seen), len(name), name, seen))
    result: dict[str, str] = {}
    for *_, name, seen in sorted(found, key=lambda branch: branch[:3]):
        for commit in seen:
            if (seconds := commits[commit][0]) not in merged:
                result.setdefault(seconds, name)
    return result


def authored(git: Path, machine: str, project: str, identities: frozenset[str],
             wanted: Container[str], since: datetime | None) -> list[Event]:
    """List the commits in any ref by their author date, which outlives reflogs and rebases."""
    branches = unmerged(git, identities)
    log = run_git(git, 'log', '--exclude=refs/stash', '--all', '-z', '--fixed-strings',
                  *(f'--author={identity}' for identity in sorted(identities)),
                  *([f'--since={since.isoformat()}'] if since else []), '--no-show-signature', '--no-notes',
                  '--no-color', '--encoding=UTF-8', '--format=%at%x02%an <%ae>%x02%s%x02%(trailers:only,unfold)')
    result: dict[str, Event] = {}
    for record in filter(None, log.split('\0')):
        seconds, author, subject, trailers = record.split('\x02', 3)
        if not mine(author.encode(), identities):
            continue
        # The same for all copies of a commit, on any machine. The newest one comes first.
        event = Event(v=1, machine=machine, source='git', type='git.authored', id=f'authored:{project}:{seconds}',
                      ts=datetime.fromtimestamp(int(seconds), UTC).isoformat(), project=project)
        details = parse_message(subject, trailers, wanted)
        if data := details | result.get(event['id'], {}).get('data', {}):
            event['data'] = data
        if seconds in branches:
            event['branch'] = branches[seconds]
        result[event['id']] = event
    return list(result.values())


@dataclass
class Git(FileSource):
    revision = 5
    # Reflog identities to keep, as `Name <email>` or a bare email; None keeps all.
    identities: list[str] | None = None
    trailers: list[str] = field(default_factory=lambda: list(TRAILERS))

    def __post_init__(self):
        super().__post_init__()
        if self.path is None:
            raise ValueError('set the directory of your repositories with worklog config git path=PATH')
        if self.identities is not None and (
                not isinstance(self.identities, list)
                or not all(isinstance(i, str) and i.strip() for i in self.identities)):
            raise ValueError('git identities must be a list of names or emails')
        if (not isinstance(self.trailers, list)
                or not all(isinstance(i, str) and re.fullmatch(r'[A-Za-z0-9-]+', i) for i in self.trailers)
                or RESERVED & {i.lower() for i in self.trailers}):
            raise ValueError('git trailers must be a list of names, such as see-also')

    def poll(self, machine: str, cursor: Cursor | None) -> Iterator[Batch]:
        root = Path(self.path).expanduser()
        positions = dict(cursor or {})
        identities = None if self.identities is None else frozenset(self.identities)
        trailers = {name.lower() for name in self.trailers}
        events = []
        pending = False
        repos = list(repositories(root))
        for project, path in ((project, path) for project, git in repos for path in reflogs(git)):
            key = sha256(os.fsencode(path)).hexdigest()
            found = list(changes(path, machine, project, key, positions.get(key), identities))
            commits = [commit for _, _, commit in found if commit is not None]
            details = describe(path.parent.parent, commits, trailers) if commits else {}
            for event, position, commit in found:
                if commit in details:
                    event['data'] = event.get('data', {}) | details[commit]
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
        if identities:
            yield from self.poll_authored(repos, machine, positions, identities, trailers)

    def poll_authored(self, repos: Iterable[tuple[str, Path]], machine: str, positions: dict,
                      identities: frozenset[str], trailers: set[str]) -> Iterator[Batch]:
        for project, git in repos:
            key = 'refs:' + sha256(os.fsencode(git)).hexdigest()
            started = datetime.now(UTC)
            refs = run_git(git, 'for-each-ref', '--format=%(objectname) %(refname)')
            digest = sha256(refs.encode()).hexdigest()
            previous = positions.get(key)
            if not refs or previous and previous['digest'] == digest:
                continue
            since = datetime.fromisoformat(previous['scanned']) - OVERLAP if previous else None
            events = authored(git, machine, project, identities, trailers, since)
            for start in range(0, len(events), 512):
                yield Batch(events[start:start + 512], positions.copy())
            positions[key] = {'digest': digest, 'scanned': started.isoformat()}
            yield Batch([], positions.copy())

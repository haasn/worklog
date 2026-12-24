"""Look up a commit in the local repositories, to explain a hash. Reports never match these details."""

import re
from pathlib import Path

from .config import load_config, sources, split_options
from .importers.git import Git, parse_message, repositories, run_git

_TIMEOUT = 5
_MAX_BRANCHES = 5


def _branches(git: Path, commit: str) -> dict[str, object]:
    """List the local branches at a commit, or else some which contain it."""
    for option in ('--points-at', '--contains'):
        found = run_git(git, 'for-each-ref', f'{option}={commit}', '--sort=-committerdate', f'--count={_MAX_BRANCHES}',
                        '--format=%(refname:lstrip=2)', 'refs/heads', timeout=_TIMEOUT).splitlines()
        if found:
            return {'branches': found, 'tip': option == '--points-at'}
    return {'branches': [], 'tip': False}


def find_commit(name: str, project: str = '') -> dict:
    """Describe a commit by its full or short hash in every repository which has it, that of the project first."""
    if not re.fullmatch(r'[0-9a-f]{7,64}', name):
        raise ValueError('expected the hash of a commit')
    options = sources(load_config()).get('git')
    if options is None:
        return {'commits': []}
    settings = Git(**split_options('git', options)[2])
    wanted = {trailer.lower() for trailer in settings.trailers}
    result = []
    for repository, git in repositories(Path(settings.path).expanduser()):
        commit, _, kind = run_git(git, 'cat-file', '--batch-check=%(objectname) %(objecttype)', stdin=[name],
                                  timeout=_TIMEOUT).strip().partition(' ')
        if kind != 'commit' or not commit.startswith(name):
            continue  # Not found, ambiguous or a branch of this name.
        subject, date, trailers = run_git(git, 'log', '-1', '--no-show-signature', '--no-notes', '--no-color', '--encoding=UTF-8',
                                          '--format=%s%x02%aI%x02%(trailers:only,unfold)', commit, timeout=_TIMEOUT).split('\x02', 2)
        details = parse_message(subject, trailers, wanted)
        result.append({'project': repository, 'hash': commit, 'subject': subject, 'date': date,
                       'trailers': {key: value for key, value in details.items() if key in wanted}, **_branches(git, commit)})
    return {'commits': sorted(result, key=lambda found: found['project'] != project)}

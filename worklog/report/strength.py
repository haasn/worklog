"""Judge how much an entry says about what a session was about. This is only for display, and does not affect any time."""

from ..model import TRUNKS
from .matching import DIRECTORIES, Entry, Owners, is_routine
from .patterns import EXCLUDED, TITLE
from .sessions import is_visit

STRONG, WEAK, CIRCUMSTANTIAL, NOISE = 'strong', 'weak', 'circumstantial', 'noise'

_FORGE = ('comment', 'review', 'pull_request', 'issue')
_BOUNDARIES = {'git.rebase.start', 'git.rebase.finish', 'git.rebase.abort'}
# These only lead to something else, which is recorded by itself if it matters.
_NAVIGATION = frozenset('bash cd clear claude exit fish history la ll ls man pi popd pushd pwd sh which zed zsh'.split())


def strength(entry: Entry, owners: Owners, overridden: bool = False) -> str:
    result = _strength(entry, owners)
    return WEAK if overridden and result in (CIRCUMSTANTIAL, NOISE) else result


def _strength(entry: Entry, owners: Owners) -> str:
    event, shown = entry.event, dict(entry.attributes)
    kind, data = event['type'], event.get('data', {})
    matched = bool(owners.projects or owners.tasks)
    if kind.split('.')[0] in _FORGE:
        return STRONG
    if kind.startswith('git.'):
        if 'data.subject' in shown:
            return STRONG
        return WEAK if event.get('branch', 'main') not in TRUNKS and kind not in _BOUNDARIES else NOISE
    if kind.startswith('agent.'):
        if is_routine(event):
            return NOISE
        if 'data.text' in shown:
            return STRONG
    elif kind == 'shell.command':
        program = data.get('program')
        # The reflog has what Git changed.
        if 'args' not in data or program in _NAVIGATION or program == 'git' and not matched:
            return NOISE
    elif kind == 'editor.command':
        if len(str(data.get('command', '')).split()) < 2:
            return NOISE
    elif kind == 'window.focus':
        # The full title is only shown for projects.
        titled = bool(owners.projects - {EXCLUDED}) and TITLE in dict(entry.hidden)
        if not titled and 'data.title_matches' not in shown and (
                data.get('program') in _NAVIGATION or not shown.keys() & {'data.file', *DIRECTORIES}):
            return NOISE
    return WEAK if matched and (kind != 'web.visit' or is_visit(event)) else CIRCUMSTANTIAL

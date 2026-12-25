"""Route loopback requests to the workspace."""

from ..commits import find_commit
from ..report.workspace import Workspace

_workspace = Workspace()


def _read(name: str, query: dict[str, str]) -> dict | None:
    if name == 'report':
        return _workspace.report(query)
    arguments = {'session': {'id'}, 'fields': set(), 'suggestions': set(), 'pending': set(),
                 'branches': {'projects', 'regex', 'task'}, 'commit': {'hash', 'project'},
                 'values': {'field', 'search', 'projects', 'regex'}}
    if name not in arguments:
        return None
    if not query.keys() <= arguments[name]:
        raise ValueError('invalid query parameters')
    if name == 'session':
        return _workspace.session(query.get('id', ''), titles=True, keep=True)
    if name == 'fields':
        return _workspace.fields()
    if name == 'pending':
        return _workspace.pending()
    if name == 'suggestions':
        return _workspace.suggestions()
    if name == 'branches':
        return _workspace.branches(query.get('projects', ''), query.get('regex', ''), query.get('task', ''))
    if name == 'commit':
        return find_commit(query.get('hash', ''), query.get('project', ''))
    return _workspace.values(query.get('field', ''), query.get('search', ''), query.get('projects', ''),
                             query.get('regex', ''))


def dispatch(method: str, path: str, query: dict[str, str], body: dict) -> dict:
    try:
        name = path.removeprefix('/api/')
        if method in ('GET', 'HEAD') and (result := _read(name, query)) is not None:
            return result
        if method == 'POST' and name == 'match':
            return _workspace.match(body)
        if method == 'POST' and name == 'evidence':
            return _workspace.evidence(body, keep=True)
        if method == 'POST' and name.startswith('edit/'):
            return _workspace.change(name.removeprefix('edit/'), body, query)
        raise ValueError('unknown report endpoint')
    except OverflowError:
        raise ValueError('report date or duration is out of range') from None
    except OSError as exc:
        raise ValueError(f'could not access report data: {exc}') from exc

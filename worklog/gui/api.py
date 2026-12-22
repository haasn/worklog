"""Route loopback requests to the shared reporting service."""

from ..report.service import ReportService
from ..report.workspace import Workspace

_service = ReportService()
_workspace = Workspace()
_RECORD_PATHS = {'/api/tasks': 'tasks', '/api/rules': 'rules', '/api/decisions': 'decisions'}


def _read(name: str, query: dict[str, str]) -> dict | None:
    if name == 'report':
        return _workspace.report(query)
    arguments = {'session': {'id'}, 'fields': set(), 'suggestions': set(), 'values': {'field', 'search', 'projects'}}
    if name not in arguments:
        return None
    if not query.keys() <= arguments[name]:
        raise ValueError('invalid query parameters')
    if name == 'session':
        return _workspace.session(query.get('id', ''))
    if name == 'fields':
        return _workspace.fields()
    if name == 'suggestions':
        return _workspace.suggestions()
    return _workspace.values(query.get('field', ''), query.get('search', ''), query.get('projects', ''))


def dispatch(method: str, path: str, query: dict[str, str], body: dict) -> dict:
    try:
        name = path.removeprefix('/api/')
        if method in ('GET', 'HEAD') and (result := _read(name, query)) is not None:
            return result
        if method == 'POST' and name == 'match':
            return _workspace.match(body)
        if method == 'POST' and name.startswith('edit/'):
            return _workspace.change(name.removeprefix('edit/'), body, query)
        if method in ('GET', 'HEAD') and path == '/api/state':
            return _service.state(query)
        if method in ('GET', 'HEAD') and path == '/api/selectors':
            return {'values': _service.selectors(query.get('project'))}
        if method == 'POST' and path == '/api/projects':
            if query:
                raise ValueError('project list edits do not take report query parameters')
            return _service.change_project(body)
        if method != 'POST' or (path != '/api/settings' and path not in _RECORD_PATHS):
            raise ValueError('unknown report endpoint')
        preview = None
        if query:
            if query.get('preview') != '1':
                raise ValueError('report query parameters require preview=1')
            preview = {key: value for key, value in query.items() if key != 'preview'}
        if path == '/api/settings':
            if body.keys() != {'policy', 'expected'}:
                raise ValueError('expected policy and expected policy values')
            return _service.change_policy(body['policy'], body['expected'], preview=preview)
        return _service.change_record(_RECORD_PATHS[path], body, preview=preview)
    except OverflowError:
        raise ValueError('report date or duration is out of range') from None
    except OSError as exc:
        raise ValueError(f'could not access report data: {exc}') from exc

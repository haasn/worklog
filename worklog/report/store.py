"""Versioned records alongside the resolved activity journal."""

import fcntl
import json
import os
import re
import tempfile
from datetime import date, datetime
from pathlib import Path
from uuid import NAMESPACE_URL, uuid4, uuid5

from ..journal import sync_dir
from .projects import SELECTORS

_FIELDS = {
    'projects': {'name', 'color', 'archived', 'match', 'over'},
    'tasks': {'name', 'color', 'archived', 'project', 'projects', 'match'},
    'rules': {'task_id', 'match', 'after', 'before'},
    'decisions': {'start', 'end', 'refs', 'action', 'task_id', 'new_start', 'new_end'},
    'sessions': {'start', 'end', 'cover_start', 'cover_end', 'task_id', 'excluded'},
    'entries': {'ref', 'project_id'},
}
_METADATA = {'v', 'id', 'revision', 'deleted'}
_ID = re.compile(r'[0-9a-f]{32}')
_TIMESTAMP = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}'
                        r'(?::[0-9]{2}(?:\.[0-9]{1,6})?)?(?:Z|\+00:00)')


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _id(value: object) -> bool:
    return isinstance(value, str) and _ID.fullmatch(value) is not None


def _timestamp(value: object) -> str:
    if not isinstance(value, str) or not _TIMESTAMP.fullmatch(value):
        raise ValueError('expected an ISO UTC timestamp')
    return datetime.fromisoformat(value).isoformat(timespec='microseconds').removesuffix('+00:00') + 'Z'


def _project_id(name: str) -> str:
    # The same exact name on different machines must sync to the same file.
    return uuid5(NAMESPACE_URL, f'worklog:reporting:project:{name}').hex


def _validate_display(record: dict) -> None:
    color = record.setdefault('color', None)
    if color is not None and (not isinstance(color, str) or not re.fullmatch(r'#[0-9a-fA-F]{6}', color)):
        raise ValueError('color must be a #RRGGBB color or null')
    if type(record.setdefault('archived', False)) is not bool:
        raise ValueError('archived must be boolean')


def _validate_ids(record: dict, key: str) -> None:
    ids = record.setdefault(key, [])
    if not isinstance(ids, list) or not all(map(_id, ids)):
        raise ValueError(f'{key} must be a list of project IDs')
    record[key] = list(dict.fromkeys(ids))


def _validate_attributes(record: dict) -> None:
    match = record['match']
    if (not isinstance(match, list) or not all(
            isinstance(item, dict) and item.keys() == {'field', 'value'}
            and _selector(item['field']) and _text(item['value']) for item in match)):
        raise ValueError('expected a field and value for each attribute')
    record['match'] = [dict(field=field, value=value) for field, value in
                       dict.fromkeys((item['field'], item['value']) for item in match)]


def _validate_project(record: dict) -> None:
    name = record.get('name')
    if not _text(name):
        raise ValueError('expected a project name')
    _validate_display(record)
    # Projects used to be nothing but a detected name.
    record.setdefault('match', [{'field': 'project', 'value': name}])
    _validate_attributes(record)
    _validate_ids(record, 'over')


def _validate_task(record: dict) -> None:
    if not _text(record.get('name')):
        raise ValueError('expected a task name')
    project = record.get('project')
    if project is not None and not _text(project):
        raise ValueError('task project must be a nonempty string or null')
    _validate_display(record)
    record.setdefault('match', [])
    _validate_attributes(record)
    _validate_ids(record, 'projects')


def _selector(key: object) -> bool:
    if not isinstance(key, str):
        return False
    return key in SELECTORS or (key.startswith('data.') and all(map(_text, key.split('.')[1:])))


def _validate_rule(record: dict) -> None:
    if not _id(record.get('task_id')):
        raise ValueError('expected a task ID for the rule')
    match = record.get('match')
    if (not isinstance(match, dict) or not match
            or not all(_selector(key) and _text(value) for key, value in match.items())):
        raise ValueError('expected nonempty selector globs in rule match')
    for key in ('after', 'before'):
        if key in record:
            value = record[key]
            if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
                raise ValueError(f'{key} must be a local date in YYYY-MM-DD format')
    if 'after' in record and 'before' in record and record['after'] >= record['before']:
        raise ValueError('rule before date must follow after date')
    record['match'] = dict(match)


def _validate_decision(record: dict) -> None:
    action = record.get('action')
    if action not in ('assign', 'exclude', 'split', 'adjust', 'merge'):
        raise ValueError('invalid decision action')
    refs = record.get('refs')
    if (not isinstance(refs, list) or not refs or not all(
            isinstance(ref, list) and len(ref) == 2 and all(map(_text, ref)) for ref in refs)):
        raise ValueError('expected nonempty [source, id] references')
    if (action == 'assign' or 'task_id' in record) and not _id(record.get('task_id')):
        raise ValueError('expected a task ID for the decision')
    if action == 'exclude' and 'task_id' in record:
        raise ValueError('exclude cannot specify a task ID')
    if (action == 'adjust') != bool({'new_start', 'new_end'} & record.keys()):
        raise ValueError('new_start and new_end are only for adjust; supply at least one for adjust')
    for key in ('start', 'end', 'new_start', 'new_end'):
        if key in ('start', 'end') or key in record:
            record[key] = _timestamp(record.get(key))
    if (record['end'] < record['start']
            or record.get('new_end', record['end']) < record.get('new_start', record['start'])):
        raise ValueError('decision end cannot precede start')
    record['refs'] = [list(ref) for ref in refs]


def _validate_session(record: dict) -> None:
    for key in ('start', 'end'):
        record[key] = _timestamp(record.get(key))
        if f'cover_{key}' in record:
            record[f'cover_{key}'] = _timestamp(record[f'cover_{key}'])
    if (not record['start'] < record['end']
            or record.get('cover_start', record['start']) > record.get('cover_end', record['end'])):
        raise ValueError('session end must follow its start')
    if record.get('task_id') is not None and not _id(record['task_id']):
        raise ValueError('expected a task ID or null for the session')
    if type(record.setdefault('excluded', False)) is not bool:
        raise ValueError('excluded must be boolean')


def _validate_entry(record: dict) -> None:
    ref = record.get('ref')
    if not isinstance(ref, list) or len(ref) != 2 or not all(map(_text, ref)):
        raise ValueError('expected a [source, id] reference')
    if 'project_id' not in record or record['project_id'] is not None and not _id(record['project_id']):
        raise ValueError('expected a project ID or null for the entry')


def validate_record(kind: str, record: dict) -> dict:
    """Validate and normalize a record without reading or writing storage."""
    if not isinstance(kind, str) or kind not in _FIELDS:
        raise ValueError('expected projects, tasks, rules, decisions, sessions or entries')
    if not isinstance(record, dict) or record.keys() - (_FIELDS[kind] | _METADATA):
        raise ValueError(f'invalid fields for {kind} record')
    result = {'v': 1, **record}
    if type(result['v']) is not int or result['v'] != 1:
        raise ValueError('expected a version 1 reporting record')
    if 'id' in result and not _id(result['id']):
        raise ValueError('invalid reporting record ID')
    if 'revision' in result and not _text(result['revision']):
        raise ValueError('invalid reporting record revision')
    if 'deleted' in result and type(result['deleted']) is not bool:
        raise ValueError('deleted must be boolean')
    if {'id', 'revision', 'deleted'} <= result.keys() <= _METADATA:
        return result  # A delete or restore can keep the currently stored fields.
    validators = {'projects': _validate_project, 'tasks': _validate_task,
                  'rules': _validate_rule, 'decisions': _validate_decision,
                  'sessions': _validate_session, 'entries': _validate_entry}
    validators[kind](result)
    return result


def _reporting(root: Path) -> Path:
    return (root / 'activity').resolve().parent / 'reporting'


def _record_paths(directory: Path) -> list[Path]:
    paths = sorted(directory.glob('*.json'))
    for path in paths:
        # Sync programs may preserve a competing revision as a renamed JSON file.
        if not _id(path.stem):
            raise ValueError(f'conflicting reporting file: {path}')
    return paths


def _read_record(path: Path, kind: str) -> dict:
    try:
        record = json.loads(path.read_bytes())
        if (not isinstance(record, dict) or not {'v', 'id', 'revision'} <= record.keys()
                or record['id'] != path.stem or not (_FIELDS[kind] & record.keys())):
            raise ValueError('missing record fields or ID does not match filename')
        return validate_record(kind, record)
    except ValueError as exc:
        raise ValueError(f'{path}: {exc}') from exc


def load_records(root: Path, *, include_deleted: bool = False) -> dict[str, list[dict]]:
    records = {}
    reporting = _reporting(root)
    for kind in _FIELDS:
        found = (_read_record(path, kind) for path in _record_paths(reporting / kind))
        records[kind] = [record for record in found if include_deleted or not record.get('deleted')]
    return records


def save_record(root: Path, kind: str, record: dict, *, new_id: str | None = None) -> dict:
    record = validate_record(kind, record)
    editing = 'id' in record
    if new_id is not None and (editing or kind == 'projects' or not _id(new_id)):
        raise ValueError('expected a new record ID on creation')
    if editing != ('revision' in record):
        raise ValueError('editing requires a record ID and its current revision')
    if not editing and record.get('deleted'):
        raise ValueError('cannot delete a new record')
    reporting = _reporting(root)
    directory = reporting / kind
    if not editing:
        reporting.mkdir(mode=0o700, parents=True, exist_ok=True)
        directory.mkdir(mode=0o700, exist_ok=True)
    try:
        lock = os.open(directory, os.O_DIRECTORY | os.O_RDONLY)
    except FileNotFoundError:
        raise ValueError('reporting record no longer exists') from None
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        _record_paths(directory)
        if editing:
            path = directory / f'{record["id"]}.json'
            try:
                previous = _read_record(path, kind)
            except FileNotFoundError:
                raise ValueError('reporting record no longer exists') from None
            if previous['revision'] != record['revision']:
                raise ValueError('reporting record has changed; reload before saving')
            if record.keys() <= _METADATA:
                record = previous | record
        elif kind == 'projects':
            record['id'] = _project_id(record['name'])
            path = directory / f'{record["id"]}.json'
            if path.exists() and not (previous := _read_record(path, kind)).get('deleted'):
                if previous['name'] == record['name']:
                    raise ValueError('project is already in the sidebar')
                record['id'] = uuid4().hex
                path = directory / f'{record["id"]}.json'
        else:
            while True:
                record['id'] = new_id or uuid4().hex
                path = directory / f'{record["id"]}.json'
                if not path.exists():
                    break
                if new_id is not None:
                    raise ValueError('new reporting record ID is already in use')
        record['revision'] = uuid4().hex
        with tempfile.NamedTemporaryFile(dir=directory, delete=False) as tmp:
            try:
                tmp.write(json.dumps(record, allow_nan=False).encode() + b'\n')
                tmp.flush()
                os.fsync(tmp.fileno())
                os.replace(tmp.name, path)
                os.fsync(lock)
                sync_dir(reporting)
                sync_dir(reporting.parent)
            finally:
                Path(tmp.name).unlink(missing_ok=True)
    finally:
        os.close(lock)
    return record

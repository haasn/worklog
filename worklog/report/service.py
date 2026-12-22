"""Shared accounting, previews and reporting edits over the local journal."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from stat import S_ISREG
from threading import Lock
from uuid import uuid4
from zoneinfo import ZoneInfo

from ..config import xdg
from ..journal import events
from ..model import Event
from . import engine, settings, store, summary


class State(engine.Report):
    policy: dict
    records: dict[str, list[dict]]
    summary: dict


@dataclass
class _JournalSnapshot:
    revision: dict[Path, tuple[int, ...]]
    observations: list[Event]
    accounted: tuple[dict, dict, engine.Report] | None = None


def _journal_revision(activity: Path) -> dict[Path, tuple[int, ...]]:
    revision = {}
    for path in activity.glob('*/*'):
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', path.name):
            continue
        try:
            info = path.stat()
        except FileNotFoundError:
            continue
        if S_ISREG(info.st_mode):
            revision[path] = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    return revision


def _report_query(query: Mapping[str, str], policy: dict) -> dict[str, str]:
    query = dict(query)
    if query.get('date') == 'all':
        del query['date']
    elif not query.keys() & {'date', 'after', 'before'}:
        query['date'] = datetime.now(ZoneInfo(policy['timezone'])).date().isoformat()[:7]
    # Reject invalid parameters before opening or accounting the journal.
    summary._parse_query(query, policy)
    return query


def _state(result: engine.Report, policy: dict, records: dict[str, list[dict]],
           query: Mapping[str, str]) -> State:
    return {'sessions': summary.filtered_sessions(result, policy, query), 'stale': result['stale'],
            'policy': policy, 'records': records, 'summary': summary.summarize(result, policy, records, query)}


def _propose_record(kind: str, record: dict, stored: dict[str, list[dict]]) -> tuple[dict, dict[str, list[dict]]]:
    editing = 'id' in record
    if editing != ('revision' in record):
        raise ValueError('editing requires a record ID and its current revision')
    if editing:
        previous = next((row for row in stored[kind] if row['id'] == record['id']), None)
        if previous is None:
            raise ValueError('reporting record no longer exists')
        if previous['revision'] != record['revision']:
            raise ValueError('reporting record has changed; reload before saving')
        draft = previous | record if record.keys() <= {'v', 'id', 'revision', 'deleted'} else record
    else:
        if record.get('deleted'):
            raise ValueError('cannot delete a new record')
        draft = dict(record, id=uuid4().hex, revision=uuid4().hex)
    records = {name: [row for row in rows if not row.get('deleted')] for name, rows in stored.items()}
    records[kind] = [row for row in records[kind] if row['id'] != draft['id']]
    if not draft.get('deleted'):
        task_id = draft.get('task_id')
        if task_id is not None and not any(task['id'] == task_id for task in records['tasks']):
            raise ValueError('referenced task no longer exists')
        records[kind] = sorted([*records[kind], draft], key=lambda row: row['id'])
    return draft, records


class ReportService:
    def __init__(self) -> None:
        self._lock = Lock()
        self._journal: _JournalSnapshot | None = None

    def _snapshot(self, root: Path) -> _JournalSnapshot:
        activity = (root / 'activity').resolve()
        revision = _journal_revision(activity)
        if self._journal is None or self._journal.revision != revision:
            self._journal = None
            self._journal = _JournalSnapshot(revision, events(activity))
        return self._journal

    def _account(self, root: Path, policy: dict, records: dict[str, list[dict]]) -> engine.Report:
        snapshot = self._snapshot(root)
        if snapshot.accounted is not None and snapshot.accounted[:2] == (policy, records):
            return snapshot.accounted[2]
        # Whole-duration evidence and decisions may cross report boundaries.
        # Keep one exact accounting result and apply report filters afterward.
        snapshot.accounted = None
        result = engine.build(snapshot.observations, policy, records)
        snapshot.accounted = policy, records, result
        return result

    def _read(self, query: Mapping[str, str]) -> tuple[engine.Report, dict, dict[str, list[dict]], dict[str, str]]:
        policy = settings.load_policy()
        query = _report_query(query, policy)
        root = xdg('XDG_DATA_HOME', '.local/share')
        records = store.load_records(root)
        return self._account(root, policy, records), policy, records, query

    def state(self, query: Mapping[str, str]) -> State:
        with self._lock:
            return _state(*self._read(query))

    def summary(self, query: Mapping[str, str]) -> dict:
        with self._lock:
            return summary.summarize(*self._read(query))

    def selectors(self, project: str | None = None) -> dict[str, list[str]]:
        from .projects import discover_selectors

        with self._lock:
            root = xdg('XDG_DATA_HOME', '.local/share')
            snapshot = self._snapshot(root)
            return discover_selectors(snapshot.observations, project)

    def change_policy(self, policy: dict, expected: dict, *, preview: Mapping[str, str] | None = None) -> dict:
        policy = settings.validate_policy(policy)
        expected = settings.validate_policy(expected)
        with self._lock:
            if settings.load_policy() != expected:
                raise ValueError('report policy has changed; reload settings before saving')
            query = _report_query(preview, policy) if preview is not None else None
            root = xdg('XDG_DATA_HOME', '.local/share')
            records = store.load_records(root)
            result = self._account(root, policy, records)
            if query is not None:
                return _state(result, policy, records, query)
            return settings.save_policy(policy, expected)

    def change_record(self, kind: str, body: dict, *, preview: Mapping[str, str] | None = None) -> dict:
        record = store.validate_record(kind, body)
        with self._lock:
            root = xdg('XDG_DATA_HOME', '.local/share')
            draft, records = _propose_record(kind, record, store.load_records(root, include_deleted=True))
            validate_decision = kind == 'decisions' and not draft.get('deleted')
            if preview is not None or validate_decision:
                policy = settings.load_policy()
                query = _report_query(preview, policy) if preview is not None else None
                result = self._account(root, policy, records)
                if validate_decision and draft['id'] in result['stale']:
                    raise ValueError('decision evidence no longer supports that range')
                if query is not None:
                    return _state(result, policy, records, query)
            return store.save_record(root, kind, record)

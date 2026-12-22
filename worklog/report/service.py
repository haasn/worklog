"""Shared accounting, previews and reporting edits over the local journal."""

import re
from collections.abc import Mapping
from contextlib import nullcontext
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
from .projects import discover_selectors, git_projects, resolve_project


class State(engine.Report):
    policy: dict
    records: dict[str, list[dict]]
    summary: dict


@dataclass
class _Accounting:
    policy: dict
    records: dict[str, list[dict]]
    report: engine.Report


@dataclass
class _JournalSnapshot:
    revision: dict[Path, tuple[int, ...]]
    observations: list[Event]
    accounted: _Accounting | None = None
    proposed: _Accounting | None = None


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


def _accounting_records(records: dict[str, list[dict]]) -> dict[str, list[dict]]:
    # Labels and display metadata come from current records when rendering.
    # Membership and project scope can affect what the engine matches.
    inputs = {kind: [{key: value for key, value in row.items() if key not in ('v', 'revision', 'deleted')}
                     for row in records[kind]] for kind in ('rules', 'decisions')}
    rule_tasks = {row['task_id'] for row in inputs['rules']}
    referenced = rule_tasks | {row.get('task_id') for row in inputs['decisions']}
    inputs['tasks'] = [dict(id=task['id'], project=task.get('project') if task['id'] in rule_tasks else None)
                       for task in records['tasks'] if task['id'] in referenced]
    return inputs


def _propose_record(kind: str, record: dict, stored: dict[str, list[dict]],
                    new_id: str | None) -> tuple[dict, dict[str, list[dict]]]:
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
        draft = dict(record, id=new_id or uuid4().hex, revision=uuid4().hex)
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
        self._write_lock = Lock()
        self._journal: _JournalSnapshot | None = None
        self._draft: tuple[Path, str, dict, str] | None = None

    def _snapshot(self, root: Path) -> _JournalSnapshot:
        activity = (root / 'activity').resolve()
        revision = _journal_revision(activity)
        if self._journal is None or self._journal.revision != revision:
            self._journal = None
            self._journal = _JournalSnapshot(revision, events(activity))
        return self._journal

    def _account(self, root: Path, policy: dict, records: dict[str, list[dict]], *,
                 proposed: bool = False) -> engine.Report:
        snapshot = self._snapshot(root)
        records = _accounting_records(records)
        reusable = None
        for cached in (snapshot.accounted, snapshot.proposed):
            if cached is None or cached.records != records:
                continue
            if cached.policy == policy:
                accounting = cached
                break
            if (cached.policy['inactivity_grace'] == policy['inactivity_grace']
                    and cached.policy['timezone'] == policy['timezone']):
                reusable = cached.report
        else:
            # Round whole cached sessions, not the portions in the current query.
            result = (engine.reround(reusable, policy['rounding']) if reusable is not None
                      else engine.build(snapshot.observations, policy, records))
            accounting = _Accounting(policy, records, result)
        if proposed:
            snapshot.proposed = accounting
        else:
            snapshot.accounted = accounting
        return accounting.report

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
        with self._lock:
            root = xdg('XDG_DATA_HOME', '.local/share')
            snapshot = self._snapshot(root)
            return discover_selectors(snapshot.observations, project)

    def change_project(self, body: dict) -> dict:
        root = xdg('XDG_DATA_HOME', '.local/share')
        if body.keys() == {'name'}:
            name = store.validate_record('projects', body)['name']
            with self._lock:
                observations = self._snapshot(root).observations
                known = git_projects(observations)
                if not any((project := resolve_project(event, known)) is not None and project.name == name
                           for event in observations):
                    raise ValueError('choose an observed project name')
        elif body.keys() != {'id', 'revision', 'deleted'} or body['deleted'] is not True:
            raise ValueError('expected a project name or a sidebar removal with its current revision')
        with self._write_lock:
            return store.save_record(root, 'projects', body)

    def change_policy(self, policy: dict, expected: dict, *, preview: Mapping[str, str] | None = None) -> dict:
        policy = settings.validate_policy(policy)
        expected = settings.validate_policy(expected)
        if preview is None:
            # Check representable durations without loading or waiting for the journal.
            settings.duration(policy['inactivity_grace'])
            settings.duration(policy['rounding'])
            with self._write_lock:
                return settings.save_policy(policy, expected)
        with self._lock:
            if settings.load_policy() != expected:
                raise ValueError('report policy has changed; reload settings before saving')
            query = _report_query(preview, policy)
            root = xdg('XDG_DATA_HOME', '.local/share')
            records = store.load_records(root)
            return _state(self._account(root, policy, records, proposed=True), policy, records, query)

    def change_record(self, kind: str, body: dict, *, preview: Mapping[str, str] | None = None) -> dict:
        record = store.validate_record(kind, body)
        with self._lock, (self._write_lock if preview is None else nullcontext()):
            root = xdg('XDG_DATA_HOME', '.local/share')
            # Keep the draft ID: decision ordering and reasons include it.
            new_id = None
            if self._draft is not None and self._draft[:3] == (root, kind, record):
                new_id = self._draft[3]
            draft, records = _propose_record(kind, record, store.load_records(root, include_deleted=True), new_id)
            validate_decision = kind == 'decisions' and not draft.get('deleted')
            if preview is not None or validate_decision:
                policy = settings.load_policy()
                query = _report_query(preview, policy) if preview is not None else None
                result = self._account(root, policy, records, proposed=True)
                if validate_decision and draft['id'] in result['stale']:
                    raise ValueError('decision evidence no longer supports that range')
                if query is not None:
                    if 'id' not in record:
                        self._draft = root, kind, record, draft['id']
                    return _state(result, policy, records, query)
            if new_id is not None:
                self._draft = None
            return store.save_record(root, kind, record, new_id=draft['id'] if 'id' not in record else None)

"""Shared reporting reads over the local journal and synced records."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from stat import S_ISREG
from threading import Lock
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
        previous = snapshot.accounted
        if previous is not None and previous[:2] == (policy, records):
            return previous[2]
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

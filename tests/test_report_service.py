import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from worklog.journal import Journal
from worklog.report import engine
from worklog.report.service import ReportService
from worklog.report.settings import save_policy
from worklog.report.store import save_record


class ReportServiceTest(unittest.TestCase):
    def test_accounting_cache_tracks_journal_policy_and_records(self):
        base = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, XDG_CONFIG_HOME=str(base), XDG_DATA_HOME=str(base)))
        root = base / 'worklog'
        journal = Journal(root / 'activity', 'machine')
        event = {'v': 1, 'source': 'git', 'id': 'first', 'machine': 'machine', 'type': 'git.commit',
                 'ts': '2025-01-03T10:00:00Z', 'project': 'example', 'duration': 60}
        journal.append([event])
        service = ReportService()
        with patch.object(engine, 'build', wraps=engine.build) as build:
            first = service.state({'date': 'all'})
            self.assertEqual(len(first['sessions']), 1)
            self.assertEqual(first['summary']['totals']['actual_seconds'], 60)
            self.assertIsNone(first['summary']['period']['start'])
            self.assertEqual(service.summary({'date': '2025-01', 'project': 'missing'})['rows'], [])
            self.assertEqual(build.call_count, 1)

            journal.append([dict(event, id='later', ts='2025-01-03T11:00:00Z')])
            self.assertEqual(len(service.state({'date': 'all'})['sessions']), 2)
            self.assertEqual(build.call_count, 2)

            save_policy(dict(first['policy'], rounding='0m'), first['policy'])
            self.assertEqual(service.summary({'date': 'all'})['totals']['rounded_seconds'], 120)
            self.assertEqual(build.call_count, 3)

            task = save_record(root, 'tasks', {'name': 'Example'})
            save_record(root, 'rules', {'task_id': task['id'], 'match': {'project': 'example'}})
            self.assertEqual(service.summary({'date': 'all'})['rows'][0]['task_id'], task['id'])
            self.assertEqual(build.call_count, 4)

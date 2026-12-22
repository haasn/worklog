import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from worklog.journal import Journal
from worklog.report import engine
from worklog.report.service import ReportService
from worklog.report.settings import load_policy, save_policy
from worklog.report.store import save_record


class ReportServiceTest(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, XDG_CONFIG_HOME=str(base), XDG_DATA_HOME=str(base)))
        self.root = base / 'worklog'
        self.journal = Journal(self.root / 'activity', 'machine')
        self.event = {'v': 1, 'source': 'git', 'id': 'first', 'machine': 'machine', 'type': 'git.commit',
                      'ts': '2025-01-03T10:00:00Z', 'project': 'example', 'duration': 60}
        self.journal.append([self.event])
        self.service = ReportService()
        self.query = {'date': 'all'}

    def test_accounting_cache_tracks_journal_policy_and_records(self):
        with patch.object(engine, 'build', wraps=engine.build) as build:
            first = self.service.state(self.query)
            self.assertEqual(len(first['sessions']), 1)
            self.assertEqual(first['summary']['totals']['actual_seconds'], 60)
            self.assertIsNone(first['summary']['period']['start'])
            self.assertEqual(self.service.summary({'date': '2025-01', 'project': 'missing'})['rows'], [])
            self.assertEqual(build.call_count, 1)

            self.journal.append([dict(self.event, id='later', ts='2025-01-03T11:00:00Z')])
            self.assertEqual(len(self.service.state(self.query)['sessions']), 2)
            self.assertEqual(build.call_count, 2)

            policy = dict(first['policy'], rounding='0m')
            save_policy(policy, first['policy'])
            self.assertEqual(self.service.summary(self.query)['totals']['rounded_seconds'], 120)
            self.assertEqual(build.call_count, 2)

            save_policy(dict(policy, inactivity_grace='3m'), policy)
            self.service.summary(self.query)
            self.assertEqual(build.call_count, 3)

            task = save_record(self.root, 'tasks', {'name': 'Example'})
            save_record(self.root, 'rules', {'task_id': task['id'], 'match': {'project': 'example'}})
            self.assertEqual(self.service.summary(self.query)['rows'][0]['task_id'], task['id'])
            self.assertEqual(build.call_count, 4)

    def test_change_policy_saves_without_reading_accounting_inputs(self):
        original = load_policy()
        policy = dict(original, rounding='0m')
        with (patch('worklog.report.service._journal_revision', side_effect=AssertionError),
              patch('worklog.report.store.load_records', side_effect=AssertionError)):
            self.assertEqual(self.service.change_policy(policy, original), policy)
            with self.assertRaisesRegex(ValueError, 'has changed'):
                self.service.change_policy(policy, original)
        self.assertEqual(load_policy(), policy)

    def test_accounting_ignores_task_metadata_but_tracks_task_membership(self):
        task = self.service.change_record('tasks', {'name': 'Example'})
        self.service.change_record('rules', {'task_id': task['id'], 'match': {'project': 'example'}})
        with patch.object(engine, 'build', wraps=engine.build) as build:
            original = self.service.state(self.query)
            self.service.change_record('tasks', {'name': 'Unreferenced'})
            task = self.service.change_record('tasks', dict(task, name='Renamed', color='#AABBCC', archived=True))
            renamed = self.service.state(self.query)
            self.assertEqual(renamed['sessions'], original['sessions'])
            self.assertEqual(renamed['summary']['rows'][0]['group']['task'], 'Renamed')
            self.assertIn(task, renamed['records']['tasks'])
            self.assertEqual(build.call_count, 1)

            self.service.change_record('tasks', dict(task, deleted=True))
            self.assertIsNone(self.service.state(self.query)['sessions'][0]['task_id'])
            self.assertEqual(build.call_count, 2)

    def test_accounting_rebuilds_when_a_rules_task_changes_projects(self):
        task = {'id': 'a' * 32, 'name': 'Example', 'project': 'example'}
        records = {'tasks': [task], 'rules': [{'task_id': task['id'], 'match': {'project': '*'}}], 'decisions': []}
        with (patch('worklog.report.store.load_records', return_value=records),
              patch.object(engine, 'build', wraps=engine.build) as build):
            self.service.state(self.query)
            task['project'] = 'another'
            self.service.state(self.query)
        self.assertEqual(build.call_count, 2)
        self.assertEqual(build.call_args.args[2]['tasks'], [{'id': task['id'], 'project': 'another'}])

    def test_change_record_reuses_rule_and_decision_previews_after_save(self):
        task = self.service.change_record('tasks', {'name': 'Example'})
        with patch.object(engine, 'build', wraps=engine.build) as build:
            original = self.service.state(self.query)
            rule = {'task_id': task['id'], 'match': {'project': 'example'}}
            preview = self.service.change_record('rules', rule, preview=self.query)
            self.assertEqual(self.service.state(self.query), original)
            self.service.change_record('rules', rule)
            assigned = self.service.state(self.query)
            self.assertEqual(assigned['sessions'], preview['sessions'])
            self.assertEqual(build.call_count, 2)

            session, = assigned['sessions']
            decision = {'action': 'exclude', 'start': session['start'], 'end': session['end'],
                        'refs': [['git', 'first']]}
            preview = self.service.change_record('decisions', decision, preview=self.query)
            self.assertEqual(self.service.state(self.query), assigned)
            saved = self.service.change_record('decisions', decision)
            self.assertEqual(self.service.state(self.query)['sessions'], preview['sessions'])
            self.assertIn(f'decision exclude: {saved["id"]}', preview['sessions'][0]['reasons'])
            self.assertNotEqual(saved['revision'], preview['records']['decisions'][0]['revision'])
            self.assertEqual(build.call_count, 3)

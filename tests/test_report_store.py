import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

from worklog.report.store import load_records, save_record, validate_record


class ReportStoreTest(unittest.TestCase):
    def setUp(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = tmp / 'local'
        self.root.mkdir()
        activity = tmp / 'synced' / 'activity'
        activity.mkdir(parents=True)
        (self.root / 'activity').symlink_to(activity, target_is_directory=True)
        self.reporting = activity.parent / 'reporting'

    def test_round_trip_in_resolved_activity_sibling(self):
        self.assertEqual(load_records(self.root), {'projects': [], 'tasks': [], 'rules': [], 'decisions': [],
                                                  'sessions': [], 'entries': []})
        self.assertFalse(self.reporting.exists())
        project = save_record(self.root, 'projects', {'name': 'work[1]'})
        task = save_record(self.root, 'tasks', {'name': 'Maintenance', 'color': '#a0B1c2', 'project': 'work[1]'})
        self.assertEqual(task['project'], 'work[1]')
        rule = save_record(self.root, 'rules', {
            'task_id': task['id'], 'match': {'project': 'work*', 'data.labels.name': 'review'},
            'after': '2025-01-01', 'before': '2025-02-01',
        })
        decision = save_record(self.root, 'decisions', {
            'start': '2025-01-01T10:00:00+00:00', 'end': '2025-01-01T10:00:00Z',
            'refs': [['git', 'event/1']], 'action': 'split', 'task_id': task['id'],
        })
        self.assertEqual(decision['start'], '2025-01-01T10:00:00.000000Z')
        self.assertEqual(load_records(self.root), {'projects': [project], 'tasks': [task],
                                                  'rules': [rule], 'decisions': [decision],
                                                  'sessions': [], 'entries': []})
        for kind, record in zip(('projects', 'tasks', 'rules', 'decisions'), (project, task, rule, decision)):
            self.assertRegex(record['id'], r'^[0-9a-f]{32}$')
            path = self.reporting / kind / f'{record["id"]}.json'
            self.assertEqual(json.loads(path.read_bytes()), record)
            self.assertEqual(record['v'], 1)

    def test_save_record_does_not_overwrite_a_supplied_creation_id(self):
        identity = 'a' * 32
        task = save_record(self.root, 'tasks', {'name': 'First'}, new_id=identity)
        self.assertEqual(task['id'], identity)
        with self.assertRaisesRegex(ValueError, 'already in use'):
            save_record(self.root, 'tasks', {'name': 'Other'}, new_id=identity)
        self.assertEqual(load_records(self.root)['tasks'], [task])

    def test_concurrent_edits_require_the_current_revision(self):
        task = save_record(self.root, 'tasks', {'name': 'Before'})
        start = Barrier(2)

        def edit(name):
            start.wait(timeout=5)
            try:
                return save_record(self.root, 'tasks', dict(task, name=name))
            except ValueError as exc:
                self.assertIn('has changed', str(exc))
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            saved = [record for record in pool.map(edit, ['One', 'Two']) if record is not None]
        self.assertEqual(len(saved), 1)
        self.assertNotEqual(saved[0]['revision'], task['revision'])
        self.assertEqual(load_records(self.root)['tasks'], saved)

    def test_tombstone_retains_fields_and_can_be_undone(self):
        task = save_record(self.root, 'tasks', {'name': 'Before', 'archived': True, 'project': None})
        toggle = {'id': task['id'], 'revision': task['revision'], 'deleted': True}
        deleted = save_record(self.root, 'tasks', toggle)
        self.assertEqual(load_records(self.root)['tasks'], [])
        self.assertEqual(load_records(self.root, include_deleted=True)['tasks'], [deleted])
        self.assertEqual(deleted['name'], task['name'])
        with self.assertRaisesRegex(ValueError, 'has changed'):
            save_record(self.root, 'tasks', task)
        restored = save_record(self.root, 'tasks', dict(toggle, revision=deleted['revision'], deleted=False))
        self.assertEqual(load_records(self.root)['tasks'], [restored])
        self.assertEqual(restored['id'], task['id'])
        self.assertTrue(restored['archived'])
        self.assertIsNone(restored['project'])

    def test_projects_saved_as_a_bare_name_match_that_name(self):
        project = save_record(self.root, 'projects', {'name': 'work'})
        path = self.reporting / 'projects' / f'{project["id"]}.json'
        path.write_text(json.dumps({key: project[key] for key in ('v', 'id', 'revision', 'name')}))
        self.assertEqual(load_records(self.root)['projects'], [project])
        self.assertEqual(project['match'], [{'field': 'project', 'value': 'work'}])
        renamed = save_record(self.root, 'projects', dict(project, name='renamed', match=[]))
        self.assertEqual((renamed['id'], renamed['match']), (project['id'], []))
        self.assertNotEqual(save_record(self.root, 'projects', {'name': 'work'})['id'], project['id'])

    def test_conflicting_sync_copy_is_not_silently_ignored(self):
        task = save_record(self.root, 'tasks', {'name': 'First'})
        path = self.reporting / 'tasks' / f'{task["id"]}.sync-conflict-20251222-device.json'
        path.write_text(json.dumps(dict(task, name='Second')))
        with self.assertRaisesRegex(ValueError, 'conflicting reporting file'):
            load_records(self.root)
        with self.assertRaisesRegex(ValueError, 'conflicting reporting file'):
            save_record(self.root, 'tasks', dict(task, name='Third'))

    def test_invalid_records_are_rejected_for_preview_and_save(self):
        rule = {'task_id': 'a' * 32, 'match': {'project': 'work*'}}
        decision = {'action': 'exclude', 'refs': [['git', 'item']],
                    'start': '2025-01-01T10:00:00Z', 'end': '2025-01-01T11:00:00Z'}
        for kind, record in (
            ('tasks', {'name': 'Task', 'archived': 'false'}),
            ('tasks', {'name': 'Task', 'id': '../activity'}),
            ('tasks', {'name': 'Task', 'color': 'red; invalid'}),
            ('tasks', {'name': 'Task', 'project': 123}),
            ('tasks', {'name': 'Task', 'project': ' '}),
            ('tasks', {'name': 'Task', 'projects': ['libplacebo']}),
            ('projects', {'name': 'work', 'match': [{'field': 'missing', 'value': '*'}]}),
            ('projects', {'name': 'work', 'match': [{'field': 'project', 'value': ''}]}),
            ('rules', dict(rule, match={'missing': '*'})),
            ('rules', dict(rule, after='2025-01-01', before='2025-01-01')),
            ('rules', dict(rule, after='2025-02-30')),
            ('decisions', dict(decision, action='assign')),
            ('decisions', dict(decision, action='adjust')),
            ('decisions', dict(decision, action='adjust', new_end='2025-01-01T09:00:00Z')),
            ('decisions', dict(decision, start='2025-01-01T10:00:00+01:00')),
            ('decisions', dict(decision, refs=[['git']])),
            ('sessions', {'start': decision['start'], 'end': decision['start']}),
            ('sessions', {'start': decision['start'], 'end': decision['end'], 'task_id': 'Task'}),
            ('entries', {'ref': ['git', 'item']}),
        ):
            with self.subTest(kind=kind, record=record):
                with self.assertRaises(ValueError):
                    validate_record(kind, record)
                with self.assertRaises(ValueError):
                    save_record(self.root, kind, record)
        self.assertEqual(validate_record('rules', rule)['match'], rule['match'])
        with self.assertRaisesRegex(ValueError, 'current revision'):
            save_record(self.root, 'tasks', {'id': 'a' * 32, 'name': 'Missing revision'})
        with self.assertRaisesRegex(ValueError, 'no longer exists'):
            save_record(self.root, 'tasks', {'id': 'a' * 32, 'revision': 'stale', 'name': 'Missing'})
        self.assertFalse(self.reporting.exists())

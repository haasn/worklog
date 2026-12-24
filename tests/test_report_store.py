import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

from worklog.report.store import load_records, save_record, validate_record


class ReportStoreTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.reporting = self.root / 'reporting'

    def test_round_trip(self):
        self.assertEqual(load_records(self.root), {'tasks': [], 'sessions': [], 'entries': []})
        self.assertFalse(self.reporting.exists())
        task = save_record(self.root, 'tasks', {'name': 'Maintenance', 'color': '#a0B1c2', 'parent': 'work', 'patterns': {'git': {'branch': 'x'}, 'match': ['y']}})
        self.assertEqual(task['patterns'], {'git.branch': ['x'], 'match': ['y']})
        session = save_record(self.root, 'sessions', {
            'start': '2025-01-01T10:00:00+00:00', 'end': '2025-01-01T11:00:00Z', 'task_id': task['id'],
        })
        self.assertEqual(session['start'], '2025-01-01T10:00:00.000000Z')
        self.assertEqual(load_records(self.root), {'tasks': [task], 'sessions': [session], 'entries': []})
        for kind, record in zip(('tasks', 'sessions'), (task, session)):
            self.assertRegex(record['id'], r'^[0-9a-f]{32}$')
            path = self.reporting / kind / f'{record["id"]}.json'
            self.assertEqual(json.loads(path.read_bytes()), record)
            self.assertEqual(record['v'], 1)

    def test_tasks_linked_to_several_projects_belong_to_the_first(self):
        top, sub = (save_record(self.root, 'tasks', {'name': name, 'parent': 'work'}) for name in ('Top', 'Sub'))
        for task, fields in ((top, {'projects': ['b', 'a']}), (sub, {'projects': ['b', 'a'], 'parent': top['id']})):
            old = {key: value for key, value in task.items() if key not in ('parent', 'over')} | fields
            (self.reporting / 'tasks' / f'{task["id"]}.json').write_text(json.dumps(old))
        self.assertEqual({row['name']: (row['parent'], row['over']) for row in load_records(self.root)['tasks']},
                         {'Top': ('b', ['a']), 'Sub': (top['id'], [])})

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
        task = save_record(self.root, 'tasks', {'name': 'Before', 'archived': True})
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

    def test_conflicting_sync_copy_is_not_silently_ignored(self):
        task = save_record(self.root, 'tasks', {'name': 'First'})
        path = self.reporting / 'tasks' / f'{task["id"]}.sync-conflict-20251222-device.json'
        path.write_text(json.dumps(dict(task, name='Second')))
        with self.assertRaisesRegex(ValueError, 'conflicting reporting file'):
            load_records(self.root)
        with self.assertRaisesRegex(ValueError, 'conflicting reporting file'):
            save_record(self.root, 'tasks', dict(task, name='Third'))

    def test_merge_sources_must_be_ordered_and_cover_the_record_endpoints(self):
        start, middle, end = ('2025-01-01T' + time + 'Z' for time in ('10:00', '11:00', '12:00'))
        point = {'start': start, 'end': start}
        edited = {'start': middle, 'end': end, 'excluded': False}
        record = {'start': start, 'end': end, 'merged_from': [point, edited]}
        saved = save_record(self.root, 'sessions', record)
        self.assertNotIn('excluded', saved['merged_from'][0])
        self.assertEqual(load_records(self.root)['sessions'], [saved])
        for sources in ([edited, point], [point], [point, dict(edited, start=end)],
                        [point, dict(edited, merged_from=[point, edited])]):
            with self.subTest(sources=sources), self.assertRaises(ValueError):
                validate_record('sessions', dict(record, merged_from=sources))

    def test_invalid_records_are_rejected_for_preview_and_save(self):
        session = {'start': '2025-01-01T10:00:00Z', 'end': '2025-01-01T11:00:00Z'}
        for kind, record in (
            ('tasks', {'name': 'Task', 'archived': 'false'}),
            ('tasks', {'name': 'Task', 'id': '../activity'}),
            ('tasks', {'name': 'Task', 'color': 'red; invalid'}),
            ('tasks', {'name': 'Task', 'over': ['']}),
            ('tasks', {'name': 'Task', 'parent': ''}),
            ('projects', {'name': 'work'}),
            ('tasks', {'name': 'work', 'patterns': {'branch': '['}}),
            ('sessions', dict(session, end=session['start'])),
            ('sessions', dict(session, start='2025-01-01T10:00:00+01:00')),
            ('sessions', dict(session, task_id='Task')),
            ('sessions', dict(session, tasks={'work': 'Task'})),
            ('entries', {'ref': ['git', 'item']}),
        ):
            with self.subTest(kind=kind, record=record):
                with self.assertRaises(ValueError):
                    validate_record(kind, record)
                with self.assertRaises(ValueError):
                    save_record(self.root, kind, record)
        with self.assertRaisesRegex(ValueError, 'current revision'):
            save_record(self.root, 'tasks', {'id': 'a' * 32, 'name': 'Missing revision'})
        with self.assertRaisesRegex(ValueError, 'no longer exists'):
            save_record(self.root, 'tasks', {'id': 'a' * 32, 'revision': 'stale', 'name': 'Missing'})
        self.assertFalse(self.reporting.exists())

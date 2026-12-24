import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

from worklog.report.store import load_records, save_record, validate_record


SESSION = {'start': '2025-01-01T10:00:00.000000Z', 'end': '2025-01-01T11:00:00.000000Z'}


class ReportStoreTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.reporting = self.root / 'reporting'

    def test_round_trip(self):
        self.assertEqual(load_records(self.root), {'sessions': [], 'entries': []})
        self.assertFalse(self.reporting.exists())
        entry = save_record(self.root, 'entries', {'ref': ['git', 'item'], 'project_id': 'work'})
        session = save_record(self.root, 'sessions', {
            'start': '2025-01-01T10:00:00+00:00', 'end': '2025-01-01T11:00:00Z', 'task_id': 'task',
        })
        self.assertEqual(session['start'], '2025-01-01T10:00:00.000000Z')
        self.assertEqual(load_records(self.root), {'sessions': [session], 'entries': [entry]})
        for kind, record in zip(('entries', 'sessions'), (entry, session)):
            self.assertRegex(record['id'], r'^[0-9a-f]{32}$')
            path = self.reporting / kind / f'{record["id"]}.json'
            self.assertEqual(json.loads(path.read_bytes()), record)
            self.assertEqual(record['v'], 1)

    def test_save_record_does_not_overwrite_a_supplied_creation_id(self):
        identity = 'a' * 32
        session = save_record(self.root, 'sessions', SESSION, new_id=identity)
        self.assertEqual(session['id'], identity)
        with self.assertRaisesRegex(ValueError, 'already in use'):
            save_record(self.root, 'sessions', SESSION, new_id=identity)
        self.assertEqual(load_records(self.root)['sessions'], [session])

    def test_concurrent_edits_require_the_current_revision(self):
        session = save_record(self.root, 'sessions', SESSION)
        start = Barrier(2)

        def edit(name):
            start.wait(timeout=5)
            try:
                return save_record(self.root, 'sessions', dict(session, task_id=name))
            except ValueError as exc:
                self.assertIn('has changed', str(exc))
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            saved = [record for record in pool.map(edit, ['One', 'Two']) if record is not None]
        self.assertEqual(len(saved), 1)
        self.assertNotEqual(saved[0]['revision'], session['revision'])
        self.assertEqual(load_records(self.root)['sessions'], saved)

    def test_tombstone_retains_fields_and_can_be_undone(self):
        session = save_record(self.root, 'sessions', SESSION | {'task_id': 'task'})
        toggle = {'id': session['id'], 'revision': session['revision'], 'deleted': True}
        deleted = save_record(self.root, 'sessions', toggle)
        self.assertEqual(load_records(self.root)['sessions'], [])
        self.assertEqual(load_records(self.root, include_deleted=True)['sessions'], [deleted])
        self.assertEqual(deleted['task_id'], 'task')
        with self.assertRaisesRegex(ValueError, 'has changed'):
            save_record(self.root, 'sessions', session)
        restored = save_record(self.root, 'sessions', dict(toggle, revision=deleted['revision'], deleted=False))
        self.assertEqual(load_records(self.root)['sessions'], [restored])
        self.assertEqual(restored['id'], session['id'])
        self.assertEqual(restored['task_id'], 'task')

    def test_conflicting_sync_copy_is_not_silently_ignored(self):
        session = save_record(self.root, 'sessions', SESSION)
        path = self.reporting / 'sessions' / f'{session["id"]}.sync-conflict-20251222-device.json'
        path.write_text(json.dumps(dict(session, task_id='second')))
        with self.assertRaisesRegex(ValueError, 'conflicting reporting file'):
            load_records(self.root)
        with self.assertRaisesRegex(ValueError, 'conflicting reporting file'):
            save_record(self.root, 'sessions', dict(session, task_id='third'))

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
            ('tasks', {'name': 'Task'}),
            ('sessions', dict(session, id='../activity')),
            ('sessions', dict(session, end=session['start'])),
            ('sessions', dict(session, start='2025-01-01T10:00:00+01:00')),
            ('sessions', dict(session, task_id='')),
            ('sessions', dict(session, tasks={'work': ''})),
            ('entries', {'ref': ['git', 'item']}),
        ):
            with self.subTest(kind=kind, record=record):
                with self.assertRaises(ValueError):
                    validate_record(kind, record)
                with self.assertRaises(ValueError):
                    save_record(self.root, kind, record)
        with self.assertRaisesRegex(ValueError, 'current revision'):
            save_record(self.root, 'sessions', SESSION | {'id': 'a' * 32})
        with self.assertRaisesRegex(ValueError, 'no longer exists'):
            save_record(self.root, 'sessions', SESSION | {'id': 'a' * 32, 'revision': 'stale'})
        self.assertFalse(self.reporting.exists())

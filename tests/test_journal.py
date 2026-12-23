import tempfile
import unittest
from pathlib import Path

from worklog.journal import Journal, events


class JournalTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'activity'
        self.writer = Journal(self.root, 'one.local')
        self.event = dict(v=1, machine='one.local', source='example', id='1',
                          type='edit', ts='2026-03-01T00:01:00+01:00')
        self.path = self.root / 'one.local' / '2026-02-28'

    def test_replay_and_devices(self):
        first = dict(self.event, duration=0)
        later = dict(self.event, id='2', ts='2026-03-01T00:01:00Z')
        self.writer.append([later, first, first])
        counts = self.writer.append([dict(first, duration=6), first])
        self.assertEqual(counts, {'updated': 1, 'duplicate': 1})
        self.assertEqual(len(self.path.read_text().splitlines()), 2)
        other = Journal(self.root, 'two')
        other.append([dict(first, machine='two', duration=7)])
        result = events(self.root)
        self.assertEqual([e['id'] for e in result], ['1', '2'])
        self.assertEqual(result[0]['duration'], 7)
        self.assertEqual(result[0]['ts'], '2026-02-28T23:01:00.000000Z')
        self.assertEqual(events(self.root, '2026-03-01'), result[1:])
        self.assertEqual(events(self.root, '2026-02'), result[:1])
        self.assertEqual(events(self.root, '2026', after=result[0]['ts'], before=result[1]['ts']),
                         result[:1])

    def test_replay_only_adds_details(self):
        for old, new, expected in (
                ({'data': {'repository_id': 9}}, {'data': {'repository_id': 9, 'repository': 'org/repo'}}, None),
                ({'data': {'title_matches': ['a'], 'category': 'x'}}, {'data': {'title': 'a b', 'category': 'y'}},
                 {'data': {'title_matches': ['a'], 'category': 'x', 'title': 'a b'}}),
                ({}, {'branch': 'topic', 'data': {'subject': 'a: b'}}, None),
                ({'branch': 'topic'}, {'branch': 'bob/repo:topic'}, None),
                ({'branch': 'topic', 'data': {'subject': 'a'}}, {'branch': 'renamed'}, 'duplicate')):
            with self.subTest(old=old, new=new):
                event = dict(self.event, id=str(old))
                self.writer.append([dict(event, **old)])
                known = expected == 'duplicate'
                self.assertEqual(self.writer.append([dict(event, **new)]), {'duplicate' if known else 'updated': 1})
                self.assertEqual(self.writer.append([dict(event, **old)]), {'duplicate': 1})
                result, = (row for row in events(self.root) if row['id'] == event['id'])
                expected = old if known else expected or new
                self.assertEqual({key: result.get(key) for key in ('branch', 'data')},
                                 {key: expected.get(key) for key in ('branch', 'data')})
        self.writer.append([dict(self.event, id='item', data={'item_number': 1})])
        with self.assertRaisesRegex(ValueError, 'conflicting'):
            self.writer.append([dict(self.event, id='item', data={'item_number': 2})])

    def test_partial_tail_and_corruption(self):
        self.writer.append([self.event])
        with self.path.open('ab') as stream:
            stream.write(b'{"ts":')
        self.assertEqual(len(events(self.root)), 1)
        self.writer.append([dict(self.event, id='2')])
        self.assertEqual(len(events(self.root)), 2)
        with self.path.open('ab') as stream:
            stream.write(b'invalid\n')
        with self.assertRaisesRegex(ValueError, ':3:'):
            self.writer.append([self.event])

    def test_invalid_batch(self):
        for bad in [dict(machine='../other'), dict(ts='2026-01-01'), dict(duration=True),
                    dict(duration=-1), dict(duration=float('nan')), dict(id=''), dict(v=2)]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.writer.append([self.event, dict(self.event, **bad)])
        self.assertFalse(self.root.exists())
        self.writer.append([self.event])
        with self.assertRaisesRegex(ValueError, 'conflicting'):
            self.writer.append([dict(self.event, project='unexpected')])

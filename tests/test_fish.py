import tempfile
import unittest
from pathlib import Path

from worklog.importers.fish import Fish


def entry(command, seconds=100):
    return f'- cmd: {command}\n  when: {seconds}\n'.encode()


class FishTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'history'
        self.fish = Fish(str(self.path))

    def poll(self, cursor=None):
        return list(self.fish.poll('desktop', cursor))

    def test_partial_tail_and_metadata(self):
        data = entry(r'git diff private\nmore') + b'  added_when: 101\n  paths:\n    - private\n'
        self.path.write_bytes(data + entry('private')[:-1])
        first, = self.poll()
        event, = first.events
        self.assertEqual(event['data'], {'program': 'git', 'args': 'diff private\nmore'})
        self.assertEqual(event['ts'], '1970-01-01T00:01:40+00:00')
        self.assertEqual(self.poll(first.cursor), [])
        self.path.write_bytes(data + entry('private') + entry('/private/bin/git') + entry('zed private'))
        second, = self.poll(first.cursor)
        self.assertEqual([e['data'] for e in second.events],
                         [{'program': 'private'}, {'program': '/private/bin/git'}, {'program': 'zed', 'args': 'private'}])
        # IDs do not contain unknown programs or arguments.
        self.assertEqual([e['id'] for e in second.events], ['desktop:100::1', 'desktop:100::2', 'desktop:100:zed:1'])

    def test_ties_resume_and_rewrite(self):
        repeated = b''.join(entry('make test', 100 + i // 2) for i in range(513))
        self.path.write_bytes(entry('git status', 99) + repeated)
        first, second = self.poll()
        self.assertEqual(self.poll(first.cursor), [second])
        self.assertEqual(self.poll(second.cursor), [])
        ids = {e['id'] for e in first.events + second.events}
        self.assertEqual(len(ids), 514)
        # Same inode, longer file, older timestamp appended after compaction.
        self.path.write_bytes(repeated + entry('git status', 99) + entry('ls', 90))
        replay = [e for batch in self.poll(second.cursor) for e in batch.events]
        self.assertEqual({e['id'] for e in replay[:-1]}, ids)
        self.assertNotIn(replay[-1]['id'], ids)

    def test_zero_time_is_consumed_but_not_logged(self):
        self.path.write_bytes(entry('git', 0))
        skipped, = self.poll()
        self.assertEqual(skipped.events, [])
        self.assertEqual(self.poll(skipped.cursor), [])
        self.path.write_bytes(entry('git', 0) + entry('git', 1))
        resumed, = self.poll(skipped.cursor)
        self.assertEqual(self.poll(), [resumed])
        self.assertEqual([e['id'] for e in resumed.events], ['desktop:1:git:1'])

    def test_bulk_import_is_consumed_but_not_logged(self):
        self.path.write_bytes(entry('ls', 5) * 21 + entry('ls', 6) * 20)
        batch, = self.poll()
        self.assertEqual({e['ts'][-14:] for e in batch.events}, {'00:00:06+00:00'})

    def test_malformed_interior(self):
        self.path.write_bytes(b'- cmd: private\n' + entry('git'))
        with self.assertRaisesRegex(ValueError, 'timestamp at byte 0'):
            self.poll()

import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


class CliTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.env = dict(os.environ, XDG_DATA_HOME=str(self.base / 'data'),
                        XDG_CONFIG_HOME=str(self.base / 'config'))
        self.root = self.base / 'data/worklog'
        self.config = self.base / 'config/worklog/config.toml'
        self.config.parent.mkdir(parents=True)
        self.spool = self.base / 'input'
        self.config.write_text(f'[importers.jsonl]\npath = "{self.spool}"\n')
        self.event = dict(ts='2026-02-01T10:11:12Z', source='editor', id='one', type='edit')
        self.spool.write_text(json.dumps(self.event) + '\n')

    def cli(self, *args, status=0):
        result = subprocess.run([sys.executable, '-m', 'worklog', *args, '--json'],
                                env=self.env, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, status, result.stderr)
        return [json.loads(line) for line in result.stdout.splitlines()]

    def test_preview_and_local_state(self):
        self.assertEqual(self.cli('import', '--dry-run')[0]['new'], 1)
        self.assertFalse(self.root.exists())
        self.root.mkdir(parents=True)
        target = self.base / 'journal'
        target.mkdir()
        (self.root / 'activity').symlink_to(target)
        self.assertEqual(self.cli('import', 'jsonl')[0]['new'], 1)
        self.assertEqual(self.cli('import')[0]['new'], 0)
        self.assertTrue((target / socket.gethostname() / '2026-02-01').exists())
        self.assertEqual(len(self.cli('events', '--date', '2026-02-01', '--source', 'editor')), 1)
        self.assertEqual(self.cli('events', '--source', 'other'), [])
        health = self.cli('status')[0]
        self.assertIn('success', health)
        self.assertNotIn('cursor', health)
        self.assertTrue((self.root / 'state/jsonl.json').exists())

    def test_partial_input_and_concurrent_imports(self):
        with self.spool.open('a') as stream:
            stream.write(json.dumps(dict(self.event, id='two')))
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(self.cli, ['import', 'import']))
        self.assertEqual(sum(r[0]['new'] for r in results), 1)
        with self.spool.open('a') as stream:
            stream.write('\n')
        self.assertEqual(self.cli('import')[0]['new'], 1)
        self.assertEqual(len(self.cli('events')), 2)

    def test_failure_isolation(self):
        self.config.write_text('[importers.activitywatch]\n' + self.config.read_text())
        self.assertEqual({s['name'] for s in self.cli('sources') if s['enabled']},
                         {'activitywatch', 'jsonl'})
        self.assertEqual(self.cli('import', status=1)[0]['new'], 1)
        self.assertEqual(self.cli('status')[0]['error'], 'NotImplementedError')

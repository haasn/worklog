import json
import os
import socket
import sqlite3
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
        self.history = self.base / 'history.jsonl'
        self.config.write_text(f'[importers.claude]\npath = "{self.history}"\n')
        self.prompt = dict(timestamp=1769904000000, sessionId='demo', display='hello')
        self.history.write_text(json.dumps(self.prompt) + '\n')

    def cli(self, *args, status=0):
        result = subprocess.run([sys.executable, '-m', 'worklog', *args, '--json'],
                                env=self.env, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, status, result.stderr)
        return [json.loads(line) for line in result.stdout.splitlines()]

    def test_enable_disable(self):
        self.config.unlink()
        self.env['CLAUDE_CONFIG_DIR'] = str(self.base)
        self.cli('enable', 'claude', status=1)
        self.cli('disable', 'claude', status=1)
        self.assertFalse(self.config.exists())
        self.cli('config', 'claude', 'enabled=true')
        self.assertFalse(self.root.exists())
        self.assertEqual(self.cli('import')[0]['new'], 1)
        self.cli('disable', 'claude')
        self.assertEqual(self.cli('import'), [])
        self.assertEqual(self.cli('import', 'claude')[0]['new'], 0)
        self.assertEqual(self.cli('import'), [])
        self.cli('config', 'claude', f'path={self.history}')
        self.env['CLAUDE_CONFIG_DIR'] = str(self.root)
        self.assertIn('enabled = false', self.config.read_text())
        self.assertEqual(self.cli('import', 'claude')[0]['new'], 0)
        self.cli('enable', 'claude')
        self.assertIn('enabled = true', self.config.read_text())
        self.assertEqual(self.cli('import')[0]['new'], 0)
        self.cli('config', 'pi', f'path={self.base}')
        self.assertEqual(self.cli('import', 'pi')[0]['new'], 0)

    def test_show_config_and_save_quietly(self):
        self.assertEqual(self.cli('config', 'gitlab', 'username=alice', 'instance=git.example.org'), [])
        self.assertEqual(self.cli('config', 'gitlab', 'interval=12h'), [])
        before = self.config.read_bytes()
        self.assertEqual(self.cli('config', 'gitlab'), [{'name': 'gitlab', 'settings': {
            'username': 'alice', 'instance': 'git.example.org', 'enabled': False, 'interval': '12h'}}])
        self.assertEqual(self.config.read_bytes(), before)
        self.cli('config', 'forgejo', status=1)

    def test_import_interval(self):
        self.cli('config', 'claude', 'interval=12h')
        state = self.root / 'state/claude.json'
        self.assertEqual(self.cli('import', '--dry-run')[0]['new'], 1)
        self.assertFalse(state.exists())
        self.assertEqual(self.cli('import')[0]['new'], 1)

        # Make the next poll due, then cause it to fail before reading any history.
        previous = json.loads(state.read_bytes())
        previous['attempt'] = '2000-01-01T00:00:00+00:00'
        state.write_text(json.dumps(previous))
        self.history.unlink()
        self.cli('import', status=1)
        failed = state.read_bytes()
        self.assertNotEqual(json.loads(failed)['attempt'], previous['attempt'])
        self.assertEqual(self.cli('import')[0]['skipped'], 'interval')
        self.assertEqual(self.cli('import', '--dry-run')[0]['skipped'], 'interval')
        self.history.write_text('')
        self.assertNotIn('skipped', self.cli('import', 'claude', '--dry-run')[0])
        self.assertEqual(state.read_bytes(), failed)
        self.assertNotIn('skipped', self.cli('import', 'claude')[0])
        self.assertNotIn('failed', json.loads(state.read_bytes()))

    def test_fish_default_and_compaction(self):
        history = self.base / 'data/fish/fish_history'
        history.parent.mkdir(parents=True)
        command = '- cmd: make test\n  when: 123\n'
        history.write_text('- cmd: ls\n  when: 100\n' + command)
        self.assertEqual(self.cli('import', 'fish')[0]['new'], 2)
        history.write_text(command + '- cmd: git status\n  when: 101\n')
        result = self.cli('import', 'fish')[0]
        self.assertEqual((result['new'], result['duplicate']), (1, 1))
        self.assertEqual(len(self.cli('events', '--source', 'fish')), 3)

    def test_rescan(self):
        history = self.base / 'fish_history'
        self.cli('config', 'fish', f'path={history}')
        history.write_text('- cmd: make test\n  when: 100\n')
        self.cli('import', 'fish')
        state = self.root / 'state/fish.json'
        before = state.read_bytes()
        history.write_text(history.read_text() + '- cmd: zed .\n  when: 101\n')
        self.cli('import', '--rescan', status=2)
        preview, = self.cli('import', 'fish', '--rescan', '--dry-run')
        self.assertEqual((preview['new'], preview['duplicate']), (1, 1))
        self.assertEqual(state.read_bytes(), before)
        self.assertEqual(len(self.cli('events', '--source', 'fish')), 1)
        result, = self.cli('import', 'fish', '--rescan')
        self.assertEqual((result['new'], result['duplicate']), (1, 1))
        resumed, = self.cli('import', 'fish')
        self.assertEqual((resumed['new'], resumed['duplicate']), (0, 0))

    def test_zed_history_resume_and_replay(self):
        path = self.base / 'data/zed/db/0-stable/db.sqlite'
        path.parent.mkdir(parents=True)
        db = sqlite3.connect(path)
        self.addCleanup(db.close)
        with db:
            db.execute('CREATE TABLE command_invocations (id INTEGER PRIMARY KEY, '
                       'command_name TEXT, user_query TEXT, last_invoked INTEGER)')
            db.execute("INSERT INTO command_invocations VALUES (1, ':write', 'private input', 100)")
        self.assertEqual(self.cli('import', 'zed')[0]['new'], 1)
        self.assertEqual(self.cli('import', 'zed')[0]['new'], 0)
        with db:
            db.execute("INSERT INTO command_invocations VALUES (2, ':write', 'private input', 99)")
        self.assertEqual(self.cli('import', 'zed')[0]['new'], 1)
        (self.root / 'state/zed.json').unlink()
        self.assertEqual(self.cli('import', 'zed')[0]['duplicate'], 2)
        stored = self.cli('events', '--source', 'zed')
        self.assertEqual([(e['type'], e['ts']) for e in stored],
                         [('editor.command', '1970-01-01T00:01:39.000000Z'),
                          ('editor.command', '1970-01-01T00:01:40.000000Z')])
        self.assertEqual([e['data'] for e in stored], [{'command': ':write'}] * 2)

    def test_enable_activitywatch(self):
        self.cli('config', 'activitywatch', 'path=unexpected-path', status=1)
        self.assertEqual(self.cli('config', 'activitywatch', 'enabled=true'), [])
        self.assertFalse(self.root.exists())

    def test_git_default_root(self):
        self.env['HOME'] = str(self.base)
        log = self.base / 'dev/project/.git/logs/HEAD'
        log.parent.mkdir(parents=True)
        log.write_text(f'{"0" * 40} {"1" * 40} A <a@example.org> 100 +0000\tcheckout: moving from main to example\n')
        self.assertEqual(self.cli('import', 'git')[0]['new'], 1)
        event, = self.cli('events', '--source', 'git')
        self.assertEqual((event['project'], event['type']), ('project', 'git.checkout'))

    def test_event_selectors(self):
        path = self.root / 'activity/desktop/2026-03-01'
        path.parent.mkdir(parents=True)
        event = dict(v=1, machine='desktop', ts='2026-03-01T12:00:00Z', source='activitywatch',
                     id='1', type='window.focus', data=dict(category='media', title_matches=['one', 'two']))
        path.write_text(json.dumps(event) + '\n')
        args = ('events', '--machine=desktop', '--type=window.*', '--where=data.title_matches=t*')
        self.assertEqual(len(self.cli(*args, '--category=editor', '--category=media')), 1)
        self.assertEqual(self.cli(*args, '--category=editor'), [])
        self.assertEqual(self.cli(*args, '--project=*'), [])
        self.cli('events', '--where=bad', status=2)

    def test_event_dates(self):
        self.cli('import')
        self.assertEqual(len(self.cli('events', '--date=2026', '--after', '2026-02-01T01:00+01:00')), 1)
        self.assertEqual(self.cli('events', '--date=2026-02', '--before', '2026-02-01'), [])
        self.cli('events', '--date=2026-02-29', status=2)
        self.cli('events', '--after=2026-02-02', '--before=2026-02-01', status=2)

    def test_preview_and_local_state(self):
        self.assertEqual(self.cli('import', '--dry-run')[0]['new'], 1)
        self.assertFalse(self.root.exists())
        self.root.mkdir(parents=True)
        target = self.base / 'journal'
        target.mkdir()
        (self.root / 'activity').symlink_to(target)
        self.assertEqual(self.cli('import', 'claude')[0]['new'], 1)
        self.assertEqual(self.cli('import')[0]['new'], 0)
        self.assertTrue((target / socket.gethostname() / '2026-02-01').exists())
        self.assertEqual(len(self.cli('events', '--date', '2026-02-01', '--source', 'claude')), 1)
        self.assertEqual(self.cli('events', '--source', 'other'), [])
        health = self.cli('status')[0]
        self.assertIn('success', health)
        self.assertNotIn('cursor', health)
        self.assertTrue((self.root / 'state/claude.json').exists())

    def test_partial_input_and_concurrent_imports(self):
        with self.history.open('a') as stream:
            stream.write(json.dumps(dict(self.prompt, timestamp=self.prompt['timestamp'] + 1)))
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(self.cli, ['import', 'import']))
        self.assertEqual(sum(r[0]['new'] for r in results), 1)
        with self.history.open('a') as stream:
            stream.write('\n')
        self.assertEqual(self.cli('import')[0]['new'], 1)
        self.assertEqual(len(self.cli('events')), 2)

    def test_failure_isolation(self):
        self.config.write_text(f'[importers.fish]\npath = "{self.base}/missing"\n' + self.config.read_text())
        self.assertEqual({s['name'] for s in self.cli('sources') if s['enabled']},
                         {'fish', 'claude'})
        self.assertEqual(self.cli('import', status=1)[0]['new'], 1)
        self.assertEqual(self.cli('status')[0]['error'], 'FileNotFoundError')

import json
import tempfile
import unittest
from pathlib import Path

from worklog.config import Config
from worklog.journal import Journal, events
from worklog.runner import run


def append(path, *rows):
    with path.open('a') as stream:
        for row in rows:
            stream.write(json.dumps(row) + '\n')


class AgentTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.history = self.root / 'history.jsonl'
        self.sessions = self.root / 'sessions'
        self.config = Config(self.root, 'desktop', {
            'claude': {'path': str(self.history)}, 'pi': {'path': str(self.sessions)}})
        self.journal = Journal(self.root / 'activity', 'desktop')

    def poll(self, name):
        return run(self.config, name, self.journal)

    def tearDown(self):
        for folder in ('activity', 'state'):
            for path in (self.root / folder).rglob('*'):
                if path.is_file():
                    self.assertNotIn('private', path.read_text())

    def test_claude_tied_timestamps_and_partial_tail(self):
        prompt = dict(project='/code/a', timestamp=1234, sessionId='s', display='private',
                      pastedContents={'1': 'private'})
        append(self.history, prompt)
        with self.history.open('a') as stream:
            stream.write(json.dumps(dict(prompt, display='/private')))
        self.assertEqual(self.poll('claude'), {'new': 1})
        with self.history.open('a') as stream:
            stream.write('\n')
        self.assertEqual(self.poll('claude'), {'new': 1})
        self.assertEqual(self.poll('claude'), {})
        first, second = events(self.root / 'activity')
        self.assertEqual(first['ts'], '1970-01-01T00:00:01.234000Z')
        self.assertEqual(first['data'], {'cwd': '/code/a'})
        self.assertEqual([first['type'], second['type']], ['agent.prompt', 'agent.command'])
        (self.root / 'state/claude.json').unlink()
        self.assertEqual(self.poll('claude'), {'duplicate': 2})

    def test_pi_fork_and_resumed_session(self):
        folder = self.sessions / 'project'
        folder.mkdir(parents=True)
        header = dict(type='session', id='s', cwd='/code/b', timestamp='2026-03-01T00:00:00Z')
        prompt = dict(type='message', id='1', timestamp='2026-03-01T00:01:00Z',
                      message=dict(role='user', content='private'))
        old = folder / 'old.jsonl'
        append(old, header, prompt, dict(prompt, id='2', message=dict(role='toolResult')),
               dict(prompt, id='3', message=dict(role='assistant')), dict(type='custom_message'))
        self.assertEqual(self.poll('pi'), {'new': 1})
        fork = dict(header, id='fork', parentSession='old', timestamp='2026-03-01T00:02:00Z')
        append(folder / 'fork.jsonl', fork, prompt,
               dict(prompt, id='4', timestamp='2026-03-01T00:03:00Z',
                    message=dict(role='user', content=[dict(type='text', text='/private')])))
        append(old, dict(prompt, id='5', timestamp='2026-03-01T00:04:00Z',
                         message=dict(role='bashExecution', command='private', output='private')))
        self.assertEqual(self.poll('pi'), {'new': 2})
        self.assertEqual(self.poll('pi'), {})
        result = events(self.root / 'activity')
        self.assertEqual([e['type'] for e in result], ['agent.prompt', 'agent.command', 'agent.command'])
        self.assertTrue(all(e['data'] == {'cwd': '/code/b'} for e in result))

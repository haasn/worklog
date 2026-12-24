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

    def test_claude_tied_timestamps_and_partial_tail(self):
        prompt = dict(project='/code/a', timestamp=1234, sessionId='s', display='fix it',
                      pastedContents={'1': 'private'})
        append(self.history, prompt)
        with self.history.open('a') as stream:
            stream.write(json.dumps(dict(prompt, display='/plan TOKEN=private')))
        self.assertEqual(self.poll('claude'), {'new': 1})
        with self.history.open('a') as stream:
            stream.write('\n')
        self.assertEqual(self.poll('claude'), {'new': 1})
        self.assertEqual(self.poll('claude'), {})
        first, second = events(self.root / 'activity')
        self.assertEqual(first['ts'], '1970-01-01T00:00:01.234000Z')
        self.assertEqual(first['data'], {'cwd': '/code/a', 'text': 'fix it'})
        self.assertEqual(second['data']['text'], '/plan TOKEN=***')
        self.assertEqual([first['type'], second['type']], ['agent.prompt', 'agent.command'])
        (self.root / 'state/claude.json').unlink()
        self.assertEqual(self.poll('claude'), {'duplicate': 2})

    def test_claude_reads_several_directories(self):
        prompt = dict(project='/code/a', timestamp=1234, sessionId='s', display='fix it')
        folders = [self.root / name for name in ('missing', 'one', 'two')]
        for number, folder in enumerate(folders[1:]):
            folder.mkdir()
            append(folder / 'history.jsonl', dict(prompt, timestamp=number))
        self.config.options['claude']['path'] = [str(folder) for folder in folders]
        with self.assertRaises(FileNotFoundError):
            self.poll('claude')
        self.assertEqual(len(events(self.root / 'activity')), 2)
        self.config.options['claude']['path'] = [str(folder) for folder in folders[1:]]
        self.assertEqual(self.poll('claude'), {})
        append(folders[1] / 'history.jsonl', dict(prompt, timestamp=5))
        self.assertEqual(self.poll('claude'), {'new': 1})

    def test_claude_transcript_tells_the_place_of_an_input(self):
        folder = self.root / 'projects/any'
        folder.mkdir(parents=True)
        def message(second, cwd, branch, **fields):
            return dict(timestamp=f'1970-01-01T00:{second // 60:02d}:{second % 60:02d}Z', cwd=cwd, gitBranch=branch, **fields)
        inputs = [dict(project='/a', timestamp=second * 1000, sessionId='s', display='go') for second in (10, 100, 200, 3000)]
        append(self.history, *inputs, dict(inputs[0], sessionId='gone'), dict(inputs[0], sessionId='../any/s'))
        self.assertEqual(self.poll('claude'), {'new': 6})
        append(folder / 's.jsonl', dict(type='mode', gitBranch='x'), message(11, '/a', 'topic'), message(100, '/b', 'other', isSidechain=True),
               message(101, '/b', 'main'), message(199, '/b/c', 'HEAD'))
        (self.root / 'state/claude.json').unlink()
        self.assertEqual(self.poll('claude'), {'duplicate': 3, 'updated': 3})
        found = [(e.get('branch'), e['data'].get('current_dir')) for e in events(self.root / 'activity') if ':s:' in e['id'] and '/s:' not in e['id']]
        self.assertEqual(found, [('topic', None), ('main', '/b'), (None, '/b/c'), (None, None)])

    def test_pi_fork_and_resumed_session(self):
        folder = self.sessions / 'project'
        folder.mkdir(parents=True)
        header = dict(type='session', id='s', cwd='/code/b', timestamp='2026-03-01T00:00:00Z')
        prompt = dict(type='message', id='1', timestamp='2026-03-01T00:01:00Z',
                      message=dict(role='user', content='fix it'))
        old = folder / 'old.jsonl'
        append(old, header, prompt, dict(prompt, id='2', message=dict(role='toolResult')),
               dict(prompt, id='3', message=dict(role='assistant')), dict(type='custom_message'))
        self.assertEqual(self.poll('pi'), {'new': 1})
        fork = dict(header, id='fork', parentSession='old', timestamp='2026-03-01T00:02:00Z')
        append(folder / 'fork.jsonl', fork, prompt,
               dict(prompt, id='4', timestamp='2026-03-01T00:03:00Z',
                    message=dict(role='user', content=[dict(type='text', text='/plan')])))
        append(old, dict(prompt, id='5', timestamp='2026-03-01T00:04:00Z',
                         message=dict(role='bashExecution', command='make', output='private')))
        self.assertEqual(self.poll('pi'), {'new': 2})
        self.assertEqual(self.poll('pi'), {})
        result = events(self.root / 'activity')
        self.assertEqual([e['type'] for e in result], ['agent.prompt', 'agent.command', 'agent.command'])
        self.assertEqual([e['data'] for e in result],
                         [{'cwd': '/code/b', 'text': text} for text in ('fix it', '/plan', '!make')])

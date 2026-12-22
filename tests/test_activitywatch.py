import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from worklog.config import Config
from worklog.importers import activitywatch as aw
from worklog.journal import Journal, events
from worklog.runner import run


def row(number, second, **data):
    return dict(id=number, timestamp=f'2026-03-01T10:00:{second:02d}.123456789Z',
                duration=0.5, data=data)


class ActivityWatchTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config = Config(self.root, 'desktop', {'activitywatch': {}})
        self.journal = Journal(self.root / 'activity', 'desktop')
        self.buckets = {
            'private-window': dict(type='currentwindow', hostname='desktop'),
            'idle': dict(type='afkstatus', hostname='desktop'),
            'remote': dict(type='currentwindow', hostname='other'),
            'synced-copy': dict(type='currentwindow', hostname='desktop'),
            'browser': dict(type='web.tab.current', hostname='desktop'),
        }
        self.windows = [row(1, 1, title='private title', app='konsole'),
                        row(2, 2, app='private/game', url='private URL')]
        self.idle = [row(1, 1, status='not-afk')]
        self.enterContext(patch.object(aw.ActivityWatch, '_get', side_effect=self.get))
        self.enterContext(patch.object(aw, 'PAGE_SIZE', 3))

    def get(self, path, limit=None, start=None, end=None):
        if not path:
            return self.buckets
        rows = {'private-window/events': self.windows, 'idle/events': self.idle}[path]
        result = []
        for item in reversed(rows):
            if end and item['timestamp'] > end:
                continue
            if start and item['timestamp'] < start:
                continue
            result.append(dict(item, duration=0) if item['timestamp'] == end else item)
        return result[:limit]

    def collect(self):
        return run(self.config, 'activitywatch', self.journal)

    def test_redaction_and_independent_heartbeats(self):
        self.assertEqual(self.collect()['new'], 3)
        self.windows[-1]['duration'] = 1.5
        self.idle[0]['duration'] = 4
        self.idle.append(row(2, 5, status='afk'))
        counts = self.collect()
        self.assertEqual((counts['updated'], counts['new']), (2, 1))
        stored = events(self.journal.directory.parent)
        self.assertEqual({e['type'] for e in stored}, {'window.focus', 'desktop.active', 'desktop.idle'})
        self.assertEqual([e['data'] for e in stored if 'data' in e], [{'category': 'terminal', 'app': 'konsole'}])
        self.assertEqual(stored[-2]['duration'], 1.5)
        for path in self.root.rglob('*'):
            if path.is_file():
                self.assertNotRegex(path.read_text(), 'private|title|URL')

    def test_app_categories(self):
        apps = ['mpv', 'plplay', 'steam_app_123456', 'steam_app_123456-private', 'dev.zed.Zed']
        self.windows = [row(i, i, app=app, title='private') for i, app in enumerate(apps)]
        self.collect()
        focus = [e for e in events(self.journal.directory.parent) if e['type'] == 'window.focus']
        self.assertEqual([e.get('data', {}).get('category') for e in focus],
                         ['media', 'media', 'game', None, 'editor'])
        self.assertEqual([e.get('data', {}).get('app') for e in focus],
                         ['mpv', 'plplay', None, None, 'dev.zed.Zed'])
        self.assertNotRegex(json.dumps(focus), 'private|steam_app')

    def test_title_allowlist(self):
        self.config.enabled['activitywatch']['title_regex'] = r'(?i)\b(project|example\.org)\b|(?=private)'
        self.windows = [row(1, 1, app='mpv', title='private Project (example.org) Project'),
                        row(2, 2, app='steam_app_123', title='Project private'),
                        row(3, 3, app='private/app', title='private exampleXorg')]
        self.collect()
        focus = [e for e in events(self.journal.directory.parent) if e['type'] == 'window.focus']
        self.assertEqual(focus[0]['data'], {'category': 'media', 'app': 'mpv', 'title_matches': ['Project', 'example.org']})
        self.assertEqual(focus[1]['data'], {'category': 'game'})
        self.assertNotIn('data', focus[2])
        for path in self.root.rglob('*'):
            if path.is_file():
                self.assertNotIn('private', path.read_text())
        self.assertNotIn('Project', (self.root / 'state/activitywatch.json').read_text())
        with self.assertRaisesRegex(ValueError, 'invalid ActivityWatch title_regex'):
            aw.ActivityWatch(title_regex='[')

    def test_classification_is_frozen_on_replay(self):
        observe = aw._observation

        def without_app(*args):
            event = observe(*args)
            event.get('data', {}).pop('app', None)
            return event

        with patch.object(aw, '_observation', without_app):
            self.collect()
        (self.root / 'state/activitywatch.json').unlink()
        with patch.dict(aw._CATEGORIES, {'private/game': 'game'}, clear=True):
            self.windows[-1]['duration'] = 1.5
            self.assertEqual(self.collect()['updated'], 2)
        focus = [e for e in events(self.journal.directory.parent) if e['type'] == 'window.focus']
        self.assertEqual(focus[0]['data'], {'category': 'terminal', 'app': 'konsole'})
        self.assertNotIn('data', focus[1])
        self.assertEqual(focus[1]['duration'], 1.5)

    def test_tied_pages_and_interruption(self):
        self.collect()
        self.windows.extend(row(i, i // 4 + 2) for i in range(3, 17))
        original = self.get

        def fail(path, **params):
            if 'end' in params:
                raise OSError('offline')
            return original(path, **params)

        with patch.object(aw.ActivityWatch, '_get', side_effect=fail):
            with self.assertRaises(OSError):
                self.collect()
        self.collect()
        stored = events(self.journal.directory.parent)
        self.assertEqual(len(stored), 17)
        self.assertTrue(all(e['duration'] == 0.5 for e in stored))
        self.assertEqual(self.collect()['new'], 0)
        (self.root / 'state/activitywatch.json').unlink()
        self.assertEqual(self.collect()['duplicate'], 17)

    def test_invalid_status_is_not_echoed(self):
        self.idle[0]['data']['status'] = 'private'
        with self.assertRaisesRegex(ValueError, '^invalid ActivityWatch response$'):
            self.collect()
        state = (self.root / 'state/activitywatch.json').read_text()
        self.assertNotIn('private', state)
        self.assertEqual(json.loads(state)['error'], 'ValueError')

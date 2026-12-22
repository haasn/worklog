import json
import os
import subprocess
import sys
import unittest
from datetime import datetime
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch

from worklog.gui.server import GuiServer
from worklog.journal import Journal
from worklog.report import engine


class GuiApiTest(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, XDG_CONFIG_HOME=str(base / 'config'), XDG_DATA_HOME=str(base / 'data')))
        self.root = base / 'data/worklog'
        self.config = base / 'config/worklog/config.toml'
        self.config.parent.mkdir(parents=True)
        self.config.write_text("# preserve the config\n[report]\ntimezone = 'Asia/Tokyo'\nrounding = '4m'\n")
        self.activity = self.root / 'activity'
        Journal(self.activity, 'one').append([
            {'v': 1, 'source': 'git', 'id': 'first', 'machine': 'one', 'type': 'git.commit',
             'ts': '2025-01-31T14:59:00Z', 'project': 'example', 'duration': 120}])
        Journal(self.activity, 'two').append([
            {'v': 1, 'source': 'fish', 'id': 'later', 'machine': 'two', 'type': 'shell.command',
             'ts': '2025-02-01T04:00:00Z', 'project': 'other'}])
        self.server = self.enterContext(GuiServer())
        thread = Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.01})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)

    def request(self, path, body=None, *, status=200):
        with_header = {'Origin': self.server.url, 'Content-Type': 'application/json'}
        conn = HTTPConnection(*self.server.server_address, timeout=5)
        try:
            if body is None:
                conn.request('GET', f'/api/{path}')
            else:
                conn.request('POST', f'/api/{path}', json.dumps(body), with_header)
            response = conn.getresponse()
            self.assertEqual(response.getheader('Content-Type'), 'application/json')
            result = json.loads(response.read())
            self.assertEqual(response.status, status, result.get('error'))
            return result
        finally:
            conn.close()

    def test_state_period_and_filters_use_whole_session_accounting(self):
        with patch('worklog.report.service.datetime', wraps=datetime) as clock:
            clock.now.side_effect = lambda zone: datetime.fromisoformat('2025-01-31T16:00:00Z').astimezone(zone)
            state = self.request('state?group_by=day,source&project=ex*')
        self.assertEqual(state['summary']['period'], {'start': '2025-02-01', 'end_exclusive': '2025-03-01',
                                                     'timezone': 'Asia/Tokyo'})
        row, = state['summary']['rows']
        session, = state['sessions']
        self.assertEqual(row['group'], {'day': '2025-02-01', 'source': 'git'})
        self.assertEqual(row['session_ids'], [session['id']])
        self.assertEqual((row['actual_seconds'], row['rounded_seconds']), (60, 120))
        self.assertEqual((session['actual_seconds'], session['rounded_seconds']), (120, 240))
        full = self.request('state?date=all')
        self.assertEqual(len(full['sessions']), 2)
        self.assertIsNone(full['summary']['period']['start'])
        self.assertIsNone(full['summary']['period']['end_exclusive'])
        self.assertEqual(self.request('state?after=2025-02-01&before=2025-02-02')['summary']['totals'],
                         state['summary']['totals'])
        self.assertIn('invalid report group_by', self.request('state?group_by=unknown', status=400)['error'])
        self.assertFalse((self.root / 'reporting').exists())

    def test_selectors_use_full_journal_and_scope_values_by_literal_project(self):
        data = {'cwd': '/home/user/dev/example/src', 'repository': 'team/example',
                'ui': {'tags': ['Linux', 2, True, None, {'ignored': 'value'}]},
                'large': 'x' * 257, 'many': list(range(101))}
        Journal(self.activity, 'two').append([
            {'v': 1, 'source': 'claude', 'id': 'historic', 'machine': 'two', 'type': 'agent.prompt',
             'ts': '2024-01-01T00:00:00Z', 'branch': 'main', 'data': data},
            {'v': 1, 'source': 'pi', 'id': 'literal', 'machine': 'two', 'type': 'agent.prompt',
             'ts': '2024-01-01T00:00:01Z', 'project': 'example[1]', 'branch': 'topic'},
        ])
        with patch('worklog.report.service.ReportService._account', side_effect=AssertionError):
            full = self.request('selectors')['values']
            scoped = self.request('selectors?project=example&date=2099&source=fish')['values']
            literal = self.request('selectors?project=example%5B1%5D')['values']
            glob = self.request('selectors?project=ex%2A')['values']
        self.assertEqual(full['project'], ['example', 'example[1]', 'other'])
        self.assertEqual(full['branch'], ['main', 'topic'])
        self.assertEqual(full['source'], ['claude', 'fish', 'git', 'pi'])
        self.assertEqual(scoped, {
            'project': full['project'], 'branch': ['main'], 'repository': ['team/example'],
            'machine': ['one', 'two'], 'source': ['claude', 'git'], 'type': ['agent.prompt', 'git.commit'],
            'data.cwd': [data['cwd']], 'data.repository': ['team/example'],
            'data.ui.tags': ['2', 'Linux', 'True'], 'data.large': [],
            'data.many': sorted(map(str, range(100))),
        })
        self.assertEqual(literal['branch'], ['topic'])
        self.assertEqual(glob, dict.fromkeys(('branch', 'repository', 'machine', 'source', 'type'), [])
                         | {'project': full['project']})
        self.assertFalse((self.root / 'reporting').exists())

    def test_curating_projects_does_not_change_selectors_or_accounting(self):
        Journal(self.activity, 'one').append([
            {'v': 1, 'source': 'pi', 'id': 'literal', 'machine': 'one', 'type': 'agent.prompt',
             'ts': '2025-02-01T04:05:00Z', 'data': {'cwd': '/home/user/dev/example[1]'}},
        ])
        task = self.request('tasks', {'name': 'Maintenance', 'project': 'example[1]'})
        rule = self.request('rules', {'task_id': task['id'], 'match': {'source': 'pi'}})
        query = 'state?date=all'
        self.assertIn('observed project', self.request('projects', {'name': 'example*'}, status=400)['error'])
        with patch.object(engine, 'build', wraps=engine.build) as build:
            initial = self.request(query)
            self.assertEqual(initial['records']['projects'], [])
            body = {'name': 'example[1]'}
            selected = self.request('projects', body)
            self.assertIn('already', self.request('projects', body, status=400)['error'])
            self.assertEqual(self.request(query)['records']['projects'], [selected])
            literal = self.request(f'{query}&project=example%5B%5B%5D1%5D')
            session, = literal['sessions']
            self.assertEqual(session['task_id'], task['id'])
            removal = {'id': selected['id'], 'revision': selected['revision'], 'deleted': True}
            removed = self.request('projects', removal)
            self.assertNotEqual(removed['revision'], selected['revision'])
            self.assertEqual(self.request(query), initial)
            self.assertEqual(initial['records']['rules'], [rule])
            self.assertEqual(self.request('selectors')['values']['project'], ['example', 'example[1]', 'other'])
            restored = self.request('projects', body)
            self.assertEqual(restored['id'], selected['id'])
            self.assertIn('has changed', self.request('projects', removal, status=400)['error'])
            self.assertEqual(self.request(query)['records']['projects'], [restored])
            self.assertEqual(build.call_count, 1)

    def test_report_edit_and_undo(self):
        project = self.request('edit/projects?date=all', {'name': 'Example', 'match': [
            {'field': 'project', 'value': 'example'}]})
        row, = [row for row in project['report']['summary']['rows'] if row['project_id']]
        self.assertEqual((row['group']['project'], row['actual_seconds']), ('Example', 120))
        session = self.request('report?date=all&project=Example')['sessions'][0]
        self.assertEqual(self.request(f'session?id={session["id"]}')['entries'][0]['ref'], ['git', 'first'])
        self.assertEqual(self.request('match', {'match': [{'field': 'source', 'value': 'fish'}]})['count'], 1)
        self.assertEqual(self.request('values?field=project&search=OTH')['values'], [{'value': 'other', 'count': 1}])
        undo = project['undo']
        self.assertEqual(self.request(f'edit/{undo["action"]}?date=all', undo['body'])['report']['projects'], [])
        self.assertIn('unknown', self.request('edit/unknown', {}, status=400)['error'])

    def test_cli_and_http_export_the_same_summary(self):
        self.request('edit/projects', {'name': 'Example', 'match': [{'field': 'project', 'value': 'ex*'}]})
        expected = self.request('report?after=2025-02-01&before=2025-02-02&group_by=day,source&project=Example')
        self.assertEqual(expected['summary']['totals']['actual_seconds'], 60)
        command = [sys.executable, '-m', 'worklog', 'report', '--after', '2025-02-01', '--before', '2025-02-02',
                   '--group-by', 'day,source', '--where', 'project=Example', '--json']
        cli = subprocess.run(command, check=True, capture_output=True, text=True, timeout=5)
        self.assertEqual(json.loads(cli.stdout), expected['summary'])

    def test_record_previews_save_and_decision_undo(self):
        journal_bytes = {p: p.read_bytes() for p in self.activity.glob('*/*')}
        body = {'name': 'Maintenance', 'color': '#a0B1c2'}
        preview = self.request('tasks?preview=1&date=all', body)
        self.assertEqual(preview['records']['tasks'][0]['name'], body['name'])
        self.assertFalse((self.root / 'reporting').exists())
        task = self.request('tasks', body)
        self.assertRegex(task['id'], r'^[0-9a-f]{32}$')
        stale_edit = dict(task, revision='old revision')
        for endpoint in ('tasks?preview=1', 'tasks'):
            self.assertIn('has changed', self.request(endpoint, stale_edit, status=400)['error'])

        rule_body = {'task_id': task['id'], 'match': {'project': 'ex*', 'source': 'git'}}
        preview = self.request('rules?preview=1&date=all', rule_body)
        self.assertEqual(preview['summary']['rows'][0]['task_id'], task['id'])
        self.assertEqual(self.request('state?date=all')['records']['rules'], [])
        rule = self.request('rules', rule_body)
        self.assertEqual(self.request('state?date=all')['records']['rules'], [rule])
        self.assertIn('referenced task', self.request('rules', dict(rule_body, task_id='f' * 32), status=400)['error'])

        original = self.request('state?date=all')
        session = original['sessions'][0]
        decision = {'action': 'exclude', 'start': session['start'], 'end': session['end'],
                    'refs': [[event['source'], event['id']] for event in session['evidence']]}
        for endpoint in ('decisions?preview=1', 'decisions'):
            bogus = dict(decision, refs=[['git', 'missing']])
            self.assertIn('decision evidence', self.request(endpoint, bogus, status=400)['error'])
        preview = self.request('decisions?preview=1&date=all', decision)
        self.assertEqual(preview['summary']['totals']['excluded_seconds'], 120)
        self.assertEqual(self.request('state?date=all'), original)
        saved = self.request('decisions', decision)
        changed = self.request('state?date=all')
        self.assertEqual(changed['summary'], preview['summary'])
        self.assertEqual(changed['records']['decisions'], [saved])

        undo = {'id': saved['id'], 'revision': saved['revision'], 'deleted': True}
        self.assertEqual(self.request('decisions?preview=1&date=all', undo), original)
        self.assertEqual(self.request('state?date=all'), changed)
        tombstone = self.request('decisions', undo)
        self.assertNotEqual(tombstone['revision'], saved['revision'])
        self.assertEqual(self.request('state?date=all'), original)
        self.assertEqual({p: p.read_bytes() for p in self.activity.glob('*/*')}, journal_bytes)

    def test_settings_preview_save_and_expected_policy(self):
        original = self.request('state?date=all')
        old = self.config.read_bytes()
        settings = {'policy': dict(original['policy'], rounding='0m'), 'expected': original['policy']}
        preview = self.request('settings?preview=1&date=all', settings)
        self.assertEqual(preview['summary']['totals']['rounded_seconds'], 120)
        self.assertEqual(self.config.read_bytes(), old)
        self.assertEqual(self.request('state?date=all'), original)
        self.assertEqual(self.request('settings', settings), settings['policy'])
        self.assertEqual(self.request('state?date=all'), preview)
        self.assertIn(b'# preserve the config', self.config.read_bytes())
        for endpoint in ('settings?preview=1', 'settings'):
            self.assertIn('has changed', self.request(endpoint, settings, status=400)['error'])

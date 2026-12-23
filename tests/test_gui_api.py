import json
import os
import subprocess
import sys
import unittest
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch

from worklog.gui.server import GuiServer
from worklog.journal import Journal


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

    project = {'changes': [{'table': ['project', 'demo'], 'value': {'name': 'Example', 'project': 'ex'}, 'expected': None}]}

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

    def test_report_edit_and_undo(self):
        project = self.request('edit/config?date=all', self.project)
        row, = [row for row in project['report']['summary']['rows'] if row['project_id']]
        self.assertEqual((row['group']['project'], row['actual_seconds']), ('Example', 120))
        session = self.request('report?date=all&project=Example')['sessions'][0]
        self.assertEqual(self.request(f'session?id={session["id"]}')['entries'][0]['ref'], ['git', 'first'])
        self.assertEqual(self.request('match', {'patterns': {'source': ['fish']}})['count'], 1)
        self.assertEqual(self.request('values?field=project&search=OTH')['values'], [{'value': 'other', 'count': 1}])
        undo = project['undo']
        self.assertEqual(self.request(f'edit/{undo["action"]}?date=all', undo['body'])['report']['projects'], [])
        self.assertIn('unknown', self.request('edit/unknown', {}, status=400)['error'])

    def test_cli_and_http_export_the_same_summary(self):
        self.request('edit/config', self.project)
        expected = self.request('report?after=2025-02-01&before=2025-02-02&group_by=day,source&project=Example')
        self.assertEqual(expected['summary']['totals']['actual_seconds'], 60)
        command = [sys.executable, '-m', 'worklog', 'report', '--after', '2025-02-01', '--before', '2025-02-02',
                   '--group-by', 'day,source', '--where', 'project=Example', '--json']
        cli = subprocess.run(command, check=True, capture_output=True, text=True, timeout=5)
        self.assertEqual(json.loads(cli.stdout), expected['summary'])

    def test_settings_keep_the_rest_of_the_config(self):
        before = self.request('report?date=all')['config']['report']
        body = {'changes': [{'table': ['report'], 'value': dict(before, rounding='0m'), 'expected': before}]}
        changed = self.request('edit/config?date=all', body)
        self.assertEqual(changed['report']['policy']['rounding'], '0m')
        self.assertIn(b'# preserve the config', self.config.read_bytes())
        self.assertIn('has changed', self.request('edit/config', body, status=400)['error'])
        undone = self.request('edit/config?date=all', changed['undo']['body'])
        self.assertEqual(undone['report']['config']['report'], before)

    def test_sources_can_be_edited_without_exposing_tokens(self):
        self.config.with_name('secrets.toml').write_text('[tokens.github]\n"github.com" = "SENTINEL"\n')
        self.config.with_name('secrets.toml').chmod(0o600)
        report = self.request('report?date=all')
        source, = [row for row in report['config']['sources'] if row['name'] == 'github']
        self.assertEqual((source['value'], source['token']), (None, True))
        self.assertNotIn('SENTINEL', json.dumps(report))
        change = {'table': ['source', 'github'], 'value': {'username': 'alice', 'enabled': False}, 'expected': None}
        self.request('edit/config', {'changes': [change]})
        self.assertIn('[source.github]', self.config.read_text())
        invalid = {'table': ['source', 'github'], 'value': {'username': 'not valid'}, 'expected': change['value']}
        self.assertIn('username', self.request('edit/config', {'changes': [invalid]}, status=400)['error'])

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from worklog.journal import Journal
from worklog.report import workspace
from worklog.report.workspace import Workspace

DATE = {'date': '2026-03'}


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, XDG_CONFIG_HOME=str(base), XDG_DATA_HOME=str(base)))
        (base / 'worklog').mkdir()
        (base / 'worklog/config.toml').write_text(
            "[report]\ntimezone = 'Europe/Berlin'\ninactivity_grace = '10m'\nrounding = '30m'\n")
        self.root = base / 'worklog'
        self.journal = Journal(self.root / 'activity', 'machine')
        self.add('2026-03-02T10', 'work')
        self.workspace = Workspace()
        saved = self.change('projects', {'name': 'Work', 'match': [{'field': 'project', 'value': 'work'}]})
        self.project = saved['saved'][0]
        self.task = self.change('tasks', {'name': 'Task', 'projects': [self.project['id']]})['saved'][0]

    def add(self, hour, project, *, step=5):
        self.journal.append([{'v': 1, 'source': 'pi', 'id': f'{hour}:{project}:{minute}', 'machine': 'machine',
                              'type': 'agent.prompt', 'ts': f'{hour}:{minute:02d}:00Z', 'project': project}
                             for minute in range(0, 60, step)])

    def change(self, action, body):
        return self.workspace.change(action, body, DATE)

    def sessions(self, report=None):
        return [(s['start'][11:16], s['end'][11:16], s['status'], s['task_id'], s['edited'])
                for s in (report or self.workspace.report(DATE))['sessions']]

    def undo(self, result):
        return self.change(result['undo']['action'], result['undo']['body'])

    def test_every_session_edit_can_be_undone(self):
        self.add('2026-03-02T15', 'other')
        original = self.sessions()
        first, second = (s['id'] for s in self.workspace.report(DATE)['sessions'])
        task = self.task['id']
        labelled = ('10:00', '10:55', 'assigned', task, True)
        other = ('15:00', '15:55', 'unclaimed', None, False)
        for body, expected in (
                ({'op': 'label', 'ids': [first], 'task_id': task}, [labelled, other]),
                ({'op': 'exclude', 'ids': [first], 'excluded': True},
                 [('10:00', '10:55', 'excluded', None, True), other]),
                # Naive times use the report timezone.
                ({'op': 'split', 'id': first, 'at': '2026-03-02T11:20'},
                 [('10:00', '10:20', 'unassigned', None, True), ('10:20', '10:55', 'unassigned', None, True), other]),
                ({'op': 'move', 'id': first, 'start': '2026-03-02T09:30:00Z', 'end': '2026-03-02T10:30:00Z'},
                 [('09:30', '10:30', 'unassigned', None, True), other]),
                ({'op': 'merge', 'ids': [second, first]}, [('10:00', '15:55', 'unassigned', None, True)]),
                ({'op': 'add', 'start': '2026-03-02T10:45', 'end': '2026-03-02T11:00', 'task_id': task},
                 [('09:45', '10:00', 'assigned', task, True), *original])):
            with self.subTest(op=body['op']):
                result = self.change('session', body)
                self.assertEqual(self.sessions(result['report']), expected)
                self.assertEqual(self.sessions(self.undo(result)['report']), original)

    def test_editing_an_edited_session(self):
        session, = self.workspace.report(DATE)['sessions']
        self.change('session', {'op': 'split', 'id': session['id'], 'at': '2026-03-02T11:20'})
        first, second = (s['id'] for s in self.workspace.report(DATE)['sessions'])
        self.change('session', {'op': 'label', 'ids': [second], 'task_id': self.task['id']})
        # Growing one session trims its edited neighbor.
        moved = self.change('session', {'op': 'move', 'id': first, 'start': '2026-03-02T11:00',
                                        'end': '2026-03-02T11:30'})
        self.assertEqual(self.sessions(moved['report']), [('10:00', '10:30', 'unassigned', None, True),
                                                          ('10:30', '10:55', 'assigned', self.task['id'], True)])
        merged = self.change('session', {'op': 'merge', 'ids': [first, second]})
        self.assertEqual(self.sessions(merged['report']), [('10:00', '10:55', 'assigned', self.task['id'], True)])
        reset = self.change('session', {'op': 'reset', 'ids': [first]})
        self.assertEqual(self.sessions(reset['report']), [('10:00', '10:55', 'unassigned', None, False)])
        self.assertEqual(self.sessions(self.undo(reset)['report']), self.sessions(merged['report']))

    def test_ambiguous_entries_are_settled_once_per_pair_or_individually(self):
        other = self.change('projects', {'name': 'Pi', 'match': [{'field': 'source', 'value': 'pi'}]})['saved'][0]
        pair = tuple(sorted((self.project['id'], other['id'])))
        self.assertEqual(self.workspace.report(DATE)['sessions'][0]['ambiguous'], [pair])
        preferred = self.change('prefer', {'project_id': other['id'], 'over': [self.project['id']]})
        self.assertEqual(preferred['report']['summary']['rows'][0]['group']['project'], 'Pi')
        ref = ['pi', '2026-03-02T10:work:0']
        for _ in range(2):  # The second round reuses the deleted record.
            changed = self.change('entries', {'refs': [ref], 'project_id': self.project['id']})
            self.assertEqual({row['group']['project']: row['actual_seconds']
                              for row in changed['report']['summary']['rows']}, {'Pi': 3000, 'Work': 300})
            self.assertEqual(len(self.undo(changed)['report']['summary']['rows']), 1)
        swapped = self.change('prefer', {'project_id': self.project['id'], 'over': [other['id']]})
        self.assertEqual(swapped['report']['summary']['rows'][0]['group']['project'], 'Work')

    def test_new_events_only_reread_their_day(self):
        self.add('2026-03-03T10', 'work')
        self.workspace.report(DATE)
        with patch.object(workspace, 'load', wraps=workspace.load) as read:
            self.workspace.report(DATE)
            read.assert_not_called()
            self.add('2026-03-03T12', 'work')
            self.assertEqual(len(self.workspace.report(DATE)['sessions']), 3)
            read.assert_called_once()

    def test_a_stored_record_can_be_edited_and_sent_back(self):
        renamed = self.change('projects', dict(self.project, name='Renamed'))
        self.assertEqual(renamed['report']['projects'][0]['name'], 'Renamed')
        self.assertEqual(self.undo(renamed)['report']['projects'][0]['name'], 'Work')

    def test_suggestions_cover_different_unclaimed_entries(self):
        self.add('2026-03-02T12', 'other')
        self.journal.append([{'v': 1, 'source': 'pi', 'id': f'{path}:{number}', 'machine': 'machine',
                              'type': 'agent.prompt', 'ts': f'2026-03-04T10:0{number}:00Z', 'data': {'cwd': path}}
                             for path in ('/home/me/other', '/home/me', '/home/me/notes') for number in range(6)])
        self.assertEqual(self.workspace.suggestions()['suggestions'], [
            {'field': 'project', 'value': 'other', 'count': 18},
            {'field': 'project', 'value': 'notes', 'count': 6}])

    def test_attribute_values_and_draft_matches(self):
        self.journal.append([{'v': 1, 'source': 'pi', 'id': name, 'machine': 'machine', 'type': 'agent.prompt',
                              'ts': '2026-03-04T10:00:00Z', 'data': {'cwd': f'/home/me/src/{name}'}}
                             for name in ('one', 'two')])
        values = self.workspace.values('data.cwd', 'src')['values']
        self.assertEqual(values[0], {'value': '/home/me/src', 'count': 2})
        self.assertEqual(self.workspace.values('project', projects=self.project['id'])['values'],
                         [{'value': 'work', 'count': 12}])
        draft = self.workspace.match({'match': [{'field': 'data.cwd', 'value': '/home/me/src'},
                                                {'field': 'project', 'value': 'work'}]})
        self.assertEqual((draft['count'], draft['shared']), (14, [{'project_id': self.project['id'], 'count': 12}]))

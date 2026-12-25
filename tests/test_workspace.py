import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from worklog.journal import Journal
from worklog.report import store, workspace
from worklog.report.workspace import Workspace

DATE = {'date': '2026-03'}


class WorkspaceTest(unittest.TestCase):
    TASK = {'parent': 'work', 'name': 'Task'}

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
        self.configure('work', {'name': 'Work', 'project': 'work'})
        self.configure('task', self.TASK)

    def add(self, hour, project, *, step=5):
        self.journal.append([{'v': 1, 'source': 'pi', 'id': f'{hour}:{project}:{minute}', 'machine': 'machine',
                              'type': 'agent.prompt', 'ts': f'{hour}:{minute:02d}:00Z', 'project': project}
                             for minute in range(0, 60, step)])

    def change(self, action, body):
        return self.workspace.change(action, body, DATE)

    def configure(self, task, value, expected=None):
        return self.change('tasks', {'changes': [{'id': task, 'value': value, 'expected': expected}]})

    def sessions(self, report=None):
        return [(s['start'][11:16], s['end'][11:16], s['status'], s['task_id'], s['edited'])
                for s in (report or self.workspace.report(DATE))['sessions']]

    def undo(self, result):
        return self.change(result['undo']['action'], result['undo']['body'])

    def test_tasks_stay_in_the_tree_when_moved_or_deleted(self):
        def parents():
            return {row['id']: row['parent'] for row in self.workspace.tasks()}
        self.configure('sub', {'name': 'Sub', 'parent': 'task'})
        self.configure('other', {'name': 'Other', 'parent': 'work'})
        for task, value, expected in (('new', {'parent': 'missing'}, None), ('new', {'name': 'other', 'parent': 'work'}, None),
                                      ('new', {}, {}), ('none', {}, None), ('task', self.TASK | {'parent': 'sub'}, self.TASK),
                                      ('task', self.TASK | {'parent': 'task'}, self.TASK)):
            with self.subTest(task=task, value=value), self.assertRaises(ValueError):
                self.configure(task, value, expected)
        self.configure('deep', {'name': 'Deep', 'parent': 'sub', 'project': '^work$'})
        report = self.workspace.report(DATE | {'group_by': 'task,subtask', 'task': 'task'})
        self.assertEqual([row['group'] for row in report['summary']['rows']], [{'task': 'Sub', 'subtask': 'Deep'}])
        self.assertEqual(report['task_seconds']['sub'], report['project_seconds']['work'])
        before = parents()
        deleted = self.configure('task', None, self.TASK)
        self.assertEqual(parents(), {'work': None, 'sub': 'work', 'other': 'work', 'deep': 'sub'})
        self.undo(deleted)
        self.assertEqual(parents(), before)

    def test_every_session_edit_can_be_undone(self):
        self.add('2026-03-02T15', 'other')
        original = self.sessions()
        first, second = (s['id'] for s in self.workspace.report(DATE)['sessions'])
        task = 'task'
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

    def test_filtered_report_cannot_merge_past_another_session(self):
        self.add('2026-03-02T12', 'other')
        self.add('2026-03-02T14', 'work')
        query = DATE | {'project': 'work'}
        before = self.workspace.report(DATE)['sessions']
        visible = self.workspace.report(query)['sessions']
        ids = [row['id'] for row in visible]
        self.assertEqual([row['order'] for row in visible], [0, 2])
        self.assertEqual(self.workspace.session(ids[-1])['order'], 2)
        with self.assertRaisesRegex(ValueError, 'consecutive'):
            self.workspace.change('session', {'op': 'merge', 'ids': ids}, query)
        self.assertEqual(self.workspace.report(DATE)['sessions'], before)

    def test_merge_keeps_the_fixed_end_of_a_manually_added_session(self):
        for start, end in (('14:00', '15:00'), ('16:00', '17:00')):
            self.change('session', {'op': 'add', 'start': f'2026-03-02T{start}Z', 'end': f'2026-03-02T{end}Z',
                                    'task_id': None})
        self.journal.append([{'v': 1, 'source': 'pi', 'id': f'other:{minute}', 'machine': 'machine',
                              'type': 'agent.prompt', 'ts': f'2026-03-02T17:{minute}Z', 'project': 'other'}
                             for minute in ('05', '10')])
        _, first, last, unselected = self.workspace.report(DATE)['sessions']
        merged = self.change('session', {'op': 'merge', 'ids': [first['id'], last['id']]})['report']['sessions']
        self.assertEqual([(row['start'][11:16], row['end'][11:16]) for row in merged[1:]],
                         [('14:00', '17:00'), ('17:05', '17:10')])
        self.assertEqual(merged[-1]['id'], unselected['id'])

    def test_merge_counts_manually_added_time_for_each_project_without_entries(self):
        self.configure('other', {'name': 'Other', 'project': 'other'})
        self.configure('else', {'name': 'Other task', 'parent': 'other'})
        date = '2026-03-03'
        ids = []
        for start, end, task in (('08:00', '09:00', 'task'), ('10:00', '12:00', 'else')):
            added = self.change('session', {'op': 'add', 'start': f'{date}T{start}Z', 'end': f'{date}T{end}Z',
                                            'task_id': task})
            ids.append(added['saved'][0]['id'])
        self.change('session', {'op': 'merge', 'ids': ids})
        self.workspace = Workspace()
        report = self.workspace.report({'date': date})

        def actual(report):
            return {(row['project_id'], row['task_id']): row['actual_seconds'] for row in report['summary']['rows']}

        self.assertEqual(actual(report), {('work', 'task'): 4800, ('other', 'else'): 9600})
        merged, = report['sessions']
        label = {'op': 'label', 'ids': [merged['id']], 'project_id': 'work', 'task_id': None}
        self.assertEqual(actual(self.workspace.change('session', label, {'date': date})['report']),
                         {('work', None): 4800, ('other', 'else'): 9600})

    def test_excluding_several_sessions_and_undoing_together(self):
        self.add('2026-03-02T12', 'other')
        before = self.workspace.report(DATE)['sessions']
        ids = [row['id'] for row in before]
        body = {'op': 'exclude', 'ids': ids, 'excluded': True}
        with self.assertRaisesRegex(ValueError, 'only once'):
            self.change('session', body | {'ids': ids + ids})
        self.assertEqual(self.workspace.report(DATE)['sessions'], before)
        excluded = self.change('session', body)
        self.assertEqual([row['status'] for row in excluded['report']['sessions']], ['excluded', 'excluded'])
        self.assertEqual(self.undo(excluded)['report']['sessions'], before)
        excluded = self.change('session', body)['report']['sessions']
        merged = self.change('session', {'op': 'merge', 'ids': [row['id'] for row in excluded]})
        self.assertEqual([row['status'] for row in merged['report']['sessions']], ['excluded'])

    def test_excluding_by_a_rule_can_be_undone(self):
        self.add('2026-03-02T15', 'other')
        original = self.sessions()
        rule = {'project': '^(work|other)$'}
        self.assertEqual(self.workspace.match({'patterns': rule})['claimed'], [{'project_id': 'work', 'count': 12}])
        result = self.change('config', {'changes': [{'table': ['exclude'], 'value': rule, 'expected': None}]})
        self.assertEqual({status for _, _, status, _, _ in self.sessions(result['report'])}, {'excluded'})
        self.assertEqual(self.sessions(self.undo(result)['report']), original)

    def test_splitting_a_nested_merge_restores_original_sessions_after_reload(self):
        self.add('2026-03-02T12', 'work')
        self.add('2026-03-02T14', 'work')
        first, second, third = (row['id'] for row in self.workspace.report(DATE)['sessions'])
        self.change('session', {'op': 'label', 'ids': [second], 'task_id': 'task'})
        self.change('session', {'op': 'exclude', 'ids': [third], 'excluded': True})
        original = self.workspace.report(DATE)['sessions']
        _, second, third = (row['id'] for row in original)
        pair, _ = self.change('session', {'op': 'merge', 'ids': [first, second]})['report']['sessions']
        self.change('session', {'op': 'label', 'ids': [pair['id']], 'task_id': None})
        labelled_pair = self.workspace.report(DATE)['sessions']
        self.change('session', {'op': 'merge', 'ids': [third, pair['id']]})
        self.workspace = Workspace()
        merged, = self.workspace.report(DATE)['sessions']
        excluded = self.change('session', {'op': 'exclude', 'ids': [merged['id']], 'excluded': True})
        merged, = excluded['report']['sessions']
        joins = [{'left': left['end'], 'right': right['start']} for left, right in zip(original, original[1:])]
        self.assertEqual(merged['joins'], joins)
        self.assertEqual(self.workspace.session(merged['id'])['joins'], joins)

        def split(row, at):
            return self.change('session', {'op': 'split', 'id': row['id'], 'at': at})

        outer = split(merged, joins[1]['left'])
        self.assertEqual(outer['report']['sessions'], labelled_pair)
        self.assertEqual(self.undo(outer)['report']['sessions'], [merged])
        inner = split(merged, joins[0]['left'])
        restored_first, remainder = inner['report']['sessions']
        self.assertEqual(restored_first, original[0])
        self.assertEqual(remainder['joins'], joins[1:])
        self.assertEqual(split(remainder, joins[1]['left'])['report']['sessions'], original)

    def test_splitting_at_a_join_keeps_previously_trimmed_coverage(self):
        self.add('2026-03-02T12', 'work')
        self.add('2026-03-02T14', 'work')
        _, session, _ = self.workspace.report(DATE)['sessions']
        moved = self.change('session', {'op': 'move', 'id': session['id'], 'start': '2026-03-02T12:20Z',
                                        'end': '2026-03-02T12:35Z'})
        ids = [row['id'] for row in moved['report']['sessions']]
        merged, = self.change('session', {'op': 'merge', 'ids': ids})['report']['sessions']
        for number, bounds in enumerate(([('10:00', '10:55'), ('12:20', '14:55')],
                                         [('10:00', '12:35'), ('14:00', '14:55')])):
            with self.subTest(join=number):
                split = self.change('session', {'op': 'split', 'id': merged['id'], 'at': merged['joins'][number]['left']})
                self.assertEqual(self.undo(split)['report']['sessions'], [merged])
                self.assertEqual([row[:2] for row in self.sessions(split['report'])], bounds)

    def test_range_edits_keep_only_surviving_merge_joins(self):
        self.add('2026-03-02T12', 'work')
        self.add('2026-03-02T14', 'work')
        original = self.workspace.report(DATE)['sessions']
        ids = [row['id'] for row in original]
        _, pair = self.change('session', {'op': 'merge', 'ids': ids[1:]})['report']['sessions']
        # Merge a group which already has one join on the side that will be kept.
        merged, = self.change('session', {'op': 'merge', 'ids': [ids[0], pair['id']]})['report']['sessions']
        kept = merged['joins'][1:]
        cut = self.change('session', {'op': 'split', 'id': merged['id'], 'at': '2026-03-02T11:30Z'})
        self.assertEqual([row['joins'] for row in cut['report']['sessions']], [[], kept])
        self.assertEqual(self.undo(cut)['report']['sessions'], [merged])
        moved = self.change('session', {'op': 'move', 'id': merged['id'], 'start': '2026-03-02T11:30Z',
                                        'end': '2026-03-02T15:00Z'})
        row, = moved['report']['sessions']
        self.assertEqual(row['joins'], kept)
        self.change('session', {'op': 'split', 'id': row['id'], 'at': kept[0]['left']})
        self.assertEqual([values[:2] for values in self.sessions()], [('11:30', '12:55'), ('14:00', '15:00')])

    def test_restoring_a_point_at_the_start_of_a_merge(self):
        self.journal.append([{'v': 1, 'source': 'pi', 'id': 'point', 'machine': 'machine',
                              'type': 'agent.prompt', 'ts': '2026-03-02T08:00:00Z', 'project': 'work'}])
        original = self.workspace.report(DATE)['sessions']
        merged, = self.change('session', {'op': 'merge', 'ids': [row['id'] for row in original]})['report']['sessions']
        join, = merged['joins']
        self.assertEqual(join['left'], merged['start'])
        split = self.change('session', {'op': 'split', 'id': merged['id'], 'at': join['left']})
        self.assertEqual(split['report']['sessions'], original)

    def test_editing_an_edited_session(self):
        session, = self.workspace.report(DATE)['sessions']
        self.change('session', {'op': 'split', 'id': session['id'], 'at': '2026-03-02T11:20'})
        first, second = (s['id'] for s in self.workspace.report(DATE)['sessions'])
        self.change('session', {'op': 'label', 'ids': [second], 'task_id': 'task'})
        # Growing one session trims its edited neighbor.
        moved = self.change('session', {'op': 'move', 'id': first, 'start': '2026-03-02T11:00',
                                        'end': '2026-03-02T11:30'})
        self.assertEqual(self.sessions(moved['report']), [('10:00', '10:30', 'unassigned', None, True),
                                                          ('10:30', '10:55', 'assigned', 'task', True)])
        merged = self.change('session', {'op': 'merge', 'ids': [first, second]})
        self.assertEqual(self.sessions(merged['report']), [('10:00', '10:55', 'assigned', 'task', True)])
        join, = merged['report']['sessions'][0]['joins']
        self.assertEqual(join['left'], join['right'])
        split = self.change('session', {'op': 'split', 'id': first, 'at': join['left']})
        self.assertEqual(split['report']['sessions'], moved['report']['sessions'])
        self.assertEqual(self.undo(split)['report']['sessions'], merged['report']['sessions'])
        reset = self.change('session', {'op': 'reset', 'ids': [first]})
        self.assertEqual(self.sessions(reset['report']), [('10:00', '10:55', 'unassigned', None, False)])
        self.assertEqual(self.sessions(self.undo(reset)['report']), self.sessions(merged['report']))

    def test_resetting_either_side_of_a_split_joins_them_again(self):
        self.configure('other', {'name': 'Other', 'project': 'other'})
        self.add('2026-03-02T09', 'other')
        session = self.workspace.report(DATE)['sessions'][1]
        for side in (1, 2):
            with self.subTest(side=side):
                split = self.change('session', {'op': 'split', 'id': session['id'], 'at': '2026-03-02T10:30Z'})
                reset = self.change('session', {'op': 'reset', 'ids': [split['report']['sessions'][side]['id']]})
                rows = reset['report']['sessions']
                self.assertEqual([row[:2] for row in self.sessions(reset['report'])], [('09:00', '10:00'), ('10:00', '10:55')])
                self.change('session', {'op': 'reset', 'ids': [rows[1]['id']]})

    def test_excluding_a_session_does_not_take_the_next_one_along(self):
        self.add('2026-03-02T09', 'other')
        self.journal.append([{'v': 1, 'source': 'pi', 'id': 'short', 'machine': 'machine', 'type': 'agent.prompt',
                              'ts': '2026-03-02T09:22:00Z', 'project': 'work'}])
        first, second = self.workspace.report(DATE)['sessions']
        excluded = self.change('session', {'op': 'exclude', 'ids': [first['id']], 'excluded': True})
        self.assertEqual([(row['status'], row['start'], row['end']) for row in excluded['report']['sessions']],
                         [('excluded', first['start'], first['end']), (second['status'], second['start'], second['end'])])

    def test_a_labelled_session_stays_apart_from_the_next_one(self):
        self.configure('other', {'name': 'Other', 'project': 'other'})
        self.add('2026-03-02T11', 'other')
        self.add('2026-03-02T12', 'work')
        _, session, _ = before = self.sessions()
        ids = [row['id'] for row in self.workspace.report(DATE)['sessions']]
        labelled = self.change('session', {'op': 'label', 'ids': [ids[1]], 'task_id': 'task'})
        self.assertEqual(self.sessions(labelled['report']), [before[0], (*session[:2], 'assigned', 'task', True), before[2]])
        # What is trimmed from it stays covered.
        moved = self.change('session', {'op': 'move', 'id': labelled['report']['sessions'][1]['id'],
                                        'start': '2026-03-02T11:15Z', 'end': '2026-03-02T11:45Z'})
        self.assertEqual([row[:2] for row in self.sessions(moved['report'])], [before[0][:2], ('11:15', '11:45'), before[2][:2]])

    def test_moving_an_edge_back_restores_the_next_session(self):
        self.add('2026-03-02T12', 'other')
        before = self.sessions()
        for end in ('12:55', '10:55'):
            session = self.workspace.report(DATE)['sessions'][0]['id']
            moved = self.change('session', {'op': 'move', 'id': session, 'start': '2026-03-02T10:00Z', 'end': f'2026-03-02T{end}Z'})
        self.assertEqual([row[:2] for row in self.sessions(moved['report'])], [row[:2] for row in before])
        # This would hide whatever is between them.
        with self.assertRaisesRegex(ValueError, 'overlap'):
            self.change('session', {'op': 'move', 'id': session, 'start': '2026-03-02T14:00Z', 'end': '2026-03-02T15:00Z'})

    def test_time_trimmed_from_an_excluded_session_counts_again(self):
        session, = self.workspace.report(DATE)['sessions']
        self.change('session', {'op': 'exclude', 'ids': [session['id']], 'excluded': True})
        moved = self.change('session', {'op': 'move', 'id': session['id'], 'start': '2026-03-02T10:00Z', 'end': '2026-03-02T10:30Z'})
        self.assertEqual([row[:3] for row in self.sessions(moved['report'])], [('10:00', '10:30', 'excluded'), ('10:30', '10:55', 'unassigned')])

    def test_adding_time_within_an_edited_session_keeps_both_ends(self):
        session, = self.workspace.report(DATE)['sessions']
        excluded = self.change('session', {'op': 'exclude', 'ids': [session['id']], 'excluded': True})
        added = self.change('session', {'op': 'add', 'start': '2026-03-02T11:20', 'end': '2026-03-02T11:30',
                                        'task_id': 'task'})
        self.assertEqual([row[:3] for row in self.sessions(added['report'])], [
            ('10:00', '10:20', 'excluded'), ('10:20', '10:30', 'assigned'), ('10:30', '10:55', 'excluded')])
        self.assertEqual(self.sessions(self.undo(added)['report']), self.sessions(excluded['report']))

    def test_labelling_one_project_of_a_session(self):
        self.configure('other', {'name': 'Other', 'project': 'other'})
        self.add('2026-03-02T10', 'other', step=7)
        self.configure('else', {'name': 'Else', 'parent': 'other'})

        def parts(report):
            session, = report['sessions']
            return session['id'], {part['project_id']: (part['task_id'], part['labelled']) for part in session['parts']}
        session, original = parts(self.workspace.report(DATE))
        self.assertEqual(original, {'work': (None, False), 'other': (None, False)})
        label = {'op': 'label', 'ids': [session]}
        first = self.change('session', label | {'task_id': 'else', 'project_id': 'other'})
        session, found = parts(first['report'])
        self.assertEqual(found, {'work': (None, False), 'other': ('else', True)})
        second = self.change('session', label | {'ids': [session], 'task_id': 'task', 'project_id': 'work'})
        self.assertEqual(parts(second['report'])[1], {'work': ('task', True), 'other': ('else', True)})
        self.assertEqual(parts(self.undo(second)['report'])[1], found)
        # Without a project, the task is for all of the session.
        everything = self.change('session', label | {'ids': [session], 'task_id': None})
        self.assertEqual(parts(everything['report'])[1], {'work': (None, True), 'other': (None, True)})
        with self.assertRaisesRegex(ValueError, 'has changed'):
            self.change('session', label | {'ids': [session], 'task_id': None, 'project_id': 'missing'})
        evidence = {'ids': [session], 'patterns': {}}
        for project, values in ((None, {'work', 'other'}), ('work', {'work'})):
            found = self.workspace.evidence(evidence | ({'project_id': project} if project else {}))['attributes']
            self.assertEqual({row['value'] for row in found if row['field'] == 'project'}, values)

    def test_ignoring_a_project_in_a_session(self):
        self.configure('other', {'name': 'Other', 'project': 'other'})
        self.add('2026-03-02T10', 'other', step=7)

        def parts(report):
            return [{part['project_id']: part['task_id'] for part in session['parts']} for session in report['sessions']]

        def edit(**body):
            ids = [session['id'] for session in self.workspace.report(DATE)['sessions']]
            return self.change('session', {'ids': ids, **body})
        edit(op='label', task_id='task', project_id='work')
        result = edit(op='ignore', project_id='work')
        self.assertEqual(parts(result['report']), [{'other': None}])
        self.assertEqual(parts(self.undo(result)['report']), [{'work': 'task', 'other': None}])
        edit(op='ignore', project_id='work')
        # This continues the session, which must not bring the project back.
        self.add('2026-03-02T11', 'other')
        self.journal.append([{'v': 1, 'source': 'pi', 'id': 'late', 'machine': 'machine', 'type': 'agent.prompt',
                              'ts': '2026-03-02T11:12:00Z', 'project': 'work'}])
        self.assertEqual(parts(self.workspace.report(DATE)), [{'other': None}])
        with self.assertRaisesRegex(ValueError, 'has changed'):
            edit(op='ignore', project_id='work')
        result = edit(op='ignore', project_id='other')
        self.assertEqual([row['status'] for row in result['report']['sessions']], ['unclaimed'])
        # Unless a task says otherwise.
        result = edit(op='label', task_id='task')
        self.assertEqual(parts(result['report']), [{'work': 'task'}])

    def test_deciding_only_what_needs_a_task(self):
        for name in ('other', 'third'):
            self.configure(name, {'name': name, 'project': name})
            self.add('2026-03-02T10', name, step=7)
        session, = self.workspace.report(DATE)['sessions']
        result = self.change('session', {'op': 'label', 'ids': [session['id']], 'task_id': 'task', 'project_id': 'work'})
        self.configure('else', {'name': 'Else', 'parent': 'other'})
        ids = [result['report']['sessions'][0]['id']]

        def parts(result):
            session, = result['report']['sessions']
            return {part['project_id']: part['task_id'] for part in session['parts']}, session['needs_review']
        result = self.change('session', {'op': 'label', 'ids': ids, 'task_id': 'else', 'undecided': True})
        self.assertEqual(parts(result), ({'work': 'task', 'other': 'else', 'third': None}, False))
        self.undo(result)
        result = self.change('session', {'op': 'ignore', 'ids': ids, 'undecided': True})
        self.assertEqual(parts(result), ({'work': 'task', 'third': None}, False))
        with self.assertRaisesRegex(ValueError, 'has changed'):
            self.change('session', {'op': 'ignore', 'ids': ids, 'undecided': True})

    def test_merging_keeps_a_project_which_only_one_session_ignores(self):
        self.add('2026-03-02T15', 'work')
        first, second = (session['id'] for session in self.workspace.report(DATE)['sessions'])
        self.change('session', {'op': 'ignore', 'ids': [first], 'project_id': 'work'})
        first, second = (session['id'] for session in self.workspace.report(DATE)['sessions'])
        result = self.change('session', {'op': 'merge', 'ids': [first, second]})
        self.assertEqual([row['status'] for row in result['report']['sessions']], ['unassigned'])

    def test_malformed_edits_are_rejected(self):
        ids = [self.workspace.report(DATE)['sessions'][0]['id']]
        for action, body in (('session', {'op': ['x']}), ('prefer', {'project_id': 'work', 'over': [['x']]}),
                             ('session', {'op': 'label', 'ids': ids, 'task_id': None, 'project_id': ['x']})):
            with self.subTest(body=body), self.assertRaises(ValueError):
                self.change(action, body)

    def test_ambiguous_entries_are_settled_once_per_pair_or_individually(self):
        self.configure('agent', {'name': 'Pi', 'source': 'pi'})
        pair = ('agent', 'work')
        self.assertEqual(self.workspace.report(DATE)['sessions'][0]['ambiguous'], [pair])
        # Even if the report covers another period.
        self.assertEqual(self.workspace.report({'date': '2025'})['ambiguous'], {'agent': ['work'], 'work': ['agent']})
        preferred = self.change('prefer', {'project_id': 'agent', 'over': ['work']})
        self.assertEqual(preferred['report']['summary']['rows'][0]['group']['project'], 'Pi')
        self.assertEqual(preferred['report']['ambiguous'], {})
        ref = ['pi', '2026-03-02T10:work:0']
        for _ in range(2):  # The second round reuses the deleted record.
            changed = self.change('entries', {'refs': [ref], 'project_id': 'work'})
            self.assertEqual({row['group']['project']: row['actual_seconds']
                              for row in changed['report']['summary']['rows']}, {'Pi': 3000, 'Work': 300})
            self.assertEqual(len(self.undo(changed)['report']['summary']['rows']), 1)
        swapped = self.change('prefer', {'project_id': 'work', 'over': ['agent']})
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

    def test_a_task_moves_the_part_of_another_project_until_it_changes_again(self):
        self.configure('other', {'name': 'Other', 'project': 'other'})
        self.add('2026-03-02T10', 'other', step=7)
        self.configure('third', {'name': 'Third', 'project': 'third'})
        self.configure('else', {'name': 'Else', 'parent': 'third'})

        def edit(**body):
            session, = self.workspace.report(DATE)['sessions']
            session, = self.change('session', {'ids': [session['id']], **body})['report']['sessions']
            return {part['project_id']: part['task_id'] for part in session['parts']}
        self.assertEqual(edit(op='label', task_id='task', project_id='other'), {'work': 'task'})
        self.assertEqual(edit(op='reset'), {'work': None, 'other': None})
        self.assertEqual(edit(op='label', task_id='else', project_id='other'), {'work': None, 'third': 'else'})
        self.assertEqual(edit(op='label', task_id='task', project_id='third'), {'work': 'task'})
        self.assertEqual(edit(op='reset'), {'work': None, 'other': None})
        edit(op='label', task_id='else', project_id='other')
        self.assertEqual(edit(op='ignore', project_id='third'), {'work': None})

    def test_sessions_can_be_settled_at_the_top_or_as_not_work(self):
        self.add('2026-03-03T10', 'other')

        def edit(**body):
            day = {'date': '2026-03-03'}
            session, = self.workspace.report(day)['sessions']
            result = self.workspace.change('session', {'ids': [session['id']], **body}, day)
            session, = result['report']['sessions']
            part, = session['parts']
            return part['project_id'], part['task_id'], part['labelled'], session['status']
        self.assertEqual(edit(op='ignore', project_id='none'), (None, None, True, 'unclaimed'))
        # Also not once something matches it.
        self.configure('other', {'project': 'other'})
        self.assertEqual(edit(op='ignore', project_id='none'), (None, None, True, 'unclaimed'))
        self.assertEqual(edit(op='label', task_id='work'), ('work', None, True, 'unassigned'))
        self.assertEqual(edit(op='label', task_id='task'), ('work', 'task', True, 'assigned'))
        self.assertEqual(edit(op='ignore', project_id='work'), (None, None, True, 'unclaimed'))
        self.assertEqual(edit(op='reset'), ('other', None, False, 'unassigned'))

    def test_tasks_of_a_deleted_project_stop_matching(self):
        self.configure('task', self.TASK | {'project': 'work'}, self.TASK)
        self.configure('other', {'project': 'work'})
        deleted = self.configure('work', None, {'name': 'Work', 'project': 'work'})
        self.assertEqual([(row['id'], row['parent']) for row in deleted['report']['tasks']], [('task', 'work'), ('other', None)])
        self.assertEqual(deleted['report']['sessions'][0]['task_id'], None)

    def test_deleting_a_project_removes_it_from_the_others(self):
        self.configure('agent', {'source': 'pi', 'over': ['work']})
        path = self.root / 'tasks.toml'
        path.write_text('# keep\n' + path.read_text())
        deleted = self.configure('work', None, {'name': 'Work', 'project': 'work'})
        self.assertEqual({row['id']: row['over'] for row in deleted['report']['tasks']}, {'task': [], 'agent': []})
        self.assertEqual({row['id']: row['over'] for row in self.undo(deleted)['report']['tasks']},
                         {'agent': ['work'], 'work': [], 'task': []})
        self.assertIn('# keep\n', path.read_text())

    def test_full_window_titles_are_only_served_as_evidence(self):
        self.journal.append([{'v': 1, 'source': 'activitywatch', 'id': 'w', 'machine': 'machine', 'type': 'window.focus',
                              'ts': '2026-03-02T10:00:00Z', 'duration': 600,
                              'data': {'app': 'firefox', 'title': 'SENTINEL Demo'}}])
        value = {'name': 'Work', 'project': 'work'}
        result = [self.configure('work', value | {'activitywatch': {'window_title': 'demo'}}, value)]
        api = self.workspace
        result += [api.report(DATE), *(api.session(row['id']) for row in api.report(DATE)['sessions']), api.fields(),
                   api.suggestions(), api.match({'patterns': {'window_title': ['sentinel']}}),
                   api.branches(), api.evidence({'ids': [row['id'] for row in api.report(DATE)['sessions']], 'patterns': {}}),
                   *(api.values(row['field']) for row in api.fields()['fields'])]
        self.assertEqual(result[-3 - len(api.fields()['fields'])]['count'], 1)
        self.assertNotIn('SENTINEL', json.dumps(result))
        self.assertIn('Demo', json.dumps(result))
        self.journal.append([{'v': 1, 'source': 'activitywatch', 'id': 'x', 'machine': 'machine', 'type': 'window.focus',
                              'ts': '2026-03-02T10:20:00Z', 'duration': 60, 'data': {'app': 'firefox', 'title': 'Private'}}])
        entries = api.session(api.report(DATE)['sessions'][0]['id'], titles=True)['entries']
        self.assertEqual([entry['title'] for entry in entries if 'title' in entry], ['SENTINEL Demo'])

    def test_prompts_are_only_served_for_sessions_in_a_project(self):
        self.add('2026-03-02T15', 'other')
        self.journal.append([{'v': 1, 'source': 'pi', 'id': str(hour), 'machine': 'machine', 'type': 'agent.prompt',
                              'ts': f'2026-03-02T{hour}:20:00Z', 'data': {'text': text}}
                             for hour, text in ((10, 'SHOWN'), (15, 'HIDDEN'))])
        rows = self.workspace.report(DATE)['sessions']
        self.assertEqual([row['message_count'] for row in rows], [1, 0])
        claimed, unclaimed = (json.dumps(self.workspace.session(row['id'])) for row in rows)
        self.assertIn('SHOWN', claimed)
        self.assertNotIn('HIDDEN', unclaimed)
        self.assertEqual([row['value'] for row in self.workspace.values('data.text')['values']], ['SHOWN'])

    def test_suggestions_cover_different_unclaimed_entries(self):
        self.add('2026-03-02T12', 'other')
        self.journal.append([{'v': 1, 'source': 'pi', 'id': f'{path}:{number}', 'machine': 'machine',
                              'type': 'agent.prompt', 'ts': f'2026-03-04T10:0{number}:00Z', 'data': {'cwd': path}}
                             for path in ('/home/me/other', '/home/me', '/home/me/notes') for number in range(6)])
        self.assertEqual(self.workspace.suggestions()['suggestions'], [
            {'field': 'project', 'value': 'other', 'count': 18},
            {'field': 'project', 'value': 'notes', 'count': 6}])

    def test_branches_are_listed_by_last_use(self):
        self.configure('other', {'name': 'Other', 'branch': '^new', 'parent': 'work'})
        self.journal.append([{'v': 1, 'source': 'git', 'id': str(day), 'machine': 'machine', 'type': 'git.commit',
                              'ts': f'2026-03-0{day}T10:00:00Z', 'project': project, 'branch': branch}
                             for day, project, branch in ((4, 'work', 'old'), (5, 'work', 'new_v2'), (6, 'other', 'new'),
                                                          (7, 'work', 'old'))])
        rows = self.workspace.branches()['branches']
        self.assertEqual([(row['branch'], row['count'], row['projects'], row['task']) for row in rows],
                         [('old', 2, ['work'], False), ('new', 1, [], False), ('new_v2', 1, ['work'], True)])
        self.assertEqual([row['branch'] for row in self.workspace.branches('work', '^N')['branches']], ['new_v2'])
        # A task only matches branches in general for what is below it.
        self.configure('sub', {'name': 'Sub', 'branch': '^old', 'parent': 'other'})
        for task, expected in (('work', (True, True)), ('other', (True, False)), ('sub', (False, False))):
            self.assertEqual(tuple(row['task'] for row in self.workspace.branches(task=task)['branches']), expected)

    def test_editing_a_session_keeps_its_deleted_task(self):
        session, = self.workspace.report(DATE)['sessions']
        self.change('session', {'op': 'label', 'ids': [session['id']], 'task_id': 'task'})
        deleted = self.configure('task', None, self.TASK)
        moved = self.change('session', {'op': 'move', 'id': session['id'], 'start': '2026-03-02T10:10Z', 'end': '2026-03-02T10:55Z'})
        self.assertEqual(self.sessions(moved['report']), [('10:10', '10:55', 'unassigned', None, True)])
        self.assertEqual(self.sessions(self.undo(deleted)['report']), [('10:10', '10:55', 'assigned', 'task', True)])

    def test_undoing_the_task_which_is_on_screen(self):
        created = self.configure('new', {'parent': 'work', 'name': 'New'})
        query = DATE | {'task': 'new'}
        undone = self.workspace.change('undo', created['undo']['body'], query)
        self.assertIsNone(undone['report'])
        self.assertEqual(self.workspace.change('undo', undone['undo']['body'], query)['report']['tasks'], created['report']['tasks'])

    def test_a_failed_edit_changes_nothing(self):
        self.add('2026-03-02T12', 'work')
        before = self.workspace.report(DATE)
        body = {'op': 'label', 'ids': [row['id'] for row in before['sessions']],
                'task': {'id': 'new', 'value': {'parent': 'work', 'name': 'New'}, 'expected': None}}
        save = store.save_record
        with patch.object(store, 'save_record') as saving:
            saving.side_effect = lambda *args, **kwargs: self.fail('disk') if saving.call_count == 2 else save(*args, **kwargs)
            with self.assertRaisesRegex(AssertionError, 'disk'):
                self.change('session', body)
        self.assertEqual(self.workspace.report(DATE), before)
        self.assertEqual(len(self.change('session', body)['saved']), 3)

    def test_labelling_can_save_the_task_in_the_same_edit(self):
        before = self.workspace.report(DATE)
        session = before['sessions'][0]['id']
        path = self.root / 'tasks.toml'
        tasks = path.read_text()
        for task, expected in (('new', None), ('task', self.TASK)):
            with self.subTest(task=task):
                value = {'parent': 'work', 'name': task.title(), 'project': '^work$'}
                result = self.change('session', {'op': 'label', 'ids': [session], 'task': {'id': task, 'value': value, 'expected': expected}})
                self.assertEqual(result['report']['sessions'][0]['task_id'], task)
                self.assertEqual({row['id']: row['config'] for row in result['report']['tasks']}[task], value)
                self.undo(result)
                self.assertEqual(self.workspace.report(DATE)['sessions'], before['sessions'])
                self.assertEqual(path.read_text(), tasks)

    def test_evidence_is_limited_to_the_sessions_and_projects(self):
        self.journal.append([{'v': 1, 'source': 'git', 'id': branch, 'machine': 'machine', 'type': 'git.commit',
                              'ts': f'2026-03-0{day}T10:0{minute}:00Z', 'project': project, 'branch': branch}
                             for day, minute, project, branch in ((4, 0, 'work', 'one'), (4, 1, 'work', 'two'),
                                                                  (4, 2, 'other', 'three'), (5, 0, 'work', 'four'))])
        ids = [row['id'] for row in self.workspace.report({'date': '2026-03-04'})['sessions']]
        def values(**body):
            return [(row['field'], row['value']) for row in self.workspace.evidence({'ids': ids, **body})['attributes']]
        self.assertEqual(values(patterns={'branch': ['^one$']}, parent='work'), [('branch', 'two'), ('project', 'other')])
        self.assertEqual(values(patterns={}), [('project', 'work'), ('project', 'other'), ('branch', 'one'),
                                               ('branch', 'two'), ('branch', 'three')])

    def test_evidence_links_to_pages_and_pull_requests(self):
        pages = {'git.example/a/work/pulls/4': 'Fix it', 'git.example/a/work/pulls': 'Pull requests'}
        self.journal.append([
            {'v': 1, 'source': 'forgejo', 'id': 'git.example:event:1', 'machine': 'machine', 'type': 'pull_request.opened',
             'ts': '2026-03-01T10:00:00Z', 'branch': 'topic',
             'data': {'repository': 'a/work', 'item_kind': 'pull_request', 'item_number': 4, 'item_title': 'Fix'}},
            *({'v': 1, 'source': 'firefox', 'id': page, 'machine': 'machine', 'type': 'web.visit', 'ts': '2026-03-04T10:00:00Z',
               'data': {'page': page, 'page_title': title}} for page, title in pages.items())])
        ids = [row['id'] for row in self.workspace.report({'date': '2026-03-04'})['sessions']]
        found = self.workspace.evidence({'ids': ids, 'patterns': {}})['attributes']
        self.assertEqual([(row['value'], row['title'], row['url']) for row in found if 'url' in row], [
            ('git.example/a/work/pulls', 'Pull requests', 'https://git.example/a/work/pulls'),
            ('topic', '!4 Fix', 'https://git.example/a/work/pulls/4')])

    def test_attribute_values_and_draft_matches(self):
        self.journal.append([{'v': 1, 'source': 'pi', 'id': name, 'machine': 'machine', 'type': 'agent.prompt',
                              'ts': '2026-03-04T10:00:00Z', 'data': {'cwd': f'/home/me/src/{name}'}}
                             for name in ('one', 'two')])
        values = self.workspace.values('data.cwd', 'src')['values']
        self.assertEqual(values[0], {'value': '~/src', 'count': 2})
        self.assertEqual(self.workspace.values('data.cwd', regex='^~/SRC/(one|x)$')['total'], 1)
        with self.assertRaisesRegex(ValueError, 'invalid regular expression'):
            self.workspace.values('data.cwd', regex='(')
        self.assertEqual(self.workspace.values('project', projects='work')['values'],
                         [{'value': 'work', 'count': 12}])
        draft = self.workspace.match({'patterns': {'cwd': ['^~/src/'], 'project': ['work']}})
        self.assertEqual(draft['count'], 14)
        shared, = draft['shared']
        self.assertEqual((shared['project_id'], shared['count']), ('work', 12))
        rule = {'key': 'project', 'regex': 'work', 'count': 12, 'distinct': 1,
                'values': [{'field': 'project', 'value': 'work', 'count': 12}]}
        self.assertEqual(shared['rules'], [{'project_id': None, **rule}, {'project_id': 'work', **rule}])

    def test_overlaps_do_not_reveal_free_text(self):
        self.journal.append([{'v': 1, 'source': 'pi', 'id': 'text', 'machine': 'machine', 'type': 'agent.prompt',
                              'ts': '2026-03-04T10:00:00Z', 'data': {'text': 'private demo'}}])
        self.configure('demo', {'name': 'Demo', 'match': 'demo'})
        shared, = self.workspace.match({'patterns': {'text': ['d.m']}})['shared']
        self.assertEqual([rule['values'] for rule in shared['rules']],
                         [[{'field': 'data.text', 'value': None, 'count': 1}]] * 2)

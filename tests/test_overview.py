import unittest

from worklog.report.matching import classify, entries
from worklog.report.overview import Ledger, detail, parse, pending_dates, report
from worklog.report.sessions import build
from worklog.report.tree import Tree

POLICY = {'timezone': 'UTC', 'inactivity_grace': '10m', 'rounding': '30m'}


class OverviewTest(unittest.TestCase):
    def ledger(self, *activity, policy=POLICY, projects=None, **records):
        projects = projects or [{'id': name, 'name': name.upper(), 'over': [], 'patterns': {'project': [f'^{name}$']}}
                    for name in 'ab']
        records = {'entries': [], 'sessions': [], 'exclude': []} | records | {'tasks': [*projects, *records.get('tasks', ())]}
        events = [{'v': 1, 'source': source, 'machine': source, 'id': f'{start}:{project}', 'type': 'work',
                   'ts': f'2026-{start}:00Z', 'duration': minutes * 60, 'project': project}
                  for start, minutes, project, source in activity]
        items = entries(events)
        owners = classify(items, records)
        return Ledger(items, owners, build(items, owners, records, 600 * 10**6), records, policy, Tree(records['tasks']))

    def report(self, params, *activity, **kwargs):
        ledger = self.ledger(*activity, **kwargs)
        return report(ledger, parse(params, ledger.records, ledger.policy))

    def rows(self, *args, **kwargs):
        return [(*row['group'].values(), row['actual_seconds'] / 60, row['rounded_seconds'] / 60)
                for row in self.report(*args, **kwargs)['summary']['rows']]

    def test_rounds_parts_before_dividing_them_by_date(self):
        work = [('01-31T23:40', 40, 'a', 'pi'), ('01-31T23:50', 20, 'b', 'git')]
        self.assertEqual(self.rows({'date': 'all', 'group_by': 'month,project'}, *work),
                         [('2026-01', 'A', 20, 15), ('2026-01', 'B', 10, 15),
                          ('2026-02', 'A', 20, 15), ('2026-02', 'B', 10, 15)])
        self.assertEqual(self.rows({'date': '2026-02', 'group_by': 'day'}, *work), [('2026-02-01', 30, 30)])
        self.assertEqual(self.rows({'date': 'all', 'project': 'B', 'group_by': 'project'}, *work), [('B', 20, 30)])

    def test_elapsed_time_counts_parallel_work_once(self):
        work = [('01-01T10:00', 60, 'a', 'pi'), ('01-01T10:30', 30, 'b', 'git')]
        for params, actual, elapsed in (({}, 5400, 3600), ({'project': 'B'}, 1800, 1800)):
            with self.subTest(params=params):
                totals = self.report({'date': 'all'} | params, *work)['summary']['totals']
                self.assertEqual((totals['actual_seconds'], totals['elapsed_seconds']), (actual, elapsed))

    def test_a_session_counts_even_if_none_of_its_parts_would(self):
        for minutes, expected in ((10, [30, 0]), (5, [0, 0])):
            work = [('01-01T10:00', minutes, 'a', 'pi'), (f'01-01T10:{minutes:02}', minutes, 'b', 'git')]
            with self.subTest(minutes=minutes):
                rows = self.rows({'date': 'all', 'group_by': 'project'}, *work)
                self.assertEqual([row[2] for row in rows], expected)

    def test_filters_select_whole_sessions_with_one_matching_entry(self):
        work = [('01-01T10:00', 50, 'a', 'pi'), ('01-01T10:50', 10, 'b', 'git')]
        for params, expected in (({'source': 'git'}, 60), ({'source': 'g*'}, 60), ({'source': 'g'}, None),
                                 ({'source': 'git', 'machine': 'pi'}, None), ({'task': 'none'}, 60),
                                 ({'project': 'none'}, None)):
            with self.subTest(params=params):
                rows = self.rows({'date': 'all', 'group_by': 'task'} | params, *work)
                self.assertEqual([row[1] for row in rows], [] if expected is None else [expected])

    def test_totals_keep_unresolved_time_and_leave_out_excluded_time(self):
        cover = {'start': '2026-01-01T10:00:00Z', 'end': '2026-01-01T11:00:00Z',
                 'cover_start': '2026-01-01T10:00:00Z', 'cover_end': '2026-01-01T11:00:00Z'}
        work = [('01-01T10:00', 60, 'a', 'pi'), ('01-01T12:00', 60, 'a', 'pi')]
        result = self.report({'date': 'all'}, *work, sessions=[dict(cover, id='x', excluded=True)])
        self.assertEqual(result['summary']['totals'], {
            'actual_seconds': 3600, 'rounded_seconds': 3600, 'elapsed_seconds': 3600, 'unassigned_seconds': 3600,
            'conflict_seconds': 0, 'excluded_seconds': 3600, 'unclaimed_seconds': 0})
        self.assertEqual([s['status'] for s in result['sessions']], ['excluded', 'unassigned'])

    def test_excluded_activity_is_only_part_of_its_own_total(self):
        rules = [{'id': 'excluded', 'patterns': {'project': ['^x$']}}]
        work = {'actual_seconds': 60, 'rounded_seconds': 60, 'elapsed_seconds': 60, 'unassigned_seconds': 60}
        for params, expected in (({}, work | {'excluded_seconds': 50}), ({'project': 'a'}, work),
                                 *(({'project': name}, dict.fromkeys(('actual_seconds', 'elapsed_seconds', 'excluded_seconds'), 50) | {'rounded_seconds': 30})
                                   for name in ('none', 'excluded')), ({'project': 'unclaimed'}, {})):
            totals = self.report({'date': 'all'} | params, ('01-01T10:00', 60, 'a', 'pi'), ('01-01T11:00', 10, 'x', 'pi'),
                                 ('01-02T10:00', 40, 'x', 'pi'), exclude=rules)['summary']['totals']
            self.assertEqual({key: value / 60 for key, value in totals.items() if value}, expected)

    def test_unclaimed_sessions_only_count_when_selected(self):
        work = [('01-01T10:00', 40, 'x', 'pi'), ('01-01T12:00', 20, 'a', 'pi'), ('01-01T12:20', 10, 'x', 'pi')]
        for params, rows, unclaimed in (({}, [('A', 30, 30)], 2400), ({'project': 'none'}, [(None, 40, 30)], 2400),
                                        ({'project': 'A'}, [('A', 30, 30)], 0)):
            with self.subTest(params=params):
                params = {'date': 'all', 'group_by': 'project'} | params
                self.assertEqual(self.rows(params, *work), rows)
                self.assertEqual(self.report(params, *work)['summary']['totals']['unclaimed_seconds'], unclaimed)

    def test_time_matching_several_projects_counts(self):
        both = [{'id': name, 'name': name, 'over': [], 'patterns': {'project': ['^x$']}} for name in 'ab']
        self.assertEqual(self.rows({'date': 'all', 'group_by': 'project'}, ('01-01T10:00', 40, 'x', 'pi'),
                                   projects=both), [('Several projects', 40, 30)])

    def test_time_per_project_ignores_what_is_selected(self):
        work = [('01-31T23:40', 40, 'a', 'pi'), ('01-31T23:50', 20, 'b', 'git'), ('02-02T10:00', 40, 'c', 'pi')]
        for params in ({}, {'project': 'B'}, {'project': 'none'}, {'task': 'none'}):
            with self.subTest(params=params):
                result = self.report({'date': '2026-02', **params}, *work)
                self.assertEqual(result['project_seconds'], {'a': 900, 'b': 900, 'none': 2400, 'unclaimed': 2400})
        result = self.report({'date': '2026-02', 'project': 'A', 'source': 'git'}, *work)
        self.assertEqual(result['project_seconds'], {'a': 900, 'b': 900})

    def test_time_per_task_ignores_what_is_selected(self):
        task = {'id': 't', 'name': 'T', 'parent': 'a', 'patterns': {'source': ['^git$']}}
        work = [('01-01T10:00', 60, 'a', 'git'), ('01-01T12:00', 30, 'a', 'pi'), ('01-01T14:00', 30, 'b', 'pi')]
        for params in ({}, {'task': 'T'}, {'task': 'none', 'project': 'A'}):
            with self.subTest(params=params):
                self.assertEqual(self.report({'date': 'all', **params}, *work, tasks=[task])['task_seconds'],
                                 {'t': 3600, 'none': 3600})

    def subtasks(self):
        """One subtask takes 60 minutes, and another one 15 of them."""
        tasks = [{'id': name, 'name': name.upper(), 'parent': parent, 'patterns': {'source': [f'^{source}$']}} 
                 for name, source, parent in (('t', 'fish', 'a'), ('x', 'pi', 't'), ('y', 'git', 't'))]
        return [('01-01T10:00', 60, 'a', 'pi'), ('01-01T10:20', 14, 'a', 'git'), ('01-01T12:00', 30, 'a', 'fish')], tasks

    def test_subtasks_add_up_to_their_parent(self):
        work, tasks = self.subtasks()
        divided = [('X', 60, 60), ('Y', 15, 30), (None, 30, 30)]
        for params, rows in (({}, [('T', 105, 120)]), ({'task': 'A'}, [('T', 105, 120)]), ({'task': 'T'}, divided),
                             ({'task': 'A/T'}, divided), ({'task': 'Y'}, [(None, 15, 30)]),
                             ({'task': 'T', 'subtask': 'none'}, [(None, 30, 30)]), ({'group_by': 'subtask'}, divided),
                             ({'group_by': 'project'}, [('A', 105, 120)])):
            with self.subTest(params=params):
                result = self.report({'date': 'all', 'group_by': 'task'} | params, *work, tasks=tasks)
                self.assertEqual([(*row['group'].values(), row['actual_seconds'] / 60, row['rounded_seconds'] / 60)
                                  for row in result['summary']['rows']], rows)
                totals = result['summary']['totals']
                elapsed, total = sum(row[1] for row in rows), sum(row[2] for row in rows)
                self.assertEqual((totals['elapsed_seconds'] / 60, totals['rounded_seconds'] / 60), (min(elapsed, 90), total))
                self.assertEqual(sum(session['selected_rounded_seconds'] for session in result['sessions']) / 60, total)
                self.assertEqual(result['project_seconds'], {'a': 7200})
                self.assertEqual(result['task_seconds'], {'t': 7200, 'x': 3600, 'y': 1800})

    def test_sessions_need_review_until_they_are_at_a_leaf(self):
        task = {'id': 't', 'name': 'T', 'parent': 'a', 'patterns': {'source': ['^git$']}}
        work = [('01-01T10:00', 60, 'a', 'git'), ('01-01T12:00', 30, 'a', 'pi'), ('01-01T14:00', 5, 'a', 'pi'),
                ('01-01T16:00', 30, 'x', 'pi')]
        leaf = {'id': 'u', 'name': 'U', 'parent': 't', 'patterns': {}}
        for tasks, params, counts, shown in (([task], {}, {'a': 1}, ['12', '16']), ([task], {'task': 'T'}, {'a': 1}, []),
                                             ([task, leaf], {}, {'a': 2, 't': 1}, ['10', '12', '16']),
                                             ([task, leaf | {'archived': True}], {}, {'a': 1}, ['12', '16']), ([], {}, {}, ['16'])):
            with self.subTest(tasks=tasks, params=params):
                result = self.report({'date': 'all', **params}, *work, tasks=tasks)
                self.assertEqual((result['review_count'], result['review_counts']), (counts.get('a', 0) + 1, counts | {'none': 1}))
                self.assertEqual([session['start'][11:13] for session in result['sessions']
                                  if any(part['needs_review'] for part in session['parts'])],
                                 shown)

    def test_sessions_explain_which_rules_detected_their_tasks(self):
        tasks = [{'id': name, 'name': name, 'parent': 'a', 'patterns': patterns}
                 for name, patterns in (('x', {'source': ['^p'], 'machine': ['i$', 'none']}), ('y', {'type': ['other']}))]
        ledger = self.ledger(('01-01T10:00', 20, 'a', 'pi'), ('01-01T10:20', 20, 'a', 'git'),
                             ('01-01T10:40', 20, 'a', 'pi'), tasks=tasks)
        rules = detail(ledger, ledger.sessions[0])['task_rules']
        self.assertEqual([(rule['task_id'], rule['key'], rule['regex'], rule['count'], rule['values']) for rule in rules],
                         [('x', 'machine', 'i$', 2, [['machine', 'pi']]), ('x', 'source', '^p', 2, [['source', 'pi']]),
                          ('a', 'project', '^a$', 1, [['project', 'a']])])

    def test_pending_dates_are_local(self):
        task = {'id': 't', 'name': 'T', 'parent': 'a', 'patterns': {'source': ['^git$']}}
        ledger = self.ledger(('01-01T23:30', 60, 'a', 'pi'), ('01-05T10:00', 60, 'a', 'git'), tasks=[task],
                             policy=POLICY | {'timezone': 'Europe/Berlin'})
        self.assertEqual(pending_dates(ledger), ['2026-01-02'])

    def test_chart_adds_up_to_the_total(self):
        work = [('01-31T23:40', 30, 'a', 'pi'), ('02-01T00:10', 10, 'b', 'pi'), ('02-02T10:00', 40, 'c', 'pi')]
        for params, unit, count in (({'date': '2026-02'}, 'day', 28), ({'date': '2026'}, 'month', 12),
                                    ({'date': 'all'}, 'day', 3), ({'after': '2020-02-03'}, 'year', 7),
                                    ({'date': '2026-02', 'project': 'B'}, 'day', 28), ({'date': '2026-01-31'}, 'hour', 24),
                                    ({'date': '2026-02', 'project': 'none'}, 'day', 28)):
            with self.subTest(params=params):
                result = self.report(params, *work)
                chart = result['chart']
                self.assertEqual((chart['unit'], len(chart['columns'])), (unit, count))
                self.assertAlmostEqual(sum(sum(column['tasks'].values()) for column in chart['columns']),
                                       result['summary']['totals']['rounded_seconds'], places=3)
                self.assertAlmostEqual(sum(row['seconds'] for column in chart['columns'] for row in column['elapsed']),
                                       result['summary']['totals']['elapsed_seconds'], places=3)

    def test_chart_of_a_day_counts_repeated_and_missing_hours(self):
        for day, start, count, expected in (('2026-10-25', '10-25T00:30', 25, {'02:00+02:00': 30, '02:00+01:00': 60, '03:00+01:00': 30}),
                                            ('2026-03-29', '03-29T00:30', 23, {'01:00+01:00': 30, '03:00+02:00': 60, '04:00+02:00': 30})):
            with self.subTest(day=day):
                chart = self.report({'date': day}, (start, 120, 'a', 'pi'), policy=POLICY | {'timezone': 'Europe/Berlin'})['chart']
                self.assertEqual(len(chart['columns']), count)
                self.assertEqual({column['date'][11:]: column['tasks']['a'] / 60 for column in chart['columns'] if column['tasks']}, expected)

    def test_chart_is_divided_by_the_level_below(self):
        work, tasks = self.subtasks()
        for params, rounded, elapsed in (({}, {'a': 120}, {'a': 90}), ({'project': 'A'}, {'t': 120}, {'t': 90}),
                                         ({'task': 'T'}, {'x': 60, 'y': 30, 't': 30}, {'x': 45, 'xy': 15, 't': 30}),
                                         ({'task': 'Y'}, {'y': 30}, {'y': 15})):
            with self.subTest(params=params):
                column = self.report({'date': '2026-01'} | params, *work, tasks=tasks)['chart']['columns'][0]
                self.assertEqual({task: value / 60 for task, value in column['tasks'].items()}, rounded)
                self.assertEqual({''.join(row['tasks']): row['seconds'] / 60 for row in column['elapsed']}, elapsed)

    def test_chart_shows_which_projects_were_worked_on_at_once(self):
        work = [('01-01T10:00', 60, 'a', 'pi'), ('01-01T10:30', 10, 'b', 'git')]
        for params, expected in (({}, {'a': 50, 'ab': 10}), ({'project': 'B'}, {'b': 10})):
            with self.subTest(params=params):
                result = self.report({'date': '2026-01'} | params, *work)
                self.assertEqual({''.join(row['tasks']): row['seconds'] / 60
                                  for row in result['chart']['columns'][0]['elapsed']}, expected)
        self.assertEqual([(lane['start'] / 60, lane['end'] / 60, lane['projects']) for lane in result['sessions'][0]['lanes']],
                         [(0, 30, ['a']), (30, 40, ['a', 'b']), (40, 60, ['a'])])

    def test_invalid_queries_are_rejected(self):
        for params in ({'date': '202603'}, {'after': '2026-03-01', 'before': '2026-03-01'},
                       {'group_by': 'task,task'}, {'group_by': 'type'}, {'unknown': 'x'}, {'project': 'missing'}):
            with self.subTest(params=params), self.assertRaises(ValueError):
                self.report(params)

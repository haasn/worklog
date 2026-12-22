import json
import unittest
from datetime import datetime

from worklog.report.engine import build
from worklog.report.summary import filtered_sessions, summarize


def session(id, start, end, **fields):
    actual = (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()
    return dict(id=id, start=start, end=end, actual_seconds=actual, measured_seconds=actual,
                rounded_seconds=-(-actual // 900) * 900, status='assigned', task_id='a',
                evidence=[], candidates=[], reasons=[]) | fields


class SummaryTest(unittest.TestCase):
    policy = dict(timezone='UTC', inactivity_grace='10m', rounding='15m')
    records = dict(tasks=[dict(id=id, name='Task', color='#000000', archived=False) for id in ('a', 'b')],
                   rules=[], decisions=[])

    def summary(self, sessions, query, **policy):
        return summarize(dict(sessions=sessions, stale=[]), self.policy | policy, self.records, query)

    def test_summarize_allocates_one_rounding_across_calendar_groups_and_periods(self):
        work = session('s', '2026-01-31T23:56:00Z', '2026-02-01T00:06:00Z')
        groups = 'year, month, day, task'
        jan, feb = self.summary([work], {'date': '2026', 'group_by': groups})['rows']
        self.assertEqual(jan, {
            'group': {'year': '2026', 'month': '2026-01', 'day': '2026-01-31', 'task': 'Task'},
            'task_id': 'a', 'actual_seconds': 240, 'rounded_seconds': 360,
            'session_count': 1, 'session_ids': ['s'],
        })
        monthly = self.summary([work], {'date': '2026-02', 'group_by': groups})
        self.assertEqual(monthly['period'], {'start': '2026-02-01', 'end_exclusive': '2026-03-01', 'timezone': 'UTC'})
        self.assertEqual(monthly['rows'], [feb])
        self.assertEqual(monthly['totals']['actual_seconds'], 360)
        self.assertEqual(monthly['totals']['rounded_seconds'], 540)
        clipped = self.summary([work], {'date': '2026', 'after': '2026-02-01', 'before': '2026-02-02'})
        self.assertEqual(clipped['period']['end_exclusive'], '2026-02-02')
        self.assertEqual(clipped['totals'], monthly['totals'])

    def test_summarize_uses_the_supplied_actual_and_rounded_seconds(self):
        work = session('s', '2026-03-01T23:59:55Z', '2026-03-02T00:00:05Z',
                       actual_seconds=6.5, rounded_seconds=6.5, measured_seconds=3)
        report = self.summary([work], {'after': '2026-03-02'}, rounding='0m')
        self.assertEqual(report['totals']['actual_seconds'], 3.25)
        self.assertEqual(report['totals']['rounded_seconds'], 3.25)

    def test_summarize_reconciles_dst_by_elapsed_time(self):
        for start, end, day, elapsed in (
                ('2026-03-08T04:50:00Z', '2026-03-09T04:10:00Z', '2026-03-08', 23 * 3600),
                ('2026-11-01T03:50:00Z', '2026-11-02T05:10:00Z', '2026-11-01', 25 * 3600)):
            with self.subTest(day=day):
                work = session('s', start, end)
                report = self.summary([work], {'group_by': 'day'}, timezone='America/New_York')
                rows = report['rows']
                self.assertEqual([r['actual_seconds'] for r in rows], [600, elapsed, 600])
                self.assertAlmostEqual(sum(r['rounded_seconds'] for r in rows), work['rounded_seconds'])
                single = self.summary([work], {'date': day, 'group_by': 'day'}, timezone='America/New_York')
                self.assertEqual(single['rows'], [rows[1]])

    def test_summarize_skips_a_nonexistent_local_day(self):
        work = session('s', '2011-12-30T09:50:00Z', '2011-12-30T10:10:00Z')
        report = self.summary([work], {'group_by': 'day'}, timezone='Pacific/Apia')
        self.assertEqual([(r['group']['day'], r['actual_seconds']) for r in report['rows']],
                         [('2011-12-29', 600), ('2011-12-31', 600)])
        self.assertEqual(self.summary([work], {'date': '2011-12-30'}, timezone='Pacific/Apia')['rows'], [])

    def test_summarize_keeps_status_totals_and_task_ids_distinct(self):
        sessions = [session(str(i), f'2026-03-01T0{i}:00:00Z', f'2026-03-01T0{i}:01:00Z', **fields)
                    for i, fields in enumerate(({}, {'task_id': 'b'}, {},
                                               {'status': 'unassigned', 'task_id': None},
                                               {'status': 'conflict', 'task_id': None},
                                               {'status': 'excluded', 'task_id': None}))]
        report = self.summary(list(reversed(sessions)), {})
        self.assertEqual(report['version'], 1)
        self.assertEqual(report['policy'], self.policy)
        self.assertEqual(report['period'], {'start': None, 'end_exclusive': None, 'timezone': 'UTC'})
        self.assertEqual(report['group_by'], ['task'])
        self.assertEqual([(r['group']['task'], r['task_id'], r['session_count'], r['session_ids'])
                          for r in report['rows']],
                         [('Task', 'a', 2, ['0', '2']), ('Task', 'b', 1, ['1']), ('Unassigned', None, 1, ['3'])])
        self.assertEqual(report['totals'], dict(actual_seconds=240, rounded_seconds=3600,
                                               unassigned_seconds=60, conflict_seconds=60, excluded_seconds=60))
        self.assertEqual(report['unresolved_seconds'], 120)
        self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

    def test_summarize_filters_conjunctively_without_attributing_overlap_twice(self):
        work = session('s', '2026-03-01T00:00:00Z', '2026-03-01T00:01:00Z', evidence=[
            {'project': 'work', 'source': 'fish', 'machine': 'desktop', 'type': 'command',
             'data': {'repository': 'team/one', 'nested': {'labels': ['coding', 'other']}}},
            {'project': 'other', 'source': 'editor', 'machine': 'desktop'},
        ])
        query = {'task': 'a', 'project': 'w*', 'repository': 'team/*', 'source': 'fish',
                 'machine': 'desk*', 'type': 'command', 'data.nested.labels': 'cod*',
                 'group_by': 'project,branch,repository,source,machine'}
        report = self.summary([work], query)
        self.assertEqual(report['rows'], [
            {'group': {'project': '(multiple)', 'branch': None, 'repository': 'team/one',
                       'source': '(multiple)', 'machine': 'desktop'},
             'actual_seconds': 60, 'rounded_seconds': 900, 'session_count': 1, 'session_ids': ['s']},
        ])
        for replacement in ({'source': 'editor'}, {'task': '*'}, {'project': 'W*'},
                            {'data.repository': 'other/*'}, {'branch': '*'}):
            with self.subTest(replacement=replacement):
                self.assertEqual(self.summary([work], query | replacement)['rows'], [])

    def test_summarize_filters_and_groups_by_the_full_journal_project_identity(self):
        git = {'source': 'git', 'id': 'history', 'machine': 'host', 'type': 'git.commit',
               'ts': '2026-02-01T00:00:00Z', 'project': 'placebo'}
        agent = {'source': 'claude', 'id': 'prompt', 'machine': 'host', 'type': 'agent.prompt',
                 'ts': '2026-03-01T00:00:00Z', 'duration': 60, 'data': {'cwd': '/dev/placebo/src'}}
        report = build([git, agent], self.policy, self.records)
        query = {'date': '2026-03', 'project': 'placebo', 'source': 'claude', 'group_by': 'project'}
        row, = summarize(report, self.policy, self.records, query)['rows']
        self.assertEqual((row['group'], row['actual_seconds']), ({'project': 'placebo'}, 60))
        work, = filtered_sessions(report, self.policy, query)
        self.assertEqual(work['evidence'], [agent])
        self.assertEqual(filtered_sessions(report, self.policy, query | {'project': 'Placebo'}), [])

    def test_filtered_sessions_keeps_review_sessions_and_points_at_the_left_boundary(self):
        conflict = session('c', '2026-03-01T23:59:00Z', '2026-03-02T00:01:00Z',
                           status='conflict', task_id=None, candidates=['a'])
        excluded = session('e', '2026-03-02T00:01:00Z', '2026-03-02T00:02:00Z',
                           status='excluded', task_id=None)
        left = session('p1', '2026-03-02T00:00:00Z', '2026-03-02T00:00:00Z')
        right = session('p2', '2026-03-03T00:00:00Z', '2026-03-03T00:00:00Z')
        result = dict(sessions=[conflict, left, excluded, right], stale=['decision'])
        query = {'date': '2026-03-02'}
        self.assertEqual(filtered_sessions(result, self.policy, query), [conflict, left, excluded])
        self.assertEqual(filtered_sessions(result, self.policy, query | {'task': 'a'}), [left])
        report = summarize(result, self.policy, self.records, query)
        self.assertEqual(report['rows'], [])
        self.assertEqual(report['totals']['conflict_seconds'], 60)
        self.assertEqual(report['totals']['excluded_seconds'], 60)

    def test_summarize_rejects_invalid_queries(self):
        for query in ({'date': '202603'}, {'after': '2026-03'}, {'before': '2026-03-01T00:00:00'},
                      {'after': '2026-03-01', 'before': '2026-03-01'}, {'group_by': 'task,task'},
                      {'group_by': 'type'}, {'data..name': '*'}, {'unknown': 'value'}):
            with self.subTest(query=query), self.assertRaises(ValueError):
                self.summary([], query)

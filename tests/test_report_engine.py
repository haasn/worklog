import unittest
from datetime import UTC, datetime, timedelta

from worklog.report.engine import build

DAY = datetime(2026, 12, 21, 9, tzinfo=UTC)
POLICY = {'timezone': 'UTC', 'inactivity_grace': '10m', 'rounding': '15m'}


def event(identity, minute, *, source='pi', machine='desktop', kind='agent.prompt', **fields):
    return {'v': 1, 'source': source, 'machine': machine, 'id': identity, 'type': kind,
            'ts': (DAY + timedelta(minutes=minute)).isoformat(), **fields}


def records(**fields):
    return {'tasks': [{'id': task} for task in ('a', 'b')], 'rules': [
        {'id': task, 'task_id': task, 'match': {'project': task}} for task in ('a', 'b')], **fields}


def spans(report):
    return [(s['status'], s['task_id'], s['actual_seconds'], s['measured_seconds'],
             s['rounded_seconds']) for s in report['sessions']]


class ReportEngineTests(unittest.TestCase):
    def test_build_keeps_unrelated_points_and_shows_nearby_context(self):
        a = event('one', 0, project='a', branch='main')
        b = event('two', 2, project='b', branch='main')
        shell = event('shell', 1, source='fish', kind='shell.command')
        forge = event('forge', 2, source='github', kind='review.submitted',
                      data={'repository': 'team/a', 'item_kind': 'pull_request', 'item_number': 1})
        items = [a, b, shell, forge]
        result = build(iter(items), POLICY, records())
        self.assertEqual(len(result['sessions']), 4)
        self.assertTrue(all(s['actual_seconds'] == 0 for s in result['sessions']))
        assigned = next(s for s in result['sessions'] if s['task_id'] == 'a')
        self.assertEqual(assigned['evidence'], [a, shell])
        self.assertEqual(build(reversed(items), POLICY, records()), result)

    def test_build_does_not_bridge_across_a_branch_switch_or_forge_origin(self):
        a = event('one', 0, project='a', branch='main')
        b = event('two', 2, project='a', branch='topic')
        c = event('three', 4, project='a', branch='main')
        data = {'repository': 'team/a', 'item_kind': 'issue', 'item_number': 1}
        p = event('first.example:event:1', 0, source='forgejo', data=data)
        q = event('second.example:event:2', 4, source='forgejo', data=data)
        result = build([a, b, c, p, q], POLICY, records())
        self.assertEqual(len(result['sessions']), 5)
        self.assertTrue(all(not s['actual_seconds'] for s in result['sessions']))

    def test_build_bridges_a_scoped_agent_session_without_extending_ends(self):
        a = event('desktop:session:first', 0, duration=60)
        b = event('desktop:session:second', 8)
        result = build([a, b], POLICY, records())
        self.assertEqual(spans(result), [('unassigned', None, 480, 60, 900)])
        self.assertIn('inferred gap: shared session', result['sessions'][0]['reasons'])
        self.assertEqual(result['sessions'][0]['evidence'], [a, b])

    def test_build_unions_measurements_and_isolates_conflicting_minutes(self):
        a = event('a-local', 0, project='a', duration=600)
        same = event('a-remote', 2, machine='laptop', project='a', duration=60)
        other = event('b', 5, machine='laptop', project='b', duration=120)
        result = build([a, same, other], POLICY, records())
        self.assertEqual(spans(result), [('assigned', 'a', 300, 300, 900),
                                        ('conflict', None, 120, 120, 900),
                                        ('assigned', 'a', 180, 180, 900)])
        self.assertEqual(result['sessions'][1]['candidates'], ['a', 'b'])

    def test_build_clips_local_idle_and_does_not_infer_across_it(self):
        a = event('first', 0, project='a', duration=300)
        b = event('second', 8, project='a', duration=60)
        idle = event('idle', 3, source='activitywatch', kind='desktop.idle', duration=180)
        remote = event('remote', 4, machine='laptop', project='a', duration=60)
        result = build([a, idle, remote, b], POLICY, records())
        occupied = [s for s in result['sessions'] if s['actual_seconds']]
        self.assertEqual([(s['actual_seconds'], s['measured_seconds']) for s in occupied],
                         [(180, 180), (60, 60), (60, 60)])

    def test_build_matches_conjunctive_rules_across_a_local_dst_date(self):
        active = event('active', 0, source='activitywatch', kind='window.focus',
                       data={'repository': 'team/example', 'ui': {'tags': ['terminal', 'code']}},
                       duration=26 * 3600)
        active['ts'] = '2026-03-08T04:30:00Z'  # 23:30 on March 7 in New York.
        catalog = records(rules=[
            {'id': 'a', 'task_id': 'a', 'after': '2026-03-08', 'before': '2026-03-09',
             'match': {'repository': 'team/*', 'data.ui.tags': 'co?e', 'source': 'activitywatch'}},
            {'id': 'b', 'task_id': 'b', 'match': {'repository': 'team/*', 'branch': '*'}},
        ])
        result = build([active], dict(POLICY, timezone='America/New_York', rounding='0m'), catalog)
        self.assertEqual(spans(result), [('unassigned', None, 1800, 1800, 1800),
                                        ('assigned', 'a', 23 * 3600, 23 * 3600, 23 * 3600),
                                        ('unassigned', None, 9000, 9000, 9000)])

    def test_build_deduplicates_heartbeat_copies_without_changing_original_evidence(self):
        first = event('beat', 0, source='activitywatch', kind='window.focus', duration=15)
        longer = dict(first, duration=55)
        result = build([longer, first, dict(first, machine='laptop')], POLICY, records())
        self.assertEqual(spans(result), [('unassigned', None, 55, 55, 900)])
        self.assertIs(result['sessions'][0]['evidence'][0], longer)

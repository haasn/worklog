import unittest
from datetime import UTC, datetime, timedelta

from worklog.report.engine import build, reround

DAY = datetime(2026, 12, 21, 9, tzinfo=UTC)
POLICY = {'timezone': 'UTC', 'inactivity_grace': '10m', 'rounding': '1m'}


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
        self.assertEqual(spans(result), [('unassigned', None, 480, 60, 480)])
        self.assertIn('inferred gap: shared session', result['sessions'][0]['reasons'])
        self.assertEqual(result['sessions'][0]['evidence'], [a, b])

    def test_build_bridges_a_known_project_across_cwd_and_git_evidence(self):
        git = event('commit', 0, project='placebo', source='git', kind='git.commit')
        agent = event('prompt', 4, data={'cwd': '/home/user/dev/placebo/src'})
        similar = event('similar', 6, data={'cwd': '/home/user/dev/not-placebo/src'})
        lone = event('lone', 7, data={'cwd': '/home/user/dev/unknown/src'})
        explicit = event('labelled', 8, project='other', data=agent['data'])
        catalog = records(rules=[{'task_id': 'a', 'match': {'project': 'placeb?', 'source': 'pi'}},
                                 {'task_id': 'b', 'match': {'project': 'Placebo'}}])
        result = build([git, agent, similar, explicit, lone], POLICY, catalog)
        work, = [s for s in result['sessions'] if s['actual_seconds']]
        self.assertEqual((work['task_id'], work['actual_seconds'], work['measured_seconds']), ('a', 240, 0))
        self.assertIn('inferred gap: shared project', work['reasons'])
        self.assertEqual(work['evidence'], [git, agent])
        self.assertEqual(work['evidence_projects'], ['placebo', 'placebo'])
        self.assertNotIn('project', agent)
        self.assertEqual({s['evidence_projects'][0] for s in result['sessions'] if not s['actual_seconds']},
                         {'other', 'placebo', 'src'})

    def test_build_does_not_bridge_unrelated_forge_items_by_repository_basename(self):
        events = [event(f'host:event:{i}', i, source='forgejo', data={
            'repository': repository, 'item_kind': 'issue', 'item_number': number})
            for i, (repository, number) in enumerate((('team/foo', 1), ('team/foo', 2), ('elsewhere/foo', 1)))]
        sessions = build(events, POLICY, records())['sessions']
        self.assertEqual([s['evidence_projects'] for s in sessions], [['foo']] * 3)
        self.assertEqual([s['actual_seconds'] for s in sessions], [0, 0, 0])

    def test_build_unions_measurements_and_isolates_conflicting_minutes(self):
        a = event('a-local', 0, project='a', duration=600)
        same = event('a-remote', 2, machine='laptop', project='a', duration=60)
        other = event('b', 5, machine='laptop', project='b', duration=120)
        result = build([a, same, other], POLICY, records())
        self.assertEqual(spans(result), [('assigned', 'a', 300, 300, 300),
                                        ('conflict', None, 120, 120, 120),
                                        ('assigned', 'a', 180, 180, 180)])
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
        self.assertEqual(spans(result), [('unassigned', None, 55, 55, 60)])
        self.assertIs(result['sessions'][0]['evidence'][0], longer)


def decision(identity, action, start, end, *ids, **fields):
    return {'id': identity, 'action': action, 'refs': [['pi', ref] for ref in ids],
            'start': (DAY + timedelta(minutes=start)).isoformat(),
            'end': (DAY + timedelta(minutes=end)).isoformat(), **fields}


class ReportDecisionTests(unittest.TestCase):
    def test_sessions_round_to_the_nearest_increment(self):
        for seconds, expected in ((899, 0), (900, 1800), (2699, 1800), (2700, 3600), (3720, 3600)):
            with self.subTest(seconds=seconds):
                work = event('work', 0, duration=seconds)
                session, = build([work], dict(POLICY, rounding='30m'), records())['sessions']
                self.assertEqual(session['rounded_seconds'], expected)

    def test_reround_matches_a_build_with_fractional_sessions_exclusions_and_points(self):
        work = event('first', 0, duration=60.000001)
        point = event('point', 15)
        excluded = decision('excluded', 'exclude', 0, 0.5, 'first')
        catalog = records(decisions=[excluded, decision('stale', 'exclude', 0, 1, 'missing')])
        initial = build([work, point], POLICY, catalog)
        for increment in ('0m', '30s', '1d'):
            with self.subTest(increment=increment):
                self.assertEqual(reround(initial, increment),
                                 build([work, point], dict(POLICY, rounding=increment), catalog))
        self.assertEqual(initial, build([work, point], POLICY, catalog))

    def test_build_bounds_overrides_and_surfaces_contradictions_and_stale_anchors(self):
        a = event('first', 0, project='a', duration=600)
        tail = event('touching', 10, machine='laptop', project='a', duration=120)
        decisions = [decision('assign', 'assign', 2, 6, 'first', task_id='b'),
                     decision('exclude', 'exclude', 4, 8, 'first'),
                     decision('missing', 'exclude', 0, 10, 'first', 'vanished'),
                     decision('moved', 'exclude', 11, 12, 'first'),
                     decision('deleted', 'exclude', 0, 10, 'vanished', deleted=True)]
        result = build([a, tail], POLICY, records(decisions=decisions))
        self.assertEqual(spans(result), [('assigned', 'a', 120, 120, 120),
                                        ('assigned', 'b', 120, 120, 120),
                                        ('conflict', None, 120, 120, 120),
                                        ('excluded', None, 120, 120, 0),
                                        ('assigned', 'a', 240, 240, 240)])
        self.assertEqual(result['stale'], ['missing', 'moved'])
        self.assertEqual(result['sessions'][2]['candidates'], ['b'])
        self.assertEqual(result, build([a, tail], POLICY, records(decisions=list(reversed(decisions)))))

    def test_build_treats_exact_assign_and_split_as_point_boundaries(self):
        a = event('first', 0, project='a', duration=300)
        p = event('point', 5, project='a')
        b = event('next', 8, project='a', duration=120)
        result = build([a, p, b], POLICY, records(decisions=[
            decision('point-only', 'assign', 5, 5, 'point', task_id='b'),
            decision('cut', 'split', 6, 6, 'next'),
        ]))
        self.assertEqual(result['stale'], [])
        self.assertEqual(spans(result), [('assigned', 'a', 360, 300, 360),
                                        ('assigned', 'b', 0, 0, 0),
                                        ('assigned', 'a', 240, 120, 240)])
        self.assertIn('decision split: cut', result['sessions'][2]['reasons'])

    def test_build_coalesces_competing_exact_overrides_into_one_review_point(self):
        a = event('first', 0, project='a', duration=600)
        result = build([a], POLICY, records(decisions=[
            decision('assign', 'assign', 5, 5, 'first', task_id='b'),
            decision('exclude', 'exclude', 5, 5, 'first'),
        ]))
        self.assertEqual(spans(result), [('assigned', 'a', 600, 600, 600),
                                        ('conflict', None, 0, 0, 0)])

    def test_build_merges_a_requested_gap_without_hiding_classification_boundaries(self):
        a = event('first', 0, project='a', duration=60)
        b = event('other-machine', 4, machine='laptop', project='a', duration=60)
        c = event('other-task', 7, project='b', duration=60)
        merged = build([a, b], POLICY, records(decisions=[decision('join', 'merge', 0, 5, 'first', 'other-machine')]))
        self.assertEqual(spans(merged), [('assigned', 'a', 300, 120, 300)])
        merge = decision('mixed', 'merge', 0, 8, 'first', 'other-task')
        mixed = build([a, c], POLICY, records(decisions=[merge]))
        self.assertEqual(spans(mixed), [('assigned', 'a', 60, 60, 60),
                                       ('unassigned', None, 360, 0, 360),
                                       ('assigned', 'b', 60, 60, 60)])
        resolution = decision('resolve-gap', 'assign', 1, 7, 'first', 'other-task', task_id='a')
        resolved = build([a, c], POLICY, records(decisions=[resolution, merge]))
        self.assertEqual(resolved['stale'], [])
        self.assertEqual(spans(resolved), [('assigned', 'a', 420, 60, 420),
                                          ('assigned', 'b', 60, 60, 60)])

    def test_build_adjusts_one_bound_and_reunions_with_untouched_time(self):
        a = event('first', 0, project='a', duration=240)
        b = event('other', 5, machine='laptop', project='b', duration=180)
        result = build([a, b], POLICY, records(decisions=[
            decision('extend', 'adjust', 0, 4, 'first', new_end=event('', 6)['ts']),
        ]))
        self.assertEqual(spans(result), [('assigned', 'a', 300, 240, 300),
                                        ('conflict', None, 60, 60, 60),
                                        ('assigned', 'b', 120, 120, 120)])
        cropped = build([a], POLICY, records(decisions=[
            decision('crop', 'adjust', 0, 4, 'first', new_start=event('', 2)['ts']),
        ]))
        self.assertEqual(spans(cropped), [('assigned', 'a', 120, 120, 120)])

    def test_build_scopes_rule_matches_to_the_tasks_literal_project(self):
        events = [event('anchor', -30, source='git', project='work[1]'),
                  event('cwd', 0, duration=60, data={'cwd': '/home/user/dev/work[1]/src'}),
                  event('similar', 15, duration=60, project='work1'),
                  event('uppercase', 30, duration=60, project='Work[1]')]
        task = {'id': 'a', 'project': 'work[1]'}
        rule = {'task_id': 'a', 'match': {'source': 'pi'}}

        def classifications(task, rule):
            return [s['task_id'] for s in build(events, POLICY, records(tasks=[task], rules=[rule]))['sessions']
                    if s['actual_seconds']]

        self.assertEqual(classifications(task, rule), ['a', None, None])
        self.assertEqual(classifications(dict(task, project=None), rule), ['a', 'a', 'a'])
        self.assertEqual(classifications(task, dict(rule, match={'project': 'work[1]'})), [None] * 3)

    def test_build_keeps_rules_for_archived_tasks_until_expired_or_deleted(self):
        a = event('first', 0, project='a', duration=60)
        rule = {'id': 'rule', 'task_id': 'a', 'match': {'project': 'a'}}
        catalog = records(tasks=[{'id': 'a', 'archived': True}], rules=[rule])
        self.assertEqual(build([a], POLICY, catalog)['sessions'][0]['task_id'], 'a')
        for inactive in ({'before': DAY.date().isoformat()}, {'deleted': True}):
            with self.subTest(inactive=inactive):
                result = build([a], POLICY, dict(catalog, rules=[rule | inactive]))
                self.assertEqual(result['sessions'][0]['status'], 'unassigned')

    def test_build_keeps_manual_assignments_to_archived_but_not_deleted_tasks(self):
        a = event('first', 0, duration=60)
        catalog = records(tasks=[{'id': 'a', 'archived': True}, {'id': 'b', 'deleted': True}],
                          rules=[], decisions=[
                              decision('archived', 'assign', 0, 1, 'first', task_id='a'),
                              decision('deleted', 'assign', 0, 1, 'first', task_id='b'),
                          ])
        result = build([a], POLICY, catalog)
        self.assertEqual(result['sessions'][0]['task_id'], 'a')
        self.assertEqual(result['stale'], ['deleted'])

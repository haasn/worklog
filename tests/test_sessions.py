import unittest
from datetime import UTC, datetime, timedelta

from worklog.report.matching import classify, entries
from worklog.report.sessions import Cache, build

DAY = datetime(2026, 1, 1, tzinfo=UTC)
MINUTE = 60 * 10**6
ORIGIN = int(DAY.timestamp()) * 10**6


def stamp(minute):
    return (DAY + timedelta(minutes=minute)).isoformat()


def event(minute, project=None, *, until=None, source='pi', machine='desktop', kind='work', **fields):
    if project is not None:
        fields['project'] = project
    if until is not None:
        fields['duration'] = (until - minute) * 60
    return {'v': 1, 'source': source, 'machine': machine, 'id': f'{minute}:{machine}:{project}:{kind}',
            'type': kind, 'ts': stamp(minute), **fields}


def points(start, end, project=None, step=5):
    return [event(minute, project) for minute in range(start, end + 1, step)]


def edit(start, end, *, cover=None, **fields):
    left, right = cover or (start, end)
    return {'id': f'edit-{start}', 'start': stamp(start), 'end': stamp(end), 'cover_start': stamp(left),
            'cover_end': stamp(right), 'excluded': False, **fields}


class SessionsTest(unittest.TestCase):
    """Projects `a`, `b` and `c` match by name; the first two have a task each. `x` is excluded."""

    def build(self, events, *edits, tasks=('a', 'b'), assigned=(), lead=0, cache=None, over={}):
        projects = [{'id': name, 'over': over.get(name, []), 'patterns': {'project': [f'^{name}$', '^ab$'] if name in 'ab' else [f'^{name}$']}} for name in 'abc']
        tasks = [{'id': name.upper(), 'parent': name, 'patterns': {'project': [f'^{name}$']}}
                 for name in tasks]
        records = {'tasks': projects + tasks, 'sessions': list(edits),
                   'exclude': [{'id': 'excluded', 'patterns': {'project': ['^x$']}}],
                   'entries': [{'ref': [entry['source'], entry['id']], 'project_id': name} for entry, name in assigned]}
        items = entries(events)
        return build(items, classify(items, records), records, 10 * MINUTE, lead=lead * MINUTE, cache=cache)

    def spans(self, *args, **kwargs):
        return [((s.start - ORIGIN) / MINUTE, (s.end - ORIGIN) / MINUTE,
                 'excluded' if s.excluded else self.task(s)) for s in self.build(*args, **kwargs)]

    def task(self, session):
        """The tasks of the longest part."""
        return '|'.join(sorted(session.parts[0].tasks)) or None

    def test_only_a_gap_over_the_grace_ends_a_session(self):
        events = [event(0, 'a'), event(10, 'c', machine='laptop'), event(20, 'a'), event(31, 'a')]
        self.assertEqual(self.spans(events), [(0, 20, 'A'), (31, 31, 'A')])

    def test_the_same_work_continues_after_the_lead_in(self):
        idle = event(12, until=14, kind='desktop.idle')
        for name, events, expected in (
                ('same task', [event(0, 'a'), event(25, 'a')], [(-15, 25, 'A')]),
                ('same project', [event(0, 'c'), event(25, 'c')], [(-15, 25, None)]),
                ('too long', [event(0, 'a'), event(26, 'a')], [(-15, 0, 'A'), (11, 26, 'A')]),
                ('another task', [event(0, 'a'), event(25, 'b')], [(-15, 0, 'A'), (10, 25, 'B')]),
                ('another project', [event(0, 'c'), event(25)], [(-15, 0, None), (25, 25, None)]),
                ('idle', [event(0, 'a'), idle, event(25, 'a')], [(-15, 0, 'A'), (14, 25, 'A')])):
            with self.subTest(name):
                self.assertEqual(self.spans(events, lead=15), expected)

    def test_a_preferred_project_gets_the_time_it_shares(self):
        events = [*points(0, 60, 'a'), *points(20, 25, 'b')]
        cache = Cache()
        for over, expected in (({}, {'a': 60, 'b': 10}), ({'b': ['a']}, {'a': 50, 'b': 10}),
                               ({'a': ['b'], 'b': ['a']}, {'a': 60, 'b': 10})):
            with self.subTest(over=over):
                session, = self.build(events, cache=cache, over=over)
                self.assertEqual({part.project: part.elapsed / MINUTE for part in session.parts}, expected)

    def test_choices_for_a_former_project_only_apply_to_its_own_work(self):
        def row(name, parent=None):
            return {'id': name, 'parent': parent, 'over': [], 'patterns': {'project': [f'^{name}$']}}
        items = entries([*points(0, 60, 'e'), *points(20, 25, 'b')])

        def parts(parent, **choice):
            records = {'tasks': [row('a'), row('e', 'a'), row('b', parent), row('d', 'b'), row('c')], 'entries': [],
                       'exclude': [], 'sessions': [edit(0, 60, **choice)]}
            session, = build(items, classify(items, records), records, 10 * MINUTE)
            return {(part.project, *part.tasks): (part.elapsed / MINUTE, part.chosen) for part in session.parts}
        rest = {('a', 'e'): (60, False)}
        for choice, before, after in (
                ({'tasks': {'b': 'd'}}, rest | {('b', 'd'): (10, True)}, rest | {('a', 'd'): (10, True)}),
                ({'tasks': {'b': 'b'}}, rest | {('b',): (10, True)}, rest | {('a', 'b'): (10, True)}),
                ({'tasks': {'b': None}}, rest | {('b',): (10, True)}, rest | {('a', 'b'): (10, True)}),
                ({'tasks': {'a': 'c'}}, {('c',): (60, True), ('b',): (10, False)}, {('c',): (60, True)}),
                ({'ignored': ['b']}, rest, rest)):
            with self.subTest(choice=choice):
                self.assertEqual(parts(None, **choice), before)
                self.assertEqual(parts('a', **choice), after)

    def test_only_hard_evidence_wins_over_other_projects(self):
        tab = event(20, 'b', until=30, kind='window.focus')
        session, = self.build([*points(0, 60, 'a'), tab, event(50, 'b')], over={'b': ['a']})
        self.assertEqual({part.project: part.elapsed / MINUTE for part in session.parts}, {'a': 55, 'b': 15})

    def test_cached_sessions_follow_changes_elsewhere(self):
        late = [event(1000, 'a'), event(1005, 'a')]
        cache = Cache()
        for events, edits in ((late, []), ([event(0, 'b'), *late], []),
                              ([event(0, 'b'), *late], [edit(500, 1000, task_id='B')]),
                              ([event(0, 'b'), event(400, 'b', until=990), *late], [])):
            self.assertEqual(self.build(events, *edits, cache=cache), self.build(events, *edits))

    def test_lead_in_stops_at_whatever_is_known(self):
        idle = event(70, until=90, kind='desktop.idle')
        events = [event(0, 'a'), event(10, 'b'), event(20, 'a'), event(40, 'a'), event(100, 'a'), event(200, 'a'),
                  event(300, 'x')]
        plain = self.build([idle, *events], edit(195, 200, task_id=None))
        early = self.build([idle, *events], edit(195, 200, task_id=None), lead=30)
        minutes = [((session.start - ORIGIN) / MINUTE, (session.end - ORIGIN) / MINUTE) for session in early]
        self.assertEqual(minutes, [(-30, 20), (20, 40), (90, 100), (195, 200), (270, 300)])
        self.assertEqual([session.id for session in early], [session.id for session in plain])
        self.assertEqual(sum(part.elapsed for part in early[1].parts), 20 * MINUTE)

    def test_focused_windows_only_extend_other_evidence(self):
        def focus(start, end, project):
            return event(start, project, until=end, kind='window.focus')
        done = event(35, 'b')
        for name, events, edits, expected in (
                ('review', [focus(0, 30, 'b'), event(30, 'b')], (), [[('b', 'B', 30)]]),
                ('another tab', [focus(0, 15, 'b'), focus(15, 20, 'a'), focus(20, 35, 'b'), done], (), [[('b', 'B', 35)]]),
                ('interrupted', [focus(0, 20, 'b'), *points(20, 39, 'a'), focus(40, 60, 'b'), event(60, 'b')], (),
                 [[('b', 'B', 20)], [('a', 'A', 20)], [('b', 'B', 20)]]),
                ('stray tab', [*points(0, 60, 'a'), focus(31, 33, 'b')], (), [[('a', 'A', 60)]]),
                ('only reading', [focus(0, 40, 'b')], (), [[(None, None, 40)]]),
                ('labelled', [focus(0, 40, 'b')], [edit(0, 40, task_id='B')], [[('b', 'B', 40)]])):
            with self.subTest(name):
                self.assertEqual([[(part.project, next(iter(part.tasks), None), part.elapsed / MINUTE) for part in session.parts]
                                  for session in self.build(events, *edits)], expected)
        chat = event(0, 'b', source='firefox', kind='web.visit', data={'page': 'app.slack.com/client/T1/D1'})
        self.assertEqual([[part.project for part in session.parts] for events in ([chat], [chat, event(5, 'b')])
                          for session in self.build(events)], [[None], ['b']])
        tab = focus(0, 40, 'b')
        session, = self.build([tab], assigned=[(tab, 'a')])
        self.assertEqual([part.project for part in session.parts], ['a'])

    def test_a_few_visits_do_not_prove_work(self):
        def visits(*minutes):
            return [event(minute, 'b', source='firefox', kind='web.visit', data={'page': 'git.example'}) for minute in minutes]
        for name, events, expected in (('twice', visits(0, 5), None), ('in one minute', visits(0, .2, .4, .6), None),
                                       ('reading', visits(0, 5, 10), 'b'), ('supported', [*visits(0), event(5, 'b')], 'b')):
            with self.subTest(name):
                self.assertEqual([part.project for session in self.build(events) for part in session.parts], [expected])

    def test_routine_commands_and_mirrored_pushes_do_not_prove_work(self):
        def found(kind, **fields):
            return [part.project for session in self.build([event(0, 'b', kind=kind, **fields)]) for part in session.parts]
        self.assertEqual([found('agent.command', data={'text': text}) for text in ('/exit', '/plan it')], [[None], ['b']])
        self.assertEqual([found('git.push', branch=branch) for branch in ('master', 'topic')], [[None], ['b']])

    def test_shell_commands_do_not_prove_work_but_keep_a_session_going(self):
        def command(minute, project=None):
            return event(minute, project, source='fish', kind='shell.command')
        for name, events, expected in (('alone', [command(0, 'b')], [[None]]), ('supported', [command(0, 'b'), event(5, 'b')], [['b']]),
                                       ('other work', [event(0, 'a'), command(5, 'b'), event(10, 'a')], [['a']]),
                                       ('before work', [command(0), command(8), event(16, 'c')], [['c']])):
            with self.subTest(name):
                self.assertEqual([[part.project for part in session.parts] for session in self.build(events)], expected)

    def test_a_gap_within_a_project_stays_in_the_session(self):
        for name, between, expected in (('unknown', event(10), [['a']]), ('another directory', event(10, 'other'), [[None]])):
            with self.subTest(name):
                events = [event(0, 'a'), between, event(20, 'ab')]
                self.assertEqual([[part.project for part in session.parts] for session in self.build(events, over={'a': ['b']})], expected)

    def test_commands_around_a_match_belong_to_it_for_longer_than_windows(self):
        for name, kind, expected in (('commands', 'work', [['c']]), ('windows', 'window.focus', [[None]])):
            with self.subTest(name):
                events = [*(event(minute, kind=kind) for minute in (0, 8)), event(16, 'c')]
                self.assertEqual([[part.project for part in session.parts] for session in self.build(events)], expected)

    def test_excluded_activity_is_separate_from_work(self):
        def window(start, end, project=None):
            return event(start, project, until=end, kind='window.focus')
        first = event(0, 'x', until=30)
        for name, events, options, expected in (
                ('alone', [first], {}, [[('excluded', 30)]]),
                ('before work', [event(0, 'x', until=40), event(40, 'a', until=100)], {}, [[('excluded', 40)], [('a', 60)]]),
                ('within work', [event(0, 'a', until=30), event(30, 'x', until=40), event(40, 'a', until=60)], {},
                 [[('a', 50), ('excluded', 10)]]),
                ('during work', [first, event(0, 'a', until=30)], {}, [[('a', 30)]]),
                ('other windows', [event(0, 'x'), window(0, 14), event(15, 'x')], {}, [[('excluded', 15)]]),
                ('a window', [window(0, 30, 'x')], {}, [[('excluded', 30)]]),
                ('a project by hand', [first], {'assigned': [(first, 'a')]}, [[('a', 30)]]),
                ('a task by hand', [first], {'edits': [edit(0, 30, task_id='A')]}, [[('a', 30)]])):
            with self.subTest(name):
                sessions = self.build(events, *options.pop('edits', ()), **options)
                self.assertEqual([[(part.project, part.elapsed / MINUTE) for part in session.parts]
                                  for session in sessions], expected)

    def test_switching_tasks_splits_unless_brief(self):
        self.assertEqual(self.spans(points(0, 30, 'a') + points(35, 60, 'b')), [(0, 35, 'A'), (35, 60, 'B')])
        brief = points(0, 30, 'a') + points(35, 40, 'b') + points(45, 60, 'a')
        self.assertEqual(self.spans(brief), [(0, 60, 'A')])

    def test_alternating_or_overlapping_tasks_share_a_session(self):
        alternating = [event(minute, 'ab'[minute // 5 % 2]) for minute in range(0, 60, 5)] + [event(60)]
        self.assertEqual(self.parts(alternating), [('a', 'A', 30), ('b', 'B', 30)])
        overlapping = [event(0, 'a', until=60), event(0, 'b', until=60, machine='laptop')]
        self.assertEqual(self.parts(overlapping), [('a', 'A', 60), ('b', 'B', 60)])
        session, = self.build([event(0, 'a', until=60), event(20, 'b', until=30, machine='laptop')])
        self.assertEqual([((share.start - ORIGIN) / MINUTE, (share.end - ORIGIN) / MINUTE, sorted(project for project, _ in share.works))
                          for share in session.shares], [(0, 20, ['a']), (20, 30, ['a', 'b']), (30, 60, ['a'])])

    def test_work_without_a_task_joins_a_task_of_the_same_project(self):
        plain = event(0, 'a', kind='plain')
        projects = [{'id': name, 'over': [], 'patterns': {'project': [f'^{name}$']}} for name in 'ac']
        task = {'id': 'A', 'parent': 'a', 'patterns': {'type': ['^tagged$']}}
        records = {'tasks': [*projects, task], 'entries': [], 'exclude': [], 'sessions': []}
        for other, expected in (('a', ['A']), ('c', [None, 'A'])):
            items = entries([dict(plain, project=other), dict(event(9, other), type='plain'),
                             event(18, 'a', kind='tagged'), event(27, 'a'), event(36, 'a')])
            with self.subTest(other=other):
                sessions = build(items, classify(items, records), records, 10 * MINUTE)
                self.assertEqual([self.task(session) for session in sessions], expected)

    def test_work_without_a_task_splits_between_projects_unless_brief(self):
        def spans(*args):
            return [span[:2] for span in self.spans(*args, tasks=())]
        self.assertEqual(spans(points(0, 30, 'a') + points(35, 60, 'b')), [(0, 35), (35, 60)])
        self.assertEqual(spans(points(0, 30, 'a') + points(35, 40, 'b') + points(45, 60, 'a')), [(0, 60)])
        # Both projects match for a while, which fits either of them.
        self.assertEqual(spans(points(0, 30, 'a') + points(35, 55, 'ab') + points(60, 90, 'b')), [(0, 60), (60, 90)])
        # An edited session does not grow into another project.
        events = points(0, 30, 'a') + points(35, 60, 'b')
        self.assertEqual(spans(events, edit(0, 35)), [(0, 35), (35, 60)])
        self.assertEqual(spans(events, edit(0, 20)), [(0, 35), (35, 60)])
        # Labelling one part of it does not join another session either.
        events += [event(12, 'b'), event(15, 'a')]
        self.assertEqual(spans(events, edit(0, 35, tasks={'b': None})), [(0, 35), (35, 60)])

    def test_unmatched_activity_splits_off_unless_brief(self):
        events = points(0, 20, 'c') + points(25, 25) + points(30, 50, 'c')
        self.assertEqual(len(self.build(events)), 1)
        events = points(0, 20, 'c') + points(25, 60) + points(65, 85, 'c')
        first, other, last = self.build(events)
        self.assertEqual((other.unclaimed, other.end - other.start), (True, 45 * MINUTE))

    def test_unmatched_activity_between_the_same_work_belongs_to_it(self):
        for gap, project, expected in ((25, 'c', 1), (30, 'c', 3), (25, 'b', 3)):
            events = points(0, 20, 'c') + points(25, 15 + gap) + points(20 + gap, 40 + gap, project)
            with self.subTest(gap=gap, project=project):
                self.assertEqual(len(self.build(events, tasks=())), expected)

    def test_edited_sessions_are_claimed_by_enough_project_time(self):
        for minutes, unclaimed in ((5, True), (20, False)):
            events = points(0, minutes, 'c') + points(minutes, 90)
            with self.subTest(minutes=minutes):
                session, = self.build(events, edit(0, 90))
                self.assertEqual((session.unclaimed, [part[:3] for part in session.parts]),
                                 (unclaimed, [(None if unclaimed else 'c', frozenset(), 90 * MINUTE)]))

    def test_idle_clips_measured_time_and_only_bridges_the_grace(self):
        def spans(until):
            idle = event(20, until=until, source='activitywatch', kind='desktop.idle')
            return self.build([event(0, 'a', until=60), idle, event(5, 'a', until=6, machine='laptop')])
        short, = spans(28)
        self.assertEqual((short.end - short.start, short.measured), (60 * MINUTE, 52 * MINUTE))
        self.assertEqual([s.end - s.start for s in spans(40)], [20 * MINUTE, 20 * MINUTE])

    def parts(self, *args, **kwargs):
        session, = self.build(*args, **kwargs)
        return [(part.project, *sorted(part.tasks), part.elapsed / MINUTE) for part in session.parts]

    def test_parts_get_every_block_in_which_they_match(self):
        # Of 24 blocks, 4 only match a, 10 only b, 6 both, and 4 neither.
        kinds = 'aabb..bbXXXbbXXXbbaa..bb'
        events = [event(5 * number + offset, project) for number, kind in enumerate(kinds)
                  for offset, project in ((1, 'a' if kind in 'aX' else None), (3, 'b' if kind in 'bX' else None))]
        self.assertEqual(self.parts(events, edit(0, 120), tasks=()), [('b', 96), ('a', 60)])
        # The last block is shorter.
        self.assertEqual(self.parts([event(0, 'a', until=11), event(11, 'b', until=12)], tasks=()),
                         [('a', 12), ('b', 2)])
        # Both projects match, which only counts without a clear match.
        self.assertEqual(self.parts([event(0, 'a', until=10), event(4, 'ab', until=20)], tasks=()),
                         [('a', 10), ('several', 10)])

    def test_tasks_of_one_project_have_separate_parts(self):
        projects = [{'id': 'a', 'over': [], 'patterns': {'project': ['^a$']}}]
        tasks = [{'id': name, 'parent': 'a', 'patterns': {'branch': [f'^{name}']}} for name in ('x', 'xy')]
        for branches, expected in ((('x', None, 'z', 'x'), {('x',): 20}),
                                   ((None, 'x', None, 'xy'), {('x',): 15, ('x', 'xy'): 5})):
            items = entries([event(5 * number, 'a', until=5 * number + 5, **({'branch': name} if name else {}))
                             for number, name in enumerate(branches)])
            records = {'tasks': projects + tasks, 'entries': [], 'exclude': [], 'sessions': []}
            with self.subTest(branches=branches):
                session, = build(items, classify(items, records), records, 10 * MINUTE)
                self.assertEqual({tuple(sorted(part.tasks)): part.elapsed / MINUTE for part in session.parts}, expected)

    def test_chosen_tasks_apply_to_their_projects(self):
        events = points(0, 60, 'a') + points(2, 60, 'c')
        self.assertEqual(self.parts(events, edit(0, 60, task_id='A')), [('a', 'A', 60), ('c', 60)])
        self.assertEqual(self.parts(events, edit(0, 60, task_id='B')), [('b', 'B', 60)])
        self.assertEqual(self.parts(events, edit(0, 60, task_id=None)), [('a', 60), ('c', 60)])
        self.assertEqual(self.parts(events, edit(0, 60, task_id='a')), [('a', 60), ('c', 60)])
        self.assertEqual(self.parts(events, edit(0, 60, tasks={'c': 'a'}, task_id='a')), [('a', 60)])
        self.assertEqual(self.parts([], edit(0, 30, task_id='A')), [('a', 'A', 30)])
        for tasks, expected in (({'c': 'B'}, [('a', 'A', 60), ('b', 'B', 60)]), ({'a': None}, [('a', 60), ('c', 60)]),
                                ({'a': 'gone'}, [('a', 'A', 60), ('c', 60)])):
            with self.subTest(tasks=tasks):
                self.assertEqual(self.parts(events, edit(0, 60, tasks=tasks)), expected)
        self.assertEqual(self.parts(events, edit(0, 60, task_id='A', tasks={'c': 'B'})),
                         [('a', 'A', 60), ('b', 'B', 60)])

    def test_edited_sessions_replace_what_they_cover(self):
        events = points(0, 60, 'a')
        self.assertEqual(self.spans(events, edit(0, 60, task_id='B')), [(0, 60, 'B')])
        self.assertEqual(self.spans(events, edit(0, 60, task_id=None)), [(0, 60, None)])
        self.assertEqual(self.spans(events, edit(0, 60, excluded=True)), [(0, 60, 'excluded')])
        self.assertEqual(self.spans(events, edit(0, 25), edit(25, 60, task_id='B')), [(0, 25, 'A'), (25, 60, 'B')])
        self.assertEqual(self.spans(events, edit(10, 70, cover=(0, 60))), [(10, 70, 'A')])
        self.assertEqual(self.spans([], edit(0, 30, task_id='A')), [(0, 30, 'A')])
        self.assertEqual(self.spans(events + points(65, 85, 'b'), edit(0, 65, task_id=None)),
                         [(0, 65, None), (65, 85, 'B')])
        # Time which was cut from one session can be part of another.
        self.assertEqual(self.spans(events, edit(30, 60, cover=(0, 60)), edit(10, 20)), [(0, 20, 'A'), (30, 60, 'A')])
        self.assertEqual(self.spans(events, edit(0, 30, cover=(0, 60)), edit(40, 60)), [(0, 30, 'A'), (40, 60, 'A')])
        # A deleted task falls back to detection.
        self.assertEqual(self.spans(events, edit(0, 60, task_id='gone')), [(0, 60, 'A')])
        self.assertEqual(self.spans(events, edit(0, 20, cover=(0, 60), task_id='gone')), [(0, 20, 'A')])
        self.assertEqual(self.spans(events, edit(0, 60, task_id='gone', excluded=True)), [(0, 60, 'excluded')])

    def test_edits_do_not_change_the_sessions_around_them(self):
        # Without the short session, those around it would be one.
        events = points(0, 30, 'a') + points(36, 60, 'b') + points(66, 86, 'a')
        before = self.spans(events)
        self.assertEqual(before, [(0, 36, 'A'), (36, 66, 'B'), (66, 86, 'A')])
        self.assertEqual(self.spans(events, edit(36, 66, excluded=True)), [before[0], (36, 66, 'excluded'), before[2]])
        self.assertEqual(self.spans(events, edit(45, 51, task_id='A')), [before[0], (36, 45, 'B'), (45, 51, 'A'), (51, 66, 'B'), before[2]])

    def test_edits_leave_the_entry_which_their_lead_in_starts_with(self):
        events = [event(15, 'b'), *points(27, 47, 'a')]
        before = self.spans(events, lead=15)
        self.assertEqual(before, [(0, 15, 'B'), (15, 47, 'A')])
        self.assertEqual(self.spans(events, edit(15, 47, task_id='A'), lead=15), before)

    def test_edited_sessions_grow_with_matching_activity(self):
        events = points(0, 60, 'a')
        self.assertEqual(self.spans(events, edit(0, 40, task_id='A')), [(0, 60, 'A')])
        self.assertEqual(self.spans(events, edit(20, 60, task_id='A')), [(0, 60, 'A')])
        self.assertEqual(self.spans(events, edit(0, 40, task_id='B')), [(0, 40, 'B'), (40, 60, 'A')])
        self.assertEqual(self.spans(events, edit(0, 30, cover=(0, 40), task_id='A')), [(0, 30, 'A'), (40, 60, 'A')])
        # A little of another task does not matter, but the task chosen for most of it does.
        events += [event(12, 'b')]
        for task, expected in (('A', [(0, 60)]), ('B', [(0, 40), (40, 60)]), (None, [(0, 40), (40, 60)])):
            with self.subTest(task=task):
                found = self.spans(events, edit(0, 40, tasks={'a': task}))
                self.assertEqual([span[:2] for span in found], expected)

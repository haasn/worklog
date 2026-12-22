import unittest
from datetime import UTC, datetime, timedelta

from worklog.report.matching import classify, entries
from worklog.report.sessions import build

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
    """Projects `a`, `b` and `c` match by name; the first two have a task each."""

    def build(self, events, *edits, tasks=('a', 'b')):
        projects = [{'id': name, 'over': [], 'patterns': {'project': [f'^{name}$', '^ab$'] if name in 'ab' else [f'^{name}$']}} for name in 'abc']
        tasks = [{'id': name.upper(), 'projects': [name], 'patterns': {'project': [f'^{name}$']}}
                 for name in tasks]
        records = {'projects': projects, 'tasks': tasks, 'entries': [], 'sessions': list(edits)}
        items = entries(events)
        return build(items, classify(items, records), records, 10 * MINUTE)

    def spans(self, *args, **kwargs):
        return [((s.start - ORIGIN) / MINUTE, (s.end - ORIGIN) / MINUTE,
                 'excluded' if s.excluded else 'conflict' if s.conflict else s.task)
                for s in self.build(*args, **kwargs)]

    def test_only_a_gap_over_the_grace_ends_a_session(self):
        events = [event(0, 'a'), event(10, 'c', machine='laptop'), event(20, 'a'), event(31, 'a')]
        self.assertEqual(self.spans(events), [(0, 20, 'A'), (31, 31, 'A')])
        session = self.build(events)[0]
        self.assertEqual(session.projects, {'a': 10 * MINUTE, 'c': 10 * MINUTE})

    def test_switching_tasks_splits_unless_brief(self):
        self.assertEqual(self.spans(points(0, 30, 'a') + points(35, 60, 'b')), [(0, 35, 'A'), (35, 60, 'B')])
        brief = points(0, 30, 'a') + points(35, 40, 'b') + points(45, 60, 'a')
        self.assertEqual(self.spans(brief), [(0, 60, 'A')])

    def test_alternating_or_overlapping_tasks_conflict(self):
        alternating = [event(minute, 'ab'[minute // 5 % 2]) for minute in range(0, 61, 5)]
        self.assertEqual(self.spans(alternating), [(0, 60, 'conflict')])
        overlapping = [event(0, 'a', until=60), event(0, 'b', until=60, machine='laptop')]
        self.assertEqual(self.spans(overlapping), [(0, 60, 'conflict')])

    def test_work_without_a_task_joins_a_task_of_the_same_project(self):
        plain = event(0, 'a', kind='plain')
        projects = [{'id': name, 'over': [], 'patterns': {'project': [f'^{name}$']}} for name in 'ac']
        task = {'id': 'A', 'projects': ['a'], 'patterns': {'type': ['^tagged$']}}
        records = {'projects': projects, 'tasks': [task], 'entries': [], 'sessions': []}
        for other, expected in (('a', ['A']), ('c', [None, 'A'])):
            items = entries([dict(plain, project=other), dict(event(9, other), type='plain'),
                             event(18, 'a', kind='tagged'), event(27, 'a'), event(36, 'a')])
            with self.subTest(other=other):
                sessions = build(items, classify(items, records), records, 10 * MINUTE)
                self.assertEqual([session.task for session in sessions], expected)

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

    def test_unmatched_activity_splits_off_unless_brief(self):
        events = points(0, 20, 'c') + points(25, 25) + points(30, 50, 'c')
        self.assertEqual(len(self.build(events)), 1)
        events = points(0, 20, 'c') + points(25, 60) + points(65, 85, 'c')
        first, other, last = self.build(events)
        self.assertEqual((other.key, other.projects), (None, {None: 45 * MINUTE}))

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
                self.assertEqual((session.unclaimed, session.projects),
                                 (unclaimed, {None if unclaimed else 'c': 90 * MINUTE}))

    def test_idle_clips_measured_time_and_only_bridges_the_grace(self):
        def spans(until):
            idle = event(20, until=until, source='activitywatch', kind='desktop.idle')
            return self.build([event(0, 'a', until=60), idle, event(5, 'a', until=6, machine='laptop')])
        short, = spans(28)
        self.assertEqual((short.end - short.start, short.measured), (60 * MINUTE, 52 * MINUTE))
        self.assertEqual([s.end - s.start for s in spans(40)], [20 * MINUTE, 20 * MINUTE])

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
        # A deleted task falls back to detection.
        self.assertEqual(self.spans(events, edit(0, 60, task_id='gone')), [(0, 60, 'A')])

    def test_edited_sessions_grow_with_matching_activity(self):
        events = points(0, 60, 'a')
        self.assertEqual(self.spans(events, edit(0, 40, task_id='A')), [(0, 60, 'A')])
        self.assertEqual(self.spans(events, edit(20, 60, task_id='A')), [(0, 60, 'A')])
        self.assertEqual(self.spans(events, edit(0, 40, task_id='B')), [(0, 40, 'B'), (40, 60, 'A')])
        self.assertEqual(self.spans(events, edit(0, 30, cover=(0, 40), task_id='A')), [(0, 30, 'A'), (40, 60, 'A')])

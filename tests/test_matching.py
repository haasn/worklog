import unittest

from worklog.report.matching import Matcher, classify, entries, reveal
from worklog.report.patterns import Titles


def event(identity, **fields):
    return {'v': 1, 'source': 'pi', 'machine': 'desktop', 'id': identity, 'type': 'agent.prompt',
            'ts': '2026-01-01T10:00:00Z', **fields}


def record(identity, *patterns, **fields):
    patterns = {field: [f'^{value}$'] for field, value in patterns}
    return {'id': identity, 'patterns': patterns, 'over': [], 'projects': [], **fields}


class MatchingTest(unittest.TestCase):
    def classify(self, event, projects=(), tasks=(), overrides=(), exclude=()):
        owners, = classify(entries([event]), {'projects': projects, 'tasks': tasks, 'entries': overrides,
                                               'exclude': exclude})
        return set(owners.projects), set(owners.tasks)

    def test_filters(self):
        match = [('project', 'work'), ('data.cwd', '/src/work/'), ('data.title_matches', '*.example[1]')]
        matcher = Matcher([{'id': 'p', 'match': [{'field': field, 'value': value} for field, value in match]}])
        for fields, expected in (
                ({'project': 'work'}, {'p'}), ({'project': 'workshop'}, set()),
                ({'data': {'cwd': '/src/work'}}, {'p'}), ({'data': {'cwd': '/src/work/sub/dir'}}, {'p'}),
                ({'data': {'cwd': '/src/workshop'}}, set()),
                ({'data': {'title_matches': ['other', 'git.example[1]']}}, {'p'}),
                ({'data': {'title_matches': ['git.example1']}}, set())):
            with self.subTest(fields=fields):
                item, = entries([event('e', **fields)])
                self.assertEqual(matcher(item.attributes), expected)

    def test_precedence_and_overrides_settle_ambiguous_projects(self):
        a, b = record('a', ('project', 'x')), record('b', ('source', 'pi'))
        item = event('e', project='x')
        self.assertEqual(self.classify(item, [a, b])[0], {'a', 'b'})
        self.assertEqual(self.classify(item, [a | {'over': ['b']}, b])[0], {'a'})
        self.assertEqual(self.classify(item, [a | {'over': ['b']}, b | {'over': ['a']}])[0], {'a', 'b'})
        for chosen, expected in (('b', {'b'}), (None, set()), ('deleted', {'a', 'b'})):
            override = {'ref': ['pi', 'e'], 'project_id': chosen}
            self.assertEqual(self.classify(item, [a, b], overrides=[override])[0], expected)

    def test_tasks_only_match_inside_their_projects(self):
        projects = [record('p', ('project', 'x')), record('q', ('project', 'y'))]
        tasks = [record('linked', ('source', 'pi'), projects=['p', 'q']), record('free', ('source', 'pi')),
                 record('orphan', ('source', 'pi'), projects=['deleted'])]
        self.assertEqual(self.classify(event('e', project='y'), projects, tasks)[1], {'linked', 'free'})
        self.assertEqual(self.classify(event('e', project='z'), projects, tasks)[1], {'free'})

    def test_window_titles_are_hidden(self):
        for app, title, derived in (
                ('dev.zed.Zed', 'demo — a.c', {'data.directory': 'demo', 'data.file': 'a.c', 'project': 'demo'}),
                ('dev.zed.Zed', 'a.c — a.c', {'data.file': 'a.c'}),
                ('org.kde.konsole', 'demo : git — Konsole', {'data.directory': 'demo', 'data.program': 'git', 'project': 'demo'}),
                ('firefox', 'demo — a.c', {})):
            with self.subTest(app=app, title=title):
                item, = entries([event('e', source='activitywatch', data={'app': app, 'title': title})], {'demo'})
                self.assertEqual(dict(item.attributes), derived | {
                    'data.app': app, 'machine': 'desktop', 'source': 'activitywatch', 'type': 'agent.prompt'})
                self.assertNotIn('title', item.event['data'])

    def test_only_matching_parts_of_a_title_are_shown(self):
        items = entries([event('e', source='activitywatch', data={'app': 'firefox', 'title': 'Private: Demo on GitHub'})])
        for options, expected in (({}, ['Demo']), ({'window_title': 'git(hub|lab)'}, ['Demo', 'GitHub']),
                                  ({'title_regex': 'GitHub'}, ['Demo', 'GitHub']), ({'window_id': 'zed'}, ['Demo']),
                                  ({'window_id': 'fire'}, ['Private: Demo on GitHub'])):
            with self.subTest(options=options):
                titles = Titles({'source': {'activitywatch': options}}, [{'id': 'p', 'patterns': {'match': ['demo']}}])
                item, = reveal(items, titles)
                self.assertCountEqual([value for field, value in item.attributes if field == 'data.title_matches'], expected)

import unittest

from worklog.report.matching import Matcher, classify, converse, entries, inherit, link_visits, locate, name_branches, reveal
from worklog.report.patterns import Titles


def event(identity, **fields):
    return {'v': 1, 'source': 'pi', 'machine': 'desktop', 'id': identity, 'type': 'agent.prompt',
            'ts': '2026-01-01T10:00:00Z', **fields}


def record(identity, *patterns, **fields):
    patterns = {field: [f'^{value}$'] for field, value in patterns}
    return {'id': identity, 'patterns': patterns, 'over': [], **fields}


class MatchingTest(unittest.TestCase):
    def classify(self, event, projects=(), tasks=(), overrides=(), exclude=()):
        owners, = classify(entries([event]), {'tasks': [*projects, *tasks], 'entries': overrides,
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

    def test_directories_tell_the_worktree(self):
        logs = [event(f'{number}', source='git', type='git.commit', project=project, data={'worktree': name} if name else {})
                for number, (project, name) in enumerate([('p', None), ('p', 'topic'), ('q', 'topic'), ('q', 'only'), ('q', 'eval')])]
        def window(title):
            return event('e', source='activitywatch', type='window.focus', data={'app': 'dev.zed.Zed', 'title': title})
        for found, expected in ((event('e', data={'cwd': '/src/p', 'current_dir': '/src/p/.work/topic/build'}), ('p', 'topic')),
                                (event('e', data={'cwd': '/src/p/eval'}), ('p', None)),
                                (event('e', data={'cwd': '/src/only'}), ('q', 'only')),
                                (window('only — a.c'), ('q', 'only')), (window('topic — a.c'), (None, None)),
                                (event('e', machine='other', data={'cwd': '/src/p/.work/topic'}), ('p', None))):
            with self.subTest(found['data']):
                attributes = next(dict(item.attributes) for item in locate(entries([*logs, found])) if item.event['id'] == 'e')
                self.assertEqual((attributes.get('project'), attributes.get('data.worktree')), expected)

    def test_the_reflog_tells_the_branch_of_a_directory(self):
        def at(minute, identity, **fields):
            return event(identity, ts=f'2026-01-01T10:{minute:02d}:00Z', **fields)
        logs = [at(minute, f'{minute}', source='git', type='git.checkout', project='p', **({'branch': branch} if branch else {}))
                for minute, branch in ((10, 'one'), (20, 'two'), (30, None))]
        prompts = [at(minute, f'at {minute}', data={'cwd': '/src/p/sub'}) for minute in (5, 15, 25, 35)]
        prompts.append(at(17, 'at deleted', data={'cwd': '/src/p/.work/gone/sub'}))
        items = locate(entries([*logs, *prompts, at(16, 'at known', branch='own', data={'cwd': '/src/p'})]))
        self.assertEqual({item.event['id']: dict(item.attributes).get('branch') for item in items if 'at' in item.event['id']},
                         {'at 5': None, 'at 15': 'one', 'at 25': 'two', 'at 35': None, 'at known': 'own', 'at deleted': None})

    def test_the_reflog_of_a_worktree_overrides_the_recorded_branch(self):
        def at(hour, identity, **fields):
            return event(identity, ts=f'2026-01-01T{hour}:00:00Z', branch=fields.pop('branch', 'topic'), **fields)
        log = at(11, 'log', source='git', type='git.checkout', project='p', data={'worktree': 'wt'})
        prompts = [at(hour, f'at {hour}', branch='stale', data={'cwd': '/src/p/.work/wt'}) for hour in (10, 12)]
        found = [dict(item.attributes)['branch'] for item in locate(entries([log, *prompts])) if item.event['id'] != 'log']
        self.assertEqual(found, ['stale', 'topic'])

    def test_commits_without_a_branch_get_that_of_their_closest_copy(self):
        rows = [('one', 'a'), (None, 'fixup! a'), (None, 'a'), ('two', 'a'), (None, 'b'), ('master', 'b'),
                (None, '# This is a combination of 2 commits.'), ('one', '# This is a combination of 2 commits.'), (None, None)]
        events = [event(f'{number}', source='git', type='git.commit', project='p', ts=f'2026-01-01T10:00:{number ** 2 // 2:02d}Z',
                        **({'branch': branch} if branch else {}), data={'subject': subject} if subject else {})
                  for number, (branch, subject) in enumerate(rows)]
        found = [dict(item.attributes).get('branch') for item in name_branches(entries(events))]
        self.assertEqual(found, ['one', 'one', 'one', 'two', None, 'master', None, 'one', None])
        authored = event('9', source='git', type='git.authored', project='p', branch='stacked', data={'subject': 'a'})
        self.assertIn(('branch', 'one'), next(item for item in name_branches(entries([*events, authored])) if item.event['id'] == '9').attributes)

    def test_trailers_are_inherited_by_commits_and_typical_branches(self):
        rows = [('topic', 'fixup! a', None, 'X'), ('topic', 'a', 'X', 'X'), ('topic', 'b', None, 'X'),
                ('topic', 'c', 'Y', 'Y'), ('topic', 'd', 'X', 'X'), ('topic', None, None, 'X'),
                ('other', '# This is a combination of 2 commits.', 'X', 'X'),
                ('squash', '# This is a combination of 2 commits.', None, None),
                ('main', 'e', 'X', 'X'), ('main', 'f', None, None), ('main', 'a', None, 'X'),
                ('mixed', 'g', 'X', 'X'), ('mixed', 'h', 'Y', 'Y'), ('mixed', 'i', None, None),
                ('mostly', 'j', 'X', 'X'), *(('mostly', name, None, None) for name in 'klm')]
        events = [{'v': 1, 'source': 'git', 'machine': 'm', 'id': str(number), 'type': 'git.commit', 'project': 'p',
                   'ts': f'2026-01-01T00:{number:02d}:00Z', 'branch': branch,
                   'data': {key: value for key, value in (('subject', subject), ('by', own)) if value}}
                  for number, (branch, subject, own, _) in enumerate(rows)]
        found = [dict(entry.attributes).get('data.by') for entry in inherit(entries(events), ['by'])]
        self.assertEqual(found, [expected for *_, expected in rows])

    def test_prompts_inherit_trailers_which_the_commits_around_them_agree_on(self):
        def commit(minute, by=None, project='p'):
            return event(f'{minute}', source='git', type='git.commit', project=project, ts=f'2026-01-01T0{minute // 60}:{minute % 60:02d}:00Z',
                         data={'subject': str(minute)} | ({'by': by} if by else {}))
        prompt = event('prompt', project='p', ts='2026-01-01T01:00:00Z')
        for commits, expected in (([commit(50, 'X'), commit(70, 'X')], 'X'), ([commit(70, 'X')], 'X'),
                                  ([commit(50, 'X'), commit(70)], None), ([commit(50, 'X'), commit(70, 'Y')], None),
                                  ([commit(20, 'X')], None), ([commit(50, 'X', 'q')], None)):
            with self.subTest(commits=[item['ts'] for item in commits]):
                found = {item.event['id']: dict(item.attributes).get('data.by') for item in inherit(entries([prompt, *commits]), ['by'])}
                self.assertEqual(found['prompt'], expected)

    def converse(self, *rows, sessions=()):
        """Each prompt is `(conversation, hour, project, branch, text)`. Tasks match a branch or `T2` in the text."""
        records = {'exclude': [record('excluded', ('project', 'x'))],
                   'tasks': [record('p', ('project', 'p')), record('q', ('project', 'q')), record('T1', ('branch', 'one'), parent='p'), record('T2', ('branch', 'two'), ('text', '.*T2.*'), parent='p')],
                   'entries': [], 'sessions': list(sessions)}
        items = entries([event(f'desktop:{talk}:{number}', ts=f'2026-01-01T{hour:02d}:00:00Z',
                               type='agent.command' if text.startswith('/') else 'agent.prompt', data={'text': text},
                               **({'project': project} if project else {}), **({'branch': branch} if branch else {}))
                         for number, (talk, hour, project, branch, text) in enumerate(rows)])
        found = {item.event['id'].split(':')[2]: owner for item, owner in zip(items, converse(items, classify(items, records), records))}
        return [(''.join(sorted(owner.projects)), ''.join(sorted(owner.tasks))) for _, owner in sorted(found.items())]

    def test_prompts_get_the_task_of_their_conversation(self):
        known = ('c', 10, 'p', 'one', 'do it')
        for name, rows, expected in (('without a task', [known, ('c', 12, 'p', 'master', 'more')], 'T1'),
                                     ('only by its text', [known, ('c', 12, 'p', None, 'T2')], 'T1'),
                                     ('its own branch', [known, ('c', 12, 'p', 'two', 'more')], 'T2'),
                                     ('closest', [known, ('c', 12, 'p', None, 'more'), ('c', 13, 'p', 'two', 'do it')], 'T2'),
                                     ('routine command', [('c', 10, 'p', 'one', '/exit'), ('c', 12, 'p', None, 'more')], ''),
                                     ('too far', [known, ('c', 19, 'p', None, 'more')], ''),
                                     ('another project', [known, ('c', 12, 'q', None, 'more')], ''),
                                     ('another conversation', [known, ('d', 12, 'p', None, 'more')], '')):
            with self.subTest(name):
                self.assertEqual(self.converse(*rows)[1][1], expected)

    def test_labels_of_sessions_tell_the_task_of_a_conversation(self):
        def label(**fields):
            return [{'start': '2026-01-01T09:30:00Z', 'end': '2026-01-01T10:30:00Z', **fields},
                    {'start': '2026-01-01T13:30:00Z', 'end': '2026-01-01T14:30:00Z'}]
        later = ('c', 12, 'p', None, 'more')
        for name, rows, fields, expected in (('a session', [('c', 10, 'p', None, 'x'), later], {'task_id': 'T2'}, 'T2'),
                                             ('a project', [('c', 10, 'p', None, 'x'), later], {'tasks': {'p': 'T2'}}, 'T2'),
                                             ('another project', [('c', 10, 'q', None, 'x'), later], {'task_id': 'T2'}, ''),
                                             ('own task', [('c', 10, 'p', 'one', 'x'), later], {'task_id': 'T2'}, 'T1'),
                                             ('no task', [('c', 10, 'p', None, 'x'), later], {'tasks': {'p': None}}, ''),
                                             ('deleted', [('c', 10, 'p', None, 'x'), later], {'task_id': 'gone'}, '')):
            with self.subTest(name):
                self.assertEqual(self.converse(*rows, sessions=label(**fields))[1][1], expected)
        self.assertEqual(self.converse(('c', 10, 'p', None, 'x'), ('c', 14, 'p', None, 'edited'), sessions=label(task_id='T2'))[1][1], '')

    def test_prompts_from_outside_any_project_get_that_of_their_conversation(self):
        for name, rows, expected in (('nowhere', [('c', 10, 'p', 'one', 'do it'), ('c', 12, None, None, 'more')], ('p', 'T1')),
                                     ('unknown project', [('c', 10, 'p', 'one', 'do it'), ('c', 12, 'other', None, 'more')], ('', '')),
                                     ('excluded', [('c', 10, 'x', None, 'do it'), ('c', 12, None, None, 'more')], ('', ''))):
            with self.subTest(name):
                self.assertEqual(self.converse(*rows)[1], expected)

    def test_precedence_and_overrides_settle_ambiguous_projects(self):
        a, b = record('a', ('project', 'x')), record('b', ('source', 'pi'))
        item = event('e', project='x')
        self.assertEqual(self.classify(item, [a, b])[0], {'a', 'b'})
        self.assertEqual(self.classify(item, [a | {'over': ['b']}, b])[0], {'a'})
        self.assertEqual(self.classify(item, [a | {'over': ['b']}, b | {'over': ['a']}])[0], {'a', 'b'})
        for chosen, expected in (('b', {'b'}), (None, set()), ('deleted', {'a', 'b'})):
            override = {'ref': ['pi', 'e'], 'project_id': chosen}
            self.assertEqual(self.classify(item, [a, b], overrides=[override])[0], expected)

    def test_tasks_with_subtasks_only_get_what_nothing_else_matches_equally_well(self):
        projects = [record('p', ('source', 'pi'))]
        tasks = [record('top', ('branch', 'x.*'), parent='p'), record('sub', ('branch', 'xa'), ('text', '.*sub.*'), parent='top'),
                 record('other', ('branch', 'xb'), parent='p')]
        for branch, expected in (('x', 'top'), ('xa', 'sub'), ('xb', 'other')):
            with self.subTest(branch=branch):
                self.assertEqual(self.classify(event('e', branch=branch, data={'text': 'sub'}), projects, tasks)[1], {expected})

    def test_tasks_only_match_inside_their_projects(self):
        projects = [record('p', ('project', 'x')), record('q', ('project', 'y'))]
        tasks = [record('T', ('branch', 'one'), ('text', 'one'), parent='p', over=['q']), record('S', ('branch', 'two'), parent='T'),
                 record('U', ('branch', '.*'), parent='q'), record('orphan', ('source', 'pi'), parent='deleted')]
        override = [{'ref': ['pi', 'e'], 'project_id': 'q'}]
        for project, branch, overrides, expected in (
                ('x', 'one', (), 'pT'), ('y', 'one', (), 'pT'), ('y', 'two', (), 'pS'), ('y', 'other', (), 'qU'),
                ('y', 'one', override, 'qU'), ('z', 'one', (), '')):
            with self.subTest(project=project, branch=branch, overrides=overrides):
                owners, found = self.classify(event('e', project=project, branch=branch), projects, tasks, overrides)
                self.assertEqual(''.join(sorted(owners) + sorted(found)), expected)
        # Other attributes than a branch also claim what no project matches.
        tasks = [record('C', ('cwd', '/c'), ('branch', 'one'), parent='T'), *tasks]
        for project, attributes, expected in (('z', {'data': {'cwd': '/c'}}, 'pC'), ('y', {'data': {'cwd': '/c'}}, 'pC'),
                                              ('z', {'branch': 'one'}, ''), ('x', {'branch': 'one'}, 'pC')):
            with self.subTest(project=project, attributes=attributes):
                owners, found = self.classify(event('e', project=project, **attributes), projects, tasks)
                self.assertEqual(''.join(sorted(owners) + sorted(found)), expected)
        # A project chosen by hand which has become part of another one since.
        chosen = [{'ref': ['pi', 'e'], 'project_id': 'T'}]
        for branch, expected in (('other', 'T'), ('two', 'S')):
            self.assertEqual(self.classify(event('e', project='z', branch=branch), projects, tasks[1:], chosen), ({'p'}, {expected}))
        # Only mentioning it is not enough.
        self.assertEqual(self.classify(event('e', project='y', data={'text': 'one'}), projects, tasks[1:3]), ({'q'}, set()))

    def test_visited_issues_and_pull_requests(self):
        for page, expected in (
                ('git.example/a/b/c/-/merge_requests/12/diffs', ('a/b/c', 'pull_request', '12')),
                ('git.example/a/b/-/work_items/3', ('a/b', 'issue', '3')),
                ('git.example/a/b/pull/4/files', ('a/b', 'pull_request', '4')),
                ('git.example/a/b/pulls/5', ('a/b', 'pull_request', '5')),
                ('git.example/a/b/issues/6', ('a/b', 'issue', '6')),
                ('git.example/a/b/-/merge_requests', (None, None, None)),
                ('git.example/a/b/issues/new', (None, None, None))):
            with self.subTest(page=page):
                item, = entries([event('e', source='firefox', data={'page': page})])
                found = dict(item.attributes)
                self.assertEqual(tuple(map(found.get, ('repository', 'data.item_kind', 'data.item_number'))), expected)

    def test_visits_of_a_pull_request_have_its_branch(self):
        request = {'repository': 'a/b', 'item_kind': 'pull_request', 'item_number': 4}
        items = link_visits(entries([
            event('git.example:event:1', source='forgejo', branch='topic', data=request),
            *(event(page, source='firefox', data={'page': page})
              for page in ('git.example/A/b/pulls/4', 'other.example/a/b/pulls/4', 'git.example/a/b/issues/4'))]))
        self.assertEqual({item.event['id']: item.event.get('branch') for item in items if item.event['source'] == 'firefox'},
                         {'git.example/A/b/pulls/4': 'topic', 'other.example/a/b/pulls/4': None, 'git.example/a/b/issues/4': None})

    def test_the_account_of_claude_is_not_what_it_works_on(self):
        for program, args, expected in (
                ('CLAUDE_CONFIG_DIR=~/work/.claude', 'claude --resume', ('claude', '--resume')),
                ('CLAUDE_CONFIG_DIR="/my', 'work" claude', ('claude', None)),
                ('LD_LIBRARY_PATH=work', 'demo', ('LD_LIBRARY_PATH=work', 'demo'))):
            with self.subTest(program=program):
                item, = entries([event('e', source='fish', data={'program': program, 'args': args})])
                found = dict(item.attributes)
                self.assertEqual((found['data.program'], found.get('data.args')), expected)
                self.assertEqual(dict(item.hidden), {'data.command': ' '.join(filter(None, expected))})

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
                                  ({'window_id': 'zed'}, ['Demo']),
                                  ({'window_id': 'fire'}, ['Private: Demo on GitHub'])):
            with self.subTest(options=options):
                titles = Titles({'source': {'activitywatch': options}}, [{'id': 'p', 'patterns': {'match': ['demo']}}])
                item, = reveal(items, titles)
                self.assertCountEqual([value for field, value in item.attributes if field == 'data.title_matches'], expected)

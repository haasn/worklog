import unittest

from worklog.report.matching import Owners, entries
from worklog.report.strength import strength


class StrengthTest(unittest.TestCase):
    def test_strength_depends_on_the_context_and_matches(self):
        # The strength without and with a match.
        for kind, source, fields, *expected in (
                ('git.amend', 'git', {'data': {'subject': 'Fix it'}}, 'strong', 'strong'),
                ('git.checkout', 'git', {'branch': 'topic'}, 'weak', 'weak'),
                ('git.checkout', 'git', {'branch': 'master'}, 'noise', 'noise'),
                ('git.checkout', 'git', {}, 'noise', 'noise'),
                ('git.rebase.start', 'git', {'branch': 'topic'}, 'noise', 'noise'),
                ('comment.created', 'gitlab', {}, 'strong', 'strong'),
                ('agent.prompt', 'pi', {'data': {'text': 'Go'}}, 'strong', 'strong'),
                ('agent.prompt', 'pi', {'data': {'cwd': '/x'}}, 'circumstantial', 'weak'),
                ('agent.command', 'pi', {'data': {'text': '/exit'}}, 'noise', 'noise'),
                ('shell.command', 'fish', {'data': {'program': 'cd', 'args': 'x'}}, 'noise', 'noise'),
                ('shell.command', 'fish', {'data': {'program': 'git', 'args': 'pull'}}, 'noise', 'weak'),
                ('shell.command', 'fish', {'data': {'program': 'ninja', 'args': '-C x'}}, 'circumstantial', 'weak'),
                ('editor.command', 'zed', {'data': {'command': ':wq'}}, 'noise', 'noise'),
                ('window.focus', 'activitywatch', {'data': {'app': 'x'}}, 'noise', 'noise'),
                ('window.focus', 'activitywatch', {'data': {'app': 'x', 'title': 'Y'}}, 'noise', 'weak'),
                ('window.focus', 'activitywatch', {'data': {'app': 'org.kde.konsole', 'title': 'x : fish — Konsole'}}, 'noise', 'weak'),
                ('web.visit', 'firefox', {'data': {'page': 'example.org/x'}}, 'circumstantial', 'weak'),
                ('web.visit', 'firefox', {'data': {'page': 'app.slack.com/x'}}, 'circumstantial', 'circumstantial')):
            entry, = entries([{'v': 1, 'machine': 'm', 'id': 'x', 'ts': '2026-01-01T10:00:00Z', 'type': kind, 'source': source, **fields}])
            for owners, result in zip((Owners(), Owners(frozenset('a'))), expected):
                with self.subTest(kind=kind, fields=fields, owners=owners):
                    self.assertEqual(strength(entry, owners), result)
        self.assertEqual(strength(entry, Owners(), overridden=True), 'weak')

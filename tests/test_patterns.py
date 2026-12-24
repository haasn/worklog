import tomllib
import unittest

from worklog.report.matching import entries
from worklog.report.patterns import Patterns, parse_tasks


def match(config, source, project=None, **data):
    event = {'v': 1, 'source': source, 'machine': 'git', 'id': '1', 'type': 'git', 'ts': '2026-01-01T10:00:00Z',
             'data': data} | ({'project': project} if project else {})
    entry, = entries([event])
    return set(Patterns(parse_tasks(tomllib.loads(config)))(source, entry.attributes + entry.hidden).best)


class PatternsTest(unittest.TestCase):
    def test_attributes(self):
        for patterns, matches in (
                ("match = 'ffmpeg'", True), ("match = '^dev'", False), ("match = ['x', '~/dev/ff']", True),
                ("match = 'git|fish'", False), ("machine = 'git'", True), ("cwd = 'ffmpeg$'", True),
                ("pi.cwd = 'ffmpeg'", True), ("fish.cwd = 'ffmpeg'", False), ("cwd = '(?-i:ffmpeg)'", False)):
            with self.subTest(patterns=patterns):
                self.assertEqual(match(f'[a]\n{patterns}', 'pi', cwd='/home/me/dev/FFmpeg'),
                                 {'a'} if matches else set())
        self.assertEqual(match("[a]\nfish.command = '^make .*ffmpeg'", 'fish', program='make', args='ffmpeg'), {'a'})
        self.assertEqual(match("[a]\nactivitywatch.window_title = 'ffmpeg'", 'activitywatch', title='FFmpeg'), {'a'})

    def test_free_text_only_matters_without_another_match(self):
        config = "[a]\nmatch = 'ffmpeg'\n[b]\nmatch = 'worklog'"
        self.assertEqual(match(config, 'pi', cwd='~/dev/worklog', text='like in ffmpeg'), {'b'})
        self.assertEqual(match(config, 'pi', cwd='~', text='worklog: like in ffmpeg'), {'a', 'b'})

    def test_invalid_tasks(self):
        for table, problem in (("branch = '['", r'\[a\]: branch: '), ("foo.bar = 'x'", 'name of a source'),
                               ("over = 'b'", 'over'), ("match = 5", 'match'), ("color = 'red'", 'color'),
                               ("name = 'none'", 'name'), ("parent = 5", 'parent'),
                               ("parent = 'b'\n[c]\nparent = 'b'\nname = 'A'", 'already exists')):
            with self.subTest(table=table), self.assertRaisesRegex(ValueError, problem):
                parse_tasks(tomllib.loads(f'[a]\n{table}'))

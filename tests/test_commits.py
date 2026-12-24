import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from worklog.commits import find_commit


class CommitTest(unittest.TestCase):
    def test_find_commit(self):
        base = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, XDG_CONFIG_HOME=str(base), GIT_CONFIG_GLOBAL='/dev/null', GIT_CONFIG_SYSTEM='/dev/null'))
        (base / 'worklog').mkdir()
        (base / 'worklog/config.toml').write_text(f"[source.git]\npath = '{base / 'dev'}'\ntrailers = ['sponsored-by']\n")
        def git(*args, repo='a'):
            return subprocess.run(['git', '-C', base / 'dev' / repo, '-c', 'user.name=me', '-c', 'user.email=me@example.org', *args],
                                  check=True, capture_output=True, text=True).stdout.strip()
        (base / 'dev/a').mkdir(parents=True)
        git('init', '-qb', 'main')
        git('commit', '-q', '--allow-empty', '-m', 'first', '-m', 'Sponsored-by: X')
        first = git('rev-parse', 'HEAD')
        git('checkout', '-qb', 'topic')
        git('commit', '-q', '--allow-empty', '-m', 'second')
        second = git('rev-parse', 'HEAD')
        git('branch', '-q', 'c' * 7)
        git('clone', '-q', '.', '../b')
        found = find_commit(first[:8], 'b')['commits']
        self.assertEqual([item['project'] for item in found], ['b', 'a'])
        self.assertEqual({key: found[1][key] for key in ('hash', 'subject', 'trailers', 'branches', 'tip')},
                         {'hash': first, 'subject': 'first', 'trailers': {'sponsored-by': ['X']}, 'branches': ['main'], 'tip': True})
        git('branch', '-qD', 'main')
        found, _ = find_commit(first, 'a')['commits']
        self.assertEqual((set(found['branches']), found['tip']), ({'topic', 'c' * 7}, False))
        for name in ('0' * 40, 'c' * 7, git('rev-parse', f'{second}^{{tree}}')):
            self.assertEqual(find_commit(name), {'commits': []})
        for name in ('', 'main', first[:6], '--all'):
            with self.assertRaises(ValueError):
                find_commit(name)

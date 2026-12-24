import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from worklog.importers.git import Git, branches


def entry(message, seconds=100):
    return (b'a' * 40 + b' ' + b'b' * 40 + b' Private <private@example.org> '
            + str(seconds).encode() + b' -0500\t' + message + b'\n')


class GitTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.git = self.root / 'demo/.git'
        self.log = self.git / 'logs/HEAD'
        self.git.parent.mkdir()
        self.run_git('init', '-q', '-b', 'main')
        self.log.parent.mkdir(exist_ok=True)
        self.source = Git(str(self.root))

    def run_git(self, *args):
        subprocess.run(['git', '-c', 'user.name=Private', '-c', 'user.email=private@example.org',
                        '-c', 'commit.gpgsign=false', '-C', str(self.git.parent), *args], check=True,
                       env={key: value for key, value in os.environ.items() if not key.startswith('GIT_')})

    def test_commit_details(self):
        for name in ('a.c', 'b c.h'):
            (self.git.parent / name).touch()
        self.run_git('add', '.')
        self.run_git('commit', '-q', '-m', 'fixup! lib/a, tests: fix: it', '-m', 'Body: text',
                     '-m', 'Sponsored-by: One\nSigned-off-by: Private\nsponsored-by: Two')
        self.run_git('commit', '-q', '--allow-empty', '-m', 'Plain subject')
        batch, = Git(str(self.root), trailers=['Sponsored-by']).poll('desktop', None)
        first, second = batch.events
        self.assertEqual(first['branch'], 'main')
        self.assertEqual(first['data'], {
            'subject': 'fixup! lib/a, tests: fix: it', 'component': ['lib/a', 'tests'],
            'sponsored-by': ['One', 'Two'], 'files': ['a.c', 'b c.h']})
        self.assertEqual(second['data'], {'subject': 'Plain subject'})

    def test_linked_worktree_and_partial_tail(self):
        linked = self.git / 'worktrees/topic'
        other = linked / 'logs/HEAD'
        other.parent.mkdir(parents=True)
        (linked / 'HEAD').write_text('b' * 40 + '\n')
        (linked / 'commondir').write_text('../..\n')
        checkout = self.root / 'topic'
        checkout.mkdir()
        (checkout / '.git').write_text('gitdir: ../demo/.git/worktrees/topic\n')
        row = entry(b'commit (amend): private subject')
        self.log.write_bytes(row)
        other.write_bytes(row + entry(b'rebase (pick): private')[:-1])
        first, = self.source.poll('desktop', None)
        self.assertEqual(len({e['id'] for e in first.events}), 2)
        for event in first.events:
            self.assertEqual(event['project'], 'demo')
            self.assertEqual(event['type'], 'git.amend')
            self.assertEqual(event['ts'], '1970-01-01T00:01:40+00:00')
        self.assertNotIn('private', repr(first).lower())
        with other.open('ab') as stream:
            stream.write(b'\n')
        second, = Git(str(checkout)).poll('desktop', first.cursor)
        self.assertEqual([e['type'] for e in second.events], ['git.rebase.step'])
        self.assertEqual(list(self.source.poll('desktop', second.cursor)), [])

    def test_expiry_ties_and_restart(self):
        repeated = entry(b'reset: moving to HEAD') * 513
        self.log.write_bytes(entry(b'clone: from private') + repeated)
        first, second = self.source.poll('desktop', None)
        self.assertEqual(list(self.source.poll('desktop', first.cursor)), [second])
        ids = {e['id'] for e in first.events + second.events}
        self.assertEqual(len(ids), 514)
        self.log.write_bytes(repeated + entry(b'checkout: moving from main to topic', 90))
        replay = [e for batch in self.source.poll('desktop', second.cursor) for e in batch.events]
        self.assertEqual(len(ids & {e['id'] for e in replay}), 513)
        self.assertEqual(replay[-1]['type'], 'git.checkout')

    def test_identities(self):
        self.log.write_bytes(entry(b'commit: one') + entry(b'commit: two').replace(b'Private', b'Other')
                             + entry(b'commit: three').replace(b'private@', b'someone@'))
        for identities, kept in ((['private@example.org'], 2), (['Other <private@example.org>'], 1)):
            batch, = Git(str(self.root), identities).poll('desktop', None)
            self.assertEqual(len(batch.events), kept)
            self.assertEqual(list(Git(str(self.root), identities).poll('desktop', batch.cursor)), [])

    def test_authored_commits_survive_rebases(self):
        def poll(cursor=None, machine='desktop'):
            batches = list(Git(str(self.root), ['private@example.org'], ['sponsored-by']).poll(machine, cursor))
            return ([e for batch in batches for e in batch.events if e['type'] == 'git.authored'],
                    batches[-1].cursor if batches else cursor)
        self.run_git('commit', '-q', '--allow-empty', '-m', 'one', '--date=@1000 +0000')
        (first,), cursor = poll()
        self.assertEqual((first['ts'], first['data']), ('1970-01-01T00:16:40+00:00', {'subject': 'one'}))
        self.assertEqual(poll(cursor), ([], cursor))
        self.run_git('branch', 'old')
        self.run_git('commit', '-q', '--amend', '--allow-empty', '-m', 'two', '-m', 'Sponsored-by: Me')
        self.run_git('commit', '-q', '--allow-empty', '-m', 'other', '--author=Other <other@example.org>')
        for found, _ in (poll(cursor), poll(machine='laptop')):
            self.assertEqual([(e['id'], e['data']['sponsored-by']) for e in found], [(first['id'], ['Me'])])

    def test_authored_commits_have_a_branch_until_they_are_merged(self):
        for name, seconds in (('main', 1000), ('topic', 2000), ('side', 3000)):
            self.run_git('checkout', '-q', '-B', name)
            self.run_git('commit', '-q', '--allow-empty', '-m', name, f'--date=@{seconds} +0000')
        self.run_git('checkout', '-q', '-b', 'backup')
        self.run_git('commit', '-q', '--allow-empty', '-m', 'copy', '--date=@1000 +0000')
        events = [e for batch in Git(str(self.root), ['private@example.org']).poll('desktop', None) for e in batch.events]
        self.assertEqual({e['data']['subject']: e.get('branch') for e in events if e['type'] == 'git.authored'},
                         {'copy': None, 'topic': 'topic', 'side': 'side'})

    def test_branches(self):
        commit = b'a' * 40
        history = [(b'commit: x', 'main'),
                   (b'checkout: moving from main to v1.0', None), (b'commit: x', None),
                   (b'checkout: moving from ' + commit + b' to topic', 'topic'),
                   (b'rebase (start): checkout main', 'topic'), (b'checkout: moving from ' + commit + b' to x', 'topic'),
                   (b'rebase (pick): x', 'topic'), (b'rebase (finish): returning to refs/heads/topic', 'topic'),
                   (b'checkout: moving from topic to new', 'new'), (b'rebase (start): checkout main', 'new')]
        messages = [message for message, _ in history]
        self.assertEqual(branches(messages, b'new', True), [branch for _, branch in history])

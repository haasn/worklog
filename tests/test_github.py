import io
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from worklog.config import SOURCES


class GitHubTests(unittest.TestCase):
    def test_public_pagination_and_stable_identity(self):
        importer = SOURCES['github'](username='octocat', instance='https://api.github.com')
        url = 'https://github.com/org/repo/pull/7#pullrequestreview-1'
        review = {'id': '123', 'type': 'PullRequestReviewEvent', 'public': True,
                  'created_at': '2026-03-01T10:00:00Z', 'repo': {'id': 42, 'name': 'org/repo'},
                  'payload': {'action': 'created', 'pull_request': {'number': 7},
                              'review': {'body': 'Looks good', 'html_url': url}}}
        requests = []

        def open_page(request, *, timeout):
            requests.append(request.full_url)
            self.assertIsNone(request.get_header('Authorization'))
            if request.full_url.endswith('/pulls/7'):
                rows, headers = {'title': 'Fix it', 'head': {'ref': 'fix', 'repo': {'full_name': 'bob/repo'}}}, {}
            elif request.full_url.endswith('page=1'):
                rows = [review, dict(review, id='124', public=False)]
                headers = {'Link': '<https://other.invalid/>; rel="next"'}
            else:
                rows = [dict(review, id='125', type='PushEvent', payload={
                    'ref': 'refs/heads/topic', 'before': '0' * 40, 'head': 'a' * 40})]
                headers = {}
            response = io.BytesIO(json.dumps(rows).encode())
            response.headers = headers
            return response

        with patch('worklog.importers.forge._open', side_effect=open_page):
            records = [event for batch in importer.poll('desk', None) for event in batch.events]
        prefix = 'https://api.github.com/users/octocat/events/public?per_page=100&page='
        self.assertEqual(requests, [prefix + '1', 'https://api.github.com/repos/org/repo/pulls/7', prefix + '2'])
        self.assertEqual(records[0], {'v': 1, 'source': 'github', 'machine': 'desk',
                                     'id': 'github.com:event:123', 'ts': '2026-03-01T10:00:00+00:00',
                                     'type': 'review.submitted', 'data': {'repository_id': 42,
                                     'repository': 'org/repo', 'item_kind': 'pull_request', 'item_number': 7, 'url': url,
                                     'item_title': 'Fix it', 'text': 'Looks good'}, 'branch': 'bob/repo:fix'})
        self.assertEqual([event['type'] for event in records], ['review.submitted', 'git.push'])
        self.assertEqual(records[1]['branch'], 'topic')
        self.assertEqual(records[1]['data']['url'], f"https://github.com/org/repo/commit/{'a' * 40}")

    def test_private_feed_requires_a_matching_account_and_protected_token(self):
        with TemporaryDirectory() as directory:
            token = Path(directory) / 'token'
            token.write_text('fixture\n')
            token.chmod(0o644)
            importer = SOURCES['github'](username='octocat', token_files={'github.com': str(token)})
            with patch('worklog.importers.forge._open') as request:
                with self.assertRaisesRegex(RuntimeError, 'token file must be private'):
                    list(importer.poll('desk', None))
                request.assert_not_called()
            token.chmod(0o600)
            with patch.object(importer, 'request', return_value=({'login': 'other'}, {})):
                with self.assertRaisesRegex(RuntimeError, 'does not belong'):
                    list(importer.poll('desk', None))
            row = {'id': '123', 'type': 'PushEvent', 'public': False,
                   'created_at': '2026-03-01T10:00:00Z'}
            with patch.object(importer, 'request', side_effect=[({'login': 'Octocat'}, {}), ([row], {})]) as request:
                batch, = importer.poll('desk', None)
            request.assert_called_with('https://api.github.com', 'users/octocat/events',
                                       {'Authorization': 'Bearer fixture'}, per_page=100, page=1)
            self.assertEqual(batch.events[0]['id'], 'github.com:event:123')

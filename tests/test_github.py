import io
import json
import unittest
from unittest.mock import patch

from worklog.config import SOURCES


class GitHubTests(unittest.TestCase):
    def test_public_pagination_and_stable_identity(self):
        importer = SOURCES['github'](username='octocat', instances=['github.com', 'https://api.github.com'])
        review = {'id': '123', 'type': 'PullRequestReviewEvent', 'public': True,
                  'created_at': '2026-03-01T10:00:00Z', 'repo': {'id': 42, 'name': 'name'},
                  'payload': {'action': 'created', 'review': {'body': 'not journaled'}}}
        requests = []

        def open_page(request, *, timeout):
            requests.append(request.full_url)
            self.assertIsNone(request.get_header('Authorization'))
            if request.full_url.endswith('page=1'):
                rows = [review, dict(review, id='124', public=False)]
                headers = {'Link': '<https://other.invalid/>; rel="next"'}
            else:
                rows = [dict(review, id='125', type='PushEvent')]
                headers = {}
            response = io.BytesIO(json.dumps(rows).encode())
            response.headers = headers
            return response

        with patch('worklog.importers.forge._open', side_effect=open_page):
            records = [event for batch in importer.poll('desk', None) for event in batch.events]
        prefix = 'https://api.github.com/users/octocat/events/public?per_page=100&page='
        self.assertEqual(requests, [prefix + '1', prefix + '2'])
        self.assertEqual(records[0], {'v': 1, 'source': 'github', 'machine': 'desk',
                                     'id': 'github.com:event:123', 'ts': '2026-03-01T10:00:00+00:00',
                                     'type': 'review.submitted', 'data': {'repository_id': 42}})
        self.assertEqual([event['type'] for event in records], ['review.submitted', 'git.push'])

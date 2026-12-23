import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from worklog.config import SOURCES


class ForgejoTests(unittest.TestCase):
    def test_user_actions_and_cutoff(self):
        importer = SOURCES['forgejo'](username='alice', instance='https://example.org/forge/api/v1',
                                     backfill_days=5)
        now = datetime.now(UTC)
        row = {'id': 9, 'user_id': 12, 'act_user_id': 12, 'repo_id': 42,
               'created': now.isoformat(), 'content': '["7", "not journaled"]',
               'repo': {'full_name': 'org/repo'}, 'op_type': 'approve_pull_request'}
        old = dict(row, id=6, created=(now - timedelta(days=6)).isoformat())
        rows = [row, dict(row, id=8, act_user_id=13), dict(row, id=7, is_private=True), old]
        pull = {'title': 'Fix it', 'head': {'ref': 'refs/pull/7/head', 'label': 'fix'}, 'user': {'login': 'bob'}}
        with (patch.object(importer, 'page', return_value=(rows, {})) as page,
              patch.object(importer, 'request', return_value=(pull, {}))):
            batch, checkpoint = list(importer.poll('desk', None))
        page.assert_called_once_with('https://example.org/forge/api/v1', 'users/alice/activities/feeds',
                                     auth=None, page=1, limit=50, **{'only-performed-by': 'true'})
        self.assertEqual(batch.events, [{'v': 1, 'source': 'forgejo', 'machine': 'desk',
                                         'id': 'example.org/forge:event:9', 'ts': now.isoformat(),
                                         'type': 'review.submitted', 'data': {'repository_id': 42,
                                         'repository': 'org/repo', 'item_kind': 'pull_request', 'item_number': 7,
                                         'url': 'https://example.org/forge/org/repo/pulls/7',
                                         'item_title': 'Fix it'}, 'branch': 'bob:fix'}])
        self.assertEqual(checkpoint.cursor, {'checked': {'example.org/forge/alice': now.date().isoformat()}})
        self.assertEqual(importer.classify(rows[2], private=True), ('review.submitted', 42))
        self.assertEqual(importer.classify(rows[1], private=True), (None, None))

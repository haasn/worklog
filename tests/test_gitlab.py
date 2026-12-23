import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from worklog.config import SOURCES


class GitLabTests(unittest.TestCase):
    def test_failed_page_leaves_the_instance_checkpoint_unchanged(self):
        importer = SOURCES['gitlab'](username='alice', instances=['gitlab.example.org'])
        now = datetime.now(UTC)
        key = 'gitlab.example.org/alice'
        previous = (now.date() - timedelta(days=4)).isoformat()
        cursor = {'checked': {key: previous, 'other.example.org/alice': previous}}
        row = {'id': 33, 'project_id': 42, 'created_at': now.isoformat(), 'action_name': 'accepted',
               'target_type': 'MergeRequest', 'target_iid': 8, 'target_title': 'Fix it',
               'author_username': 'Alice'}
        note = dict(row, id=34, action_name='commented on', target_type='DiffNote', target_iid=70,
                    note={'id': 70, 'noteable_type': 'MergeRequest', 'noteable_iid': 8, 'body': 'Looks good\r\n'})
        foreign = dict(row, id=35, author_username='bob')
        first_page = [row, note, foreign], {'X-Next-Page': '2'}
        api = 'https://gitlab.example.org/api/v4'
        url = 'https://gitlab.example.org/org/repo/-/merge_requests/8'
        project = {'path_with_namespace': 'org/repo', 'source_branch': 'fix'}  # Also the merge request.
        with (patch.object(importer, 'request', return_value=(project, {})) as lookup,
              patch.object(importer, 'page', side_effect=[first_page, RuntimeError('unavailable')]) as page):
            batches = importer.poll('desk', cursor)
            batch = next(batches)
            self.assertEqual(batch.cursor, cursor)
            self.assertEqual(len(batch.events), 2)
            self.assertEqual(batch.events[0], {'v': 1, 'source': 'gitlab', 'machine': 'desk',
                                               'id': 'gitlab.example.org:event:33', 'ts': now.isoformat(),
                                               'type': 'pull_request.merged', 'data': {'repository_id': 42,
                                               'repository': 'org/repo', 'item_kind': 'pull_request', 'item_number': 8,
                                               'item_title': 'Fix it', 'url': url}, 'branch': 'fix'})
            self.assertEqual(batch.events[1]['data'], batch.events[0]['data'] | {'url': f'{url}#note_70',
                                                                                      'text': 'Looks good'})
            self.assertEqual([call.args for call in lookup.call_args_list],
                             [(api, 'projects/42', None), (api, 'projects/42/merge_requests/8', None)])
            with self.assertRaisesRegex(RuntimeError, 'unavailable'):
                next(batches)
            page.assert_called_with(api, 'users/alice/events', auth=None, page=2, per_page=100, sort='desc',
                                    after=(now.date() - timedelta(days=8)).isoformat())

        with patch.object(importer, 'page', side_effect=[first_page, ([], {})]):
            replay, checkpoint = list(importer.poll('desk', batch.cursor))
        self.assertEqual(replay.events, batch.events)
        self.assertEqual(checkpoint.cursor, {'checked': cursor['checked'] | {key: now.date().isoformat()}})
        self.assertNotEqual(cursor, checkpoint.cursor)

    def test_authenticated_feed_has_its_own_backfill(self):
        api = 'https://gitlab.example.org/api/v4'
        importer = SOURCES['gitlab'](username='alice', instance=api, backfill_days=7,
                                     token_files={api: '/unused/test-token'})
        today = datetime.now(UTC).date()
        cursor = {'checked': {'gitlab.example.org/alice': today.isoformat()}}
        auth = {'Authorization': 'Bearer fixture'}
        with (patch.object(importer, 'read_token', return_value='fixture'),
              patch.object(importer, 'request', side_effect=[({'username': 'alice'}, {}), ([], {})]) as request):
            checkpoint, = importer.poll('desk', cursor)
        request.assert_called_with(api, 'events', auth, after=(today - timedelta(days=9)).isoformat(),
                                   sort='desc', per_page=100, page=1)
        self.assertIn('gitlab.example.org/alice:private', checkpoint.cursor['checked'])

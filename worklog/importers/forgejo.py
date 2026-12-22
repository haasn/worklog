"""Import actions performed by a Forgejo account."""

from itertools import count

from .forge import PublicForge


_ACTIONS = {
    'commit_repo': 'git.push',
    'push_tag': 'git.push',
    'create_issue': 'issue.opened',
    'close_issue': 'issue.closed',
    'reopen_issue': 'issue.reopened',
    'create_pull_request': 'pull_request.opened',
    'close_pull_request': 'pull_request.closed',
    'reopen_pull_request': 'pull_request.reopened',
    'merge_pull_request': 'pull_request.merged',
    'comment_issue': 'comment.created',
    'comment_pull': 'comment.created',
    'approve_pull_request': 'review.submitted',
    'reject_pull_request': 'review.submitted',
    'pull_review_dismissed': 'review.dismissed',
    'publish_release': 'release.published',
}


class Forgejo(PublicForge):
    source = 'forgejo'
    domain = 'codeberg.org'
    api_path = '/api/v1'
    time_field = 'created'
    windowed = True
    ordered = True
    auth_scheme = 'token'

    def pages(self, url, since, auth):
        resource = f'users/{self.username}/activities/feeds'
        for page in count(1):
            rows, _ = self.page(url, resource, auth=auth, page=page, limit=50,
                                **{'only-performed-by': 'true'})
            if not rows:
                break
            yield rows

    def classify(self, row, *, private):
        if row.get('act_user_id') != row.get('user_id'):
            return None, None
        if not private and (row.get('is_private') is True or (row.get('repo') or {}).get('private') is True):
            return None, None
        return _ACTIONS.get(row.get('op_type')), row.get('repo_id')

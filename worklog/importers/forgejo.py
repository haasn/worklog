"""Import actions performed by a Forgejo account."""

import json
from itertools import count

from .forge import PublicForge, reference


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
_TITLED = ('create_issue', 'create_pull_request', 'merge_pull_request')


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

    def pushed_ref(self, row):
        return row.get('ref_name')

    def push_url(self, row, repository):
        try:
            push = json.loads(row.get('content') or '{}')
            before = push['CompareURL'].rpartition('/')[2].partition('...')[0]
            return self.changes_url(repository, before, push['HeadCommit']['Sha1'])
        except (AttributeError, KeyError, TypeError, ValueError):
            return None

    def details(self, row, kind, repository_id, url, auth):
        repository = (row.get('repo') or {}).get('full_name')
        comment = row.get('comment') or {}
        if kind.startswith(('pull_request.', 'review.')) or row.get('op_type') == 'comment_pull':
            item = 'pull_request'
        elif kind.startswith('issue.') or row.get('op_type') == 'comment_issue':
            item = 'pull_request' if comment.get('pull_request_url') else 'issue'
        else:
            return reference(repository) | {'url': self.push_url(row, repository) if kind == 'git.push' else None}
        # Forgejo prefixes legacy activity content with the index and puts it first in newer JSON arrays.
        content = row.get('content')
        number = title = None
        if isinstance(content, str):
            if content.startswith('['):
                try:
                    parts = json.loads(content)
                except ValueError:
                    parts = []
                if isinstance(parts, list) and parts:
                    number = parts[0]
                    # For comments and reviews, this is their text instead.
                    if len(parts) > 1 and row.get('op_type') in _TITLED:
                        title = parts[1]
            else:
                number = content.partition('|')[0]
        if isinstance(number, str) and len(number) <= 19 and number.isascii() and number.isdecimal():
            number = int(number)
        data = reference(repository, item, number)
        if repository and 'item_number' in data:
            page = 'pulls' if item == 'pull_request' else 'issues'
            found = self.lookup(url, f'repos/{repository}/{page}/{number}', auth)
            data = reference(repository, item, number, title or found.get('title'))
            head = found.get('head') or {}
            # The ref of a deleted branch is `refs/pull/N/head`, but the label keeps its name.
            branch = head.get('label' if str(head.get('ref')).startswith('refs/') else 'ref')
            source = (head.get('repo') or {}).get('full_name')
            data['branch'] = self.source_branch(branch, source, (found.get('user') or {}).get('login'))
            data['url'] = comment.get('html_url') or f'{self.web_url}/{repository}/{page}/{number}'
            data['text'] = comment.get('body')
            if kind in ('issue.opened', 'pull_request.opened'):
                data['text'] = found.get('body')
        return data

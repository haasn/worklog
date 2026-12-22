"""Import GitLab user contribution events."""

from datetime import timedelta
from itertools import count

from .forge import PublicForge, has_next


_ACTIONS = {
    'Issue': {'opened': 'issue.opened', 'closed': 'issue.closed', 'reopened': 'issue.reopened'},
    'MergeRequest': {'opened': 'pull_request.opened', 'closed': 'pull_request.closed',
                     'reopened': 'pull_request.reopened', 'accepted': 'pull_request.merged',
                     'merged': 'pull_request.merged', 'approved': 'review.submitted'},
    'Note': {'commented on': 'comment.created'},
}


class GitLab(PublicForge):
    source = 'gitlab'
    domain = 'gitlab.com'
    api_path = '/api/v4'
    windowed = True
    auth_scheme = 'Bearer'
    login_field = 'username'

    def pages(self, url, since, auth):
        # GitLab's exclusive date filter uses the instance's time zone, not UTC.
        after = (since - timedelta(days=2)).isoformat()
        resource = 'events' if auth else f'users/{self.username}/events'
        query = {'scope': 'all'} if auth else {}
        for page in count(1):
            rows, headers = self.page(url, resource, auth=auth, after=after, sort='desc',
                                      per_page=100, page=page, **query)
            if rows:
                yield rows
            if not has_next(headers) and not headers.get('X-Next-Page'):
                break

    def classify(self, row, *, private):
        action = row.get('action_name')
        target = row.get('target_type')
        if action in ('pushed', 'pushed new', 'pushed to'):
            kind = 'git.push'
        else:
            kind = _ACTIONS.get(target, {}).get(action)
        return kind, row.get('project_id')

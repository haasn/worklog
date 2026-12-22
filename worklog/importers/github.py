"""Import GitHub user events, including GitHub Enterprise Server feeds."""

from .forge import PublicForge, has_next, reference


_ACTIONS = {
    'IssuesEvent': {'opened': 'issue.opened', 'closed': 'issue.closed', 'reopened': 'issue.reopened'},
    'PullRequestEvent': {'opened': 'pull_request.opened', 'closed': 'pull_request.closed',
                         'reopened': 'pull_request.reopened', 'merged': 'pull_request.merged'},
    'IssueCommentEvent': {'created': 'comment.created'},
    'CommitCommentEvent': {'created': 'comment.created'},
    'PullRequestReviewCommentEvent': {'created': 'comment.created'},
    'PullRequestReviewEvent': {'created': 'review.submitted', 'dismissed': 'review.dismissed'},
    'ReleaseEvent': {'published': 'release.published'},
}


class GitHub(PublicForge):
    source = 'github'
    domain = 'github.com'
    api_path = '/api/v3'
    headers = {'Accept': 'application/vnd.github+json'}
    auth_scheme = 'Bearer'

    def parse_instance(self, value):
        origin, url = super().parse_instance(value)
        if origin in ('github.com', 'api.github.com'):
            return 'github.com', 'https://api.github.com'
        return origin, url

    def pages(self, url, since, auth):
        resource = f'users/{self.username}/events'
        if auth is None:
            resource += '/public'
        for page in range(1, 4):
            rows, headers = self.page(url, resource, auth=auth, per_page=100, page=page)
            if rows:
                yield rows
            if not has_next(headers):
                break

    def classify(self, row, *, private):
        if not private and row.get('public') is False:
            return None, None
        event_type = row.get('type')
        repo = row.get('repo') or {}
        if event_type == 'PushEvent':
            return 'git.push', repo.get('id')
        payload = row.get('payload') or {}
        action = payload.get('action')
        if (event_type == 'PullRequestEvent' and action == 'closed'
                and (payload.get('pull_request') or {}).get('merged') is True):
            action = 'merged'
        return _ACTIONS.get(event_type, {}).get(action), repo.get('id')

    def pushed_ref(self, row):
        return (row.get('payload') or {}).get('ref')

    def details(self, row, kind, repository_id, url, auth):
        repository = (row.get('repo') or {}).get('name')
        event_type = row.get('type')
        payload = row.get('payload') or {}
        if event_type in ('PullRequestEvent', 'PullRequestReviewEvent', 'PullRequestReviewCommentEvent'):
            pull = payload.get('pull_request') or {}
            return reference(repository, 'pull_request', pull.get('number') or payload.get('number'), pull.get('title'))
        if event_type in ('IssuesEvent', 'IssueCommentEvent'):
            issue = payload.get('issue') or {}
            item = 'pull_request' if isinstance(issue.get('pull_request'), dict) else 'issue'
            return reference(repository, item, issue.get('number'), issue.get('title'))
        return reference(repository)

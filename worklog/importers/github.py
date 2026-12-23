"""Import GitHub user events, including GitHub Enterprise Server feeds."""

from .forge import ForgeHTTPError, PublicForge, has_next, reference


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
    _limited = False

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

    def lookup(self, url, resource, auth) -> dict:
        # Rate limits are low without a token. Polls replay the whole feed, so a later one can fill the gaps.
        if resource not in self._found and not self._limited:
            try:
                found, _ = self.request(url, resource, auth)
                self._found[resource] = found if isinstance(found, dict) else {}
            except ForgeHTTPError as exc:
                self._limited = exc.status in (403, 429)
                self._found[resource] = {}
        return self._found.get(resource, {})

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

    def head_branch(self, pull):
        head = pull.get('head') or {}
        repository = (head.get('repo') or {}).get('full_name')
        return self.source_branch(head.get('ref'), repository, (pull.get('user') or {}).get('login'))

    def details(self, row, kind, repository_id, url, auth):
        repository = (row.get('repo') or {}).get('name')
        event_type = row.get('type')
        payload = row.get('payload') or {}
        written = payload.get('comment') or payload.get('review') or payload.get('release') or {}
        if event_type == 'PushEvent':
            url = self.changes_url(repository, payload.get('before'), payload.get('head'))
            return reference(repository) | {'url': url}
        if event_type in ('PullRequestEvent', 'PullRequestReviewEvent', 'PullRequestReviewCommentEvent'):
            pull = payload.get('pull_request') or {}
            number = pull.get('number') or payload.get('number')
            if not number:
                return reference(repository) | {'url': written.get('html_url'), 'text': written.get('body')}
            # The feed only has an excerpt.
            pull = pull | self.lookup(url, f'repos/{repository}/pulls/{number}', auth)
            data = reference(repository, 'pull_request', number, pull.get('title'))
            data['branch'] = self.head_branch(pull)
            text = pull.get('body') if kind == 'pull_request.opened' else written.get('body')
            return data | {'url': written.get('html_url') or f'{self.web_url}/{repository}/pull/{number}', 'text': text}
        if event_type in ('IssuesEvent', 'IssueCommentEvent'):
            issue = payload.get('issue') or {}
            item = 'pull_request' if isinstance(issue.get('pull_request'), dict) else 'issue'
            data = reference(repository, item, issue.get('number'), issue.get('title'))
            if item == 'pull_request':
                pull = self.lookup(url, f"repos/{repository}/pulls/{issue.get('number')}", auth)
                data['branch'] = self.head_branch(pull)
            text = issue.get('body') if kind == 'issue.opened' else written.get('body')
            return data | {'url': written.get('html_url') or issue.get('html_url'), 'text': text}
        return reference(repository) | {'url': written.get('html_url'), 'text': written.get('body')}

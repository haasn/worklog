"""Import GitLab user contribution events."""

from datetime import timedelta
from itertools import count

from .forge import ForgeHTTPError, PublicForge, has_next, reference


_NOTES = ('Note', 'DiffNote', 'DiscussionNote')
_ACTIONS = {
    'Issue': {'opened': 'issue.opened', 'closed': 'issue.closed', 'reopened': 'issue.reopened'},
    'WorkItem': {'opened': 'issue.opened', 'closed': 'issue.closed', 'reopened': 'issue.reopened'},
    'MergeRequest': {'opened': 'pull_request.opened', 'closed': 'pull_request.closed',
                     'reopened': 'pull_request.reopened', 'accepted': 'pull_request.merged',
                     'merged': 'pull_request.merged', 'approved': 'review.submitted'},
    **dict.fromkeys(_NOTES, {'commented on': 'comment.created'}),
}


class GitLab(PublicForge):
    source = 'gitlab'
    domain = 'gitlab.com'
    api_path = '/api/v4'
    windowed = True
    auth_scheme = 'Bearer'
    login_field = 'username'

    def __init__(self, **options):
        super().__init__(**options)
        self._repositories = {}

    def pages(self, url, since, auth):
        # GitLab's exclusive date filter uses the instance's time zone, not UTC.
        after = (since - timedelta(days=2)).isoformat()
        resource = 'events' if auth else f'users/{self.username}/events'
        for page in count(1):
            rows, headers = self.page(url, resource, auth=auth, after=after, sort='desc',
                                      per_page=100, page=page)
            if rows:
                yield rows
            if not has_next(headers) and not headers.get('X-Next-Page'):
                break

    def classify(self, row, *, private):
        author = row.get('author_username')
        if not isinstance(author, str) or author.lower() != self.username.lower():
            return None, None
        action = row.get('action_name')
        target = row.get('target_type')
        if action in ('pushed', 'pushed new', 'pushed to'):
            kind = 'git.push'
        else:
            kind = _ACTIONS.get(target, {}).get(action)
        return kind, row.get('project_id')

    def repository(self, repository_id, url, auth):
        if type(repository_id) is not int or repository_id <= 0:
            return None
        key = url, repository_id
        if key not in self._repositories:
            name = None
            # A read_user token can read events but may be rejected by the Projects API.
            for credentials in (None, auth) if auth else (None,):
                try:
                    project, _ = self.request(url, f'projects/{repository_id}', credentials)
                    name = project.get('path_with_namespace') if isinstance(project, dict) else None
                    break
                except ForgeHTTPError as exc:
                    if exc.status not in (401, 403, 404):
                        raise
            self._repositories[key] = name
        return self._repositories[key]

    def pushed_ref(self, row):
        push = row.get('push_data') or {}
        return f"refs/heads/{push.get('ref') or ''}" if push.get('ref_type') == 'branch' else None

    def details(self, row, kind, repository_id, url, auth):
        repository = self.repository(repository_id, url, auth)
        target = row.get('target_type')
        number = row.get('target_iid')
        if target in _NOTES:
            note = row.get('note') or {}
            target = note.get('noteable_type')
            number = note.get('noteable_iid')
        item = {'Issue': 'issue', 'WorkItem': 'issue', 'MergeRequest': 'pull_request'}.get(target)
        return reference(repository, item, number, row.get('target_title'))

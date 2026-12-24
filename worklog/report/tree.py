"""The hierarchy of projects and their tasks."""

from collections import defaultdict
from collections.abc import Iterable, Iterator
from itertools import takewhile


class Tree:
    """Projects at the top, which have no parent, with tasks at any depth below them.

    Tasks of a missing project, or with a cycle above them, are not part of it.
    """

    def __init__(self, rows: Iterable[dict]):
        self._rows = {row['id']: row for row in rows}
        self.projects = [row for row in self._rows.values() if row.get('parent') is None]
        below = [row for row in self._rows.values() if row.get('parent') is not None]
        self._paths: dict[str, tuple[str, ...]] = {row['id']: (row['id'],) for row in self.projects}
        self._divided = {row['parent'] for row in below}
        self._children: dict[str, list[str]] = defaultdict(list)
        for row in below:
            path = [row['id']]
            while path[-1] not in self._paths and (parent := self._rows[path[-1]]['parent']) in self._rows and parent not in path:
                path.append(parent)
            if above := self._paths.get(path.pop()):
                for node in reversed(path):
                    above = self._paths[node] = (*above, node)
            if not row.get('archived'):
                self._children[row['parent']].append(row['id'])
        self.tasks = [row for row in below if row['id'] in self._paths]

    def __contains__(self, node: object) -> bool:
        return node in self._paths

    def __iter__(self) -> Iterator[str]:
        return iter(self._paths)

    def is_task(self, node: str | None) -> bool:
        return len(self.path(node)) > 1

    def path(self, node: str | None) -> tuple[str, ...]:
        """List a node after everything above it, starting with the project."""
        return self._paths.get(node, ())

    def root(self, node: str) -> str:
        return self._paths[node][0]

    def children(self, node: str | None) -> list[str]:
        """List what work on a node can be divided into, leaving out what is archived."""
        return self._children.get(node, [])

    def over(self, node: str) -> frozenset[str]:
        """The other projects a task can claim work from, including those of the tasks above it."""
        root, *tasks = self._paths[node]
        return frozenset(project for task in tasks for project in self._rows[task].get('over', ())
                         if project != root and self._paths.get(project) == (project,))

    def best(self, nodes: Iterable[str]) -> frozenset[str]:
        """Prefer nodes to those above them, and then those without tasks to others, which match work in general."""
        nodes = frozenset(nodes)
        lowest = nodes.difference(*(self._paths[node][:-1] for node in nodes))
        return lowest - self._divided or lowest

    def shared(self, nodes: Iterable[str]) -> tuple[str, ...]:
        """Return the part of their paths which all of some nodes have in common."""
        paths = [self.path(node) for node in nodes]
        return tuple(level[0] for level in takewhile(lambda level: len(set(level)) == 1, zip(*paths)))

    def name(self, node: str) -> str:
        """Name a node along with those above it."""
        return '/'.join(self._rows[part]['name'] for part in self._paths[node])

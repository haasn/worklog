"""ActivityWatch adapter boundary. No server access until ingestion is implemented."""

from collections.abc import Iterator
from dataclasses import dataclass
from typing import TypedDict

from . import Batch, Cursor


class BucketPosition(TypedDict):
    timestamp: str
    event_id: int


@dataclass
class ActivityWatch:
    url: str = 'http://localhost:5600'

    def poll(self, machine: str, cursor: Cursor | None) -> Iterator[Batch]:
        """Resume each bucket at its last BucketPosition to revisit open heartbeats."""
        raise NotImplementedError('ActivityWatch ingestion is not implemented yet')

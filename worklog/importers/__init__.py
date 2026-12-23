"""Contract for polling one configured source. Importers never write the journal."""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Protocol

from ..model import Event

# JSON-serializable, private to one importer instance on one machine.
Cursor = dict[str, object]


@dataclass(frozen=True)
class Batch:
    events: Sequence[Event]
    cursor: Cursor  # Safe to resume here only after all events are durable.


@dataclass
class FileSource:
    """Settings of an importer which reads local files, by default those in their usual place."""
    path: str | None = None

    def __post_init__(self):
        if self.path is not None and (not isinstance(self.path, str) or not self.path):
            raise ValueError('path must be the name of a file or directory')


class Importer(Protocol):
    # Increase this when recording more, to replay the retained history once.
    revision: int = 1
    # What the settings select, as a JSON value. The retained history is replayed when it changes.
    selection: object = None

    # Importers with a method `use_patterns` get the attribute, or None for any, and the regular
    # expression of each pattern of a project which applies to them, before anything else.

    def poll(self, machine: str, cursor: Cursor | None) -> Iterator[Batch]:
        """Yield independently checkpointable batches, starting with None on first run."""
        ...

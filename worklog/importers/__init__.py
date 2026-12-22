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


class Importer(Protocol):
    # Increase this when recording more, to replay the retained history once.
    revision: int = 1

    def poll(self, machine: str, cursor: Cursor | None) -> Iterator[Batch]:
        """Yield independently checkpointable batches, starting with None on first run."""
        ...

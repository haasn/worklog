"""On-disk record format; see docs/data-model.md."""

import json
from datetime import UTC, datetime
from typing import Literal, NotRequired, TypedDict

# Branches with all kinds of work.
TRUNKS = {'master', 'main', 'trunk', 'develop'}


class Event(TypedDict):
    v: Literal[1]
    ts: str
    machine: str
    source: str
    id: str
    type: str
    project: NotRequired[str]
    branch: NotRequired[str]
    device: NotRequired[str]
    duration: NotRequired[float]
    data: NotRequired[dict[str, object]]


def normalize(event: Event, machine: str) -> Event:
    if not isinstance(event, dict) or type(event.get('v')) is not int or event['v'] != 1:
        raise ValueError('expected a version 1 event')
    for key in ('machine', 'source', 'id', 'type', 'ts', 'project', 'branch', 'device'):
        if key in Event.__required_keys__ or key in event:
            if not isinstance(event.get(key), str) or not event[key].strip():
                raise ValueError(f'expected nonempty {key}')
    if event['machine'] != machine:
        raise ValueError('event does not belong to this machine')
    if not isinstance(event.get('data', {}), dict):
        raise ValueError('expected data object')
    duration = event.get('duration', 0)
    if type(duration) not in (int, float) or not 0 <= duration < float('inf'):
        raise ValueError('invalid duration')
    stamp = datetime.fromisoformat(event['ts'])
    if stamp.tzinfo is None:
        raise ValueError('timestamp requires a timezone')
    utc = stamp.astimezone(UTC).isoformat(timespec='microseconds')
    result = dict(event, ts=utc.removesuffix('+00:00') + 'Z')
    # Compare only JSON values, including when a batch is replayed from disk.
    return json.loads(json.dumps(result, allow_nan=False))

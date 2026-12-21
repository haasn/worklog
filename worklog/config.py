import os
import socket
import tomllib
from dataclasses import dataclass
from pathlib import Path

from .importers.activitywatch import ActivityWatch
from .importers.claude import Claude
from .importers.jsonl import JsonLines
from .importers.pi import Pi

SOURCES = {'jsonl': JsonLines, 'activitywatch': ActivityWatch, 'claude': Claude, 'pi': Pi}


def xdg(name: str, default: str) -> Path:
    base = Path(os.environ.get(name, ''))
    return (base if base.is_absolute() else Path.home() / default) / 'worklog'


@dataclass
class Config:
    root: Path
    machine: str
    enabled: dict[str, dict]

    @classmethod
    def load(cls):
        path = xdg('XDG_CONFIG_HOME', '.config') / 'config.toml'
        try:
            with path.open('rb') as stream:
                config = tomllib.load(stream)
        except FileNotFoundError:
            config = {}
        sources = config.get('importers', {})
        if not isinstance(sources, dict) or config.keys() - {'importers'}:
            raise ValueError('expected [importers.NAME] sections')
        enabled = {}
        for name, options in sources.items():
            if name not in SOURCES or not isinstance(options, dict):
                raise ValueError(f'invalid importer: {name}')
            active = options.pop('enabled', True)
            if not isinstance(active, bool):
                raise ValueError(f'{name}.enabled must be boolean')
            if active:
                enabled[name] = options
        return cls(xdg('XDG_DATA_HOME', '.local/share'), socket.gethostname(), enabled)

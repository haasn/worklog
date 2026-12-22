import fcntl
import json
import os
import re
import socket
import tempfile
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .importers.activitywatch import ActivityWatch
from .importers.claude import Claude
from .importers.fish import Fish
from .importers.forge import PublicForge
from .importers.forgejo import Forgejo
from .importers.git import Git
from .importers.github import GitHub
from .importers.gitlab import GitLab
from .importers.pi import Pi
from .importers.zed import Zed

SOURCES = {
    'activitywatch': ActivityWatch,
    'claude': Claude,
    'fish': Fish,
    'forgejo': Forgejo,
    'git': Git,
    'github': GitHub,
    'gitlab': GitLab,
    'pi': Pi,
    'zed': Zed,
}


def xdg(name: str, default: str) -> Path:
    base = Path(os.environ.get(name, ''))
    return (base if base.is_absolute() else Path.home() / default) / 'worklog'


def config_path() -> Path:
    return xdg('XDG_CONFIG_HOME', '.config') / 'config.toml'


def _update(text: str, name: str, active: bool, path: str | None) -> str:
    expected = tomllib.loads(text)
    sources = expected.setdefault('importers', {})
    if name not in sources:
        if not active:
            return text
        text += ('\n\n' if text else '') + f'[importers.{name}]\n'
        if path is not None:
            text += f'path = {json.dumps(path, ensure_ascii=False)}\n'
        tomllib.loads(text)
        return text
    options = sources[name]
    changes = {}
    if active != options.get('enabled', True):
        changes['enabled'] = active
    if path is not None and path != options.get('path'):
        changes['path'] = path
    if not changes:
        return text

    # Edit only simple table assignments. Reparse before saving so unusual TOML
    # layouts cannot accidentally change another option or importer.
    lines = text.splitlines(keepends=True)
    problem = f'edit [importers.{name}] manually in config.toml'
    header = re.compile(rf'\s*\[\s*importers\s*\.\s*{re.escape(name)}\s*\]')
    start = next((i + 1 for i, line in enumerate(lines) if header.match(line)), None)
    if start is None:
        raise ValueError(problem)
    for key, value in changes.items():
        literal = json.dumps(value, ensure_ascii=False)
        if key not in options:
            if not lines[start - 1].endswith('\n'):
                lines[start - 1] += '\n'
            lines.insert(start, f'{key} = {literal}\n')
        else:
            assignment = re.compile(rf'''(\s*{key}\s*=\s*)("(?:[^"\\]|\\.)*"|'[^']*'|true|false)''')
            for i in range(start, len(lines)):
                if lines[i].lstrip().startswith('['):
                    break
                match = assignment.match(lines[i])
                if match:
                    lines[i] = match[1] + literal + lines[i][match.end():]
                    break
        options[key] = value
    result = ''.join(lines)
    if tomllib.loads(result) != expected:
        raise ValueError(problem)
    return result


def set_enabled(name: str, active: bool, path: str | None = None) -> None:
    if name not in SOURCES:
        raise ValueError(f'unknown importer: {name}')
    if name == 'activitywatch' and path is not None:
        raise ValueError('ActivityWatch uses the local server, not a file path')
    if path is not None and issubclass(SOURCES[name], PublicForge):
        raise ValueError(f'configure [importers.{name}] in config.toml instead of passing a file path')
    if path is not None:
        path = str(Path(path).expanduser().absolute())
    target = config_path().resolve()
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory = os.open(target.parent, os.O_DIRECTORY | os.O_RDONLY)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX)
        original = target.read_text(encoding='utf-8') if target.exists() else ''
        updated = _update(original, name, active, path)
        if updated == original:
            return
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
            try:
                tmp.write(updated.encode())
                tmp.flush()
                os.fsync(tmp.fileno())
                os.replace(tmp.name, target)
                os.fsync(directory)
            finally:
                Path(tmp.name).unlink(missing_ok=True)
    finally:
        os.close(directory)


@dataclass
class Config:
    root: Path
    machine: str
    options: dict[str, dict]
    disabled: set[str] = field(default_factory=set)

    @property
    def enabled(self) -> dict[str, dict]:
        return {name: opts for name, opts in self.options.items() if name not in self.disabled}

    @classmethod
    def load(cls):
        path = config_path()
        try:
            with path.open('rb') as stream:
                config = tomllib.load(stream)
        except FileNotFoundError:
            config = {}
        sources = config.get('importers', {})
        if not isinstance(sources, dict) or config.keys() - {'importers'}:
            raise ValueError('expected [importers.NAME] sections')
        disabled = set()
        for name, options in sources.items():
            if name not in SOURCES or not isinstance(options, dict):
                raise ValueError(f'invalid importer: {name}')
            active = options.pop('enabled', True)
            if not isinstance(active, bool):
                raise ValueError(f'{name}.enabled must be boolean')
            if not active:
                disabled.add(name)
        return cls(xdg('XDG_DATA_HOME', '.local/share'), socket.gethostname(), sources, disabled)

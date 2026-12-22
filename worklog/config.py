import fcntl
import json
import os
import re
import socket
import tempfile
import tomllib
from collections.abc import Callable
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
_SECTIONS = ('source', 'importers')


def xdg(name: str, default: str) -> Path:
    base = Path(os.environ.get(name, ''))
    return (base if base.is_absolute() else Path.home() / default) / 'worklog'


def config_path() -> Path:
    return xdg('XDG_CONFIG_HOME', '.config') / 'config.toml'


def _interval_seconds(name: str, value: object) -> int:
    match = re.fullmatch(r'([0-9]+)([smhd])', value) if isinstance(value, str) else None
    if match is None or not (amount := int(match[1])):
        raise ValueError(f'{name}.interval must be a positive whole number followed by s, m, h, or d')
    return amount * {'s': 1, 'm': 60, 'h': 3600, 'd': 86400}[match[2]]


def sources(config: dict) -> dict[str, dict]:
    """Return the options of each source from [source.NAME], or formerly [importers.NAME]."""
    result: dict[str, dict] = {}
    for section in _SECTIONS:
        tables = config.get(section, {})
        if not isinstance(tables, dict):
            raise ValueError(f'expected [{section}.NAME] sections')
        for name, options in tables.items():
            if name not in SOURCES or not isinstance(options, dict):
                raise ValueError(f'invalid source: {name}')
            if name in result:
                raise ValueError(f'{name} is in both [source.{name}] and [importers.{name}]')
            result[name] = options
    return result


def source_table(config: dict, name: str) -> tuple[str, str]:
    return next((section for section in _SECTIONS if name in config.get(section, {})), 'source'), name


def _update(text: str, name: str, changes: dict, *, create: bool) -> str:
    config = tomllib.loads(text)
    table = source_table(config, name)
    options = sources(config).get(name)
    if options is None:
        if not create:
            raise ValueError(f'no profile for {name}; create one with worklog config {name} KEY=VALUE')
        text = _add_table(text, table)
        options = {}
        changes = {'enabled': False, **changes}
    if create:
        settings = options | changes
        settings.pop('enabled', None)
        if 'interval' in settings:
            _interval_seconds(name, settings.pop('interval'))
        if issubclass(SOURCES[name], PublicForge):
            if 'username' not in settings:
                raise ValueError(f'{name} requires username=NAME')
            if 'instance' in changes and 'instances' in options:
                settings.pop('instances')
                changes = {**changes, 'instances': None}
        try:
            SOURCES[name](**settings)
        except TypeError:
            raise ValueError(f'invalid settings for {name}') from None

    return _update_table(text, table, changes)


def _add_table(text: str, table: tuple[str, ...]) -> str:
    return text + ('\n\n' if text.strip() else '') + f'[{".".join(table)}]\n'


def _update_table(text: str, table: tuple[str, ...], changes: dict) -> str:
    """Set keys of an existing table, or remove those set to None."""
    # Edit only simple table assignments. Reparse before saving so unusual TOML
    # layouts cannot accidentally change another option or importer.
    expected = tomllib.loads(text)
    options = expected
    for part in table:
        options = options[part]
    lines = text.splitlines(keepends=True)
    problem = f'edit [{".".join(table)}] manually in config.toml'
    path = r'\s*\.\s*'.join(map(re.escape, table))
    header = re.compile(rf'\s*\[\s*{path}\s*\]')
    start = next((i + 1 for i, line in enumerate(lines) if header.match(line)), None)
    if start is None:
        raise ValueError(problem)
    for key, value in reversed(changes.items()):
        if key in options and options[key] == value and type(options[key]) is type(value):
            continue
        literal = json.dumps(value, ensure_ascii=False)
        if key not in options:
            if not lines[start - 1].endswith('\n'):
                lines[start - 1] += '\n'
            lines.insert(start, f'{key} = {literal}\n')
        else:
            scalar = r'''"(?:[^"\\]|\\.)*"|'[^']*'|\[.*?\]|\d+|true|false'''
            assignment = re.compile(rf'(\s*)({re.escape(key)}\s*=\s*)({scalar})(?=\s*(?:#|$))')
            for i in range(start, len(lines)):
                if lines[i].lstrip().startswith('['):
                    break
                match = assignment.match(lines[i])
                if match:
                    suffix = lines[i][match.end():]
                    if value is None:
                        lines[i] = match[1] + suffix.lstrip() if '#' in suffix else ''
                    else:
                        lines[i] = match[1] + match[2] + literal + suffix
                    break
        if value is None:
            options.pop(key, None)
        else:
            options[key] = value
    result = ''.join(lines)
    if tomllib.loads(result) != expected:
        raise ValueError(problem)
    return result


def set_enabled(name: str, active: bool) -> None:
    _save(name, {'enabled': active}, create=False)


def configure(name: str, assignments: list[str]) -> None:
    changes = {}
    for assignment in assignments:
        key, sep, value = assignment.partition('=')
        if key == 'instances':
            key = 'instance'
        if not sep or not value or key in changes:
            raise ValueError('expected distinct KEY=VALUE assignments')
        if key == 'enabled':
            if value not in ('true', 'false'):
                raise ValueError('enabled must be true or false')
            value = value == 'true'
        elif key == 'path':
            value = str(Path(value).expanduser().absolute())
        elif key == 'instance':
            if ',' in value:
                raise ValueError(f'{name} supports only one instance; use instance=URL')
            value = value.strip()
        elif key in ('port', 'backfill_days'):
            value = int(value)
            if key == 'port' and not 1 <= value <= 65535:
                raise ValueError('port must be between 1 and 65535')
        elif key == 'identities':
            value = [part.strip() for part in value.split(',')]
            if not all(value):
                raise ValueError('expected identities=EMAIL[,EMAIL...]')
        elif key not in ('username', 'title_regex', 'interval'):
            raise ValueError(f'unsupported setting for {name}; use worklog auth for API tokens')
        changes[key] = value
    _save(name, changes, create=True)


def _save(name: str, changes: dict, *, create: bool) -> None:
    if name not in SOURCES:
        raise ValueError(f'unknown importer: {name}')
    _edit_config(lambda text: _update(text, name, changes, create=create))


def _read_config(target: Path) -> str:
    try:
        return target.read_bytes().decode('utf-8')
    except FileNotFoundError:
        return ''


def _edit_config(update: Callable[[str], str]) -> None:
    target = config_path().resolve()
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory = os.open(target.parent, os.O_DIRECTORY | os.O_RDONLY)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX)
        original = _read_config(target)
        updated = update(original)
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


def load_profiles() -> dict[str, dict]:
    config = tomllib.loads(_read_config(config_path()))
    if config.keys() - {*_SECTIONS, 'report'}:
        raise ValueError('expected [source.NAME] or [report] sections')
    return sources(config)


@dataclass
class Config:
    root: Path
    machine: str
    options: dict[str, dict]
    disabled: set[str] = field(default_factory=set)
    intervals: dict[str, int] = field(default_factory=dict)

    @property
    def enabled(self) -> dict[str, dict]:
        return {name: opts for name, opts in self.options.items() if name not in self.disabled}

    @classmethod
    def load(cls):
        profiles = load_profiles()
        disabled = set()
        intervals = {}
        for name, options in profiles.items():
            active = options.pop('enabled', True)
            if not isinstance(active, bool):
                raise ValueError(f'{name}.enabled must be boolean')
            if not active:
                disabled.add(name)
            if 'interval' in options:
                intervals[name] = _interval_seconds(name, options.pop('interval'))
        return cls(xdg('XDG_DATA_HOME', '.local/share'), socket.gethostname(), profiles, disabled, intervals)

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
# Options which affect what reports show, not what is imported.
SHOWN_TITLES = ('window_title', 'window_id', 'title_regex')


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


def _check_regexes(name: str, value: object) -> None:
    for regex in value if isinstance(value, list) else [value]:
        if not isinstance(regex, str) or not regex:
            raise ValueError(f'{name} must be a regular expression, or a list of them')
        try:
            re.compile(regex)
        except (re.error, OverflowError) as exc:
            raise ValueError(f'{name}: {exc}') from None


def check_source(name: str, options: dict) -> None:
    settings = dict(options)
    if not isinstance(settings.pop('enabled', True), bool):
        raise ValueError(f'{name}.enabled must be boolean')
    if 'interval' in settings:
        _interval_seconds(name, settings.pop('interval'))
    if name == 'activitywatch':
        for key in SHOWN_TITLES:
            _check_regexes(f'{name}.{key}', settings.pop(key, []))
    try:
        SOURCES[name](**settings)
    except TypeError:
        raise ValueError(f'invalid settings for {name}') from None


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
        if issubclass(SOURCES[name], PublicForge):
            if 'username' not in settings:
                raise ValueError(f'{name} requires username=NAME')
            if 'instance' in changes and 'instances' in options:
                settings.pop('instances')
                changes = {**changes, 'instances': None}
        check_source(name, settings)

    return _update_table(text, table, changes)


def _add_table(text: str, table: tuple[str, ...]) -> str:
    return text + ('' if not text or text.endswith('\n') else '\n') + ('\n' if text.strip() else '') + f'[{".".join(table)}]\n'


def _header(*table: str, nested: bool = False) -> re.Pattern[str]:
    path = r'\s*\.\s*'.join(map(re.escape, table))
    return re.compile(rf'\s*\[\s*{path}\s*{"[].]" if nested else "]"}')


def _literal(value: object) -> str:
    if isinstance(value, list):
        return f'[{", ".join(map(_literal, value))}]'
    if isinstance(value, str) and '\\' in value and value.isprintable() and "'" not in value:
        return f"'{value}'"  # Regular expressions are easier to read without escapes.
    return json.dumps(value, ensure_ascii=False).replace('\x7f', '\\u007f')


def flatten(table: dict, prefix: str = '') -> dict[str, object]:
    """Join the keys of nested tables with dots, as in `git.branch`."""
    result = {}
    for key, value in table.items():
        if isinstance(value, dict):
            result |= flatten(value, f'{prefix}{key}.')
        else:
            result[prefix + key] = value
    return result


def _assignment(lines: list[str], start: int, key: str) -> tuple[int, int, str, str, str] | None:
    """Find a key below a table header: its lines, and the text before, of and after its value."""
    path = r'\s*\.\s*'.join(rf'(?:{re.escape(part)}|"{re.escape(part)}"|\'{re.escape(part)}\')'
                            for part in key.split('.'))
    prefix = re.compile(rf'\s*{path}\s*=\s*')
    string = r'''(?:"(?:[^"\\]|\\.)*"|'[^']*')'''
    scalar = re.compile(rf'({string}|\[(?:\s*(?:{string}|\d+)\s*,?)*\s*\]|\d+|true|false)(\s*(?:#.*)?)$', re.DOTALL)
    for first in range(start, len(lines)):
        if lines[first].lstrip().startswith('['):
            break
        if match := prefix.match(lines[first]):
            value = lines[first][match.end():]
            for last in range(first, len(lines)):
                if last > first:
                    value += lines[last]
                if found := scalar.fullmatch(value):
                    return first, last + 1, match[0], *found.groups()
                if '#' in lines[last]:
                    break  # Do not drop comments inside a list.
            break
    return None


def _update_table(text: str, table: tuple[str, ...], changes: dict) -> str:
    """Set keys of an existing table, or remove those set to None. Keys can be dotted."""
    # Edit only simple table assignments. Reparse before saving so unusual TOML
    # layouts cannot accidentally change another option or importer.
    expected = tomllib.loads(text)
    options = expected
    for part in table:
        options = options[part]
    current = flatten(options)
    lines = text.splitlines(keepends=True)
    problem = ValueError(f'edit [{".".join(table)}] manually in config.toml')
    header = _header(*table)
    start = next((i + 1 for i, line in enumerate(lines) if header.match(line)), None)
    if start is None:
        raise problem
    if not lines[start - 1].endswith('\n'):
        lines[start - 1] += '\n'
    for key, value in reversed(changes.items()):
        if value is None and key not in current or key in current and (
                current[key] == value and type(current[key]) is type(value)):
            continue
        if key not in current:
            lines.insert(start, f'{key} = {_literal(value)}\n')
        else:
            found = _assignment(lines, start, key)
            if found is None:
                raise problem
            first, last, prefix, _, suffix = found
            lines[first:last] = [suffix.lstrip() if value is None else prefix + _literal(value) + suffix]
        *parents, name = key.split('.')
        target = options
        for parent in parents:
            target = target.setdefault(parent, {})
        if value is None:
            del target[name]
        else:
            target[name] = value
    result = ''.join(lines)
    if _prune(tomllib.loads(result)) != _prune(expected):
        raise problem
    return result


def _prune(config: dict, depth: int = 2) -> dict:
    """Drop the empty tables left by removing their last dotted key."""
    tables = {key: _prune(value, depth - 1) if isinstance(value, dict) else value for key, value in config.items()}
    return {key: value for key, value in tables.items() if value != {} or depth > 0}


def _remove_table(text: str, table: tuple[str, ...]) -> str:
    expected = tomllib.loads(text)
    parent = expected
    for part in table[:-1]:
        parent = parent[part]
    del parent[table[-1]]
    own = _header(*table, nested=True)
    kept: list[str] = []
    pending: list[str] = []
    removing = False
    for line in text.splitlines(keepends=True):
        if line.lstrip().startswith('['):
            removing = own.match(line) is not None
            # A comment above the next table describes that one.
            if not removing:
                kept += pending
            pending = []
        if not removing:
            kept.append(line)
        elif line.lstrip().startswith('#'):
            pending.append(line)
        elif line.strip():
            pending = []
    result = ''.join(kept)
    if removing:
        result = result.rstrip('\n') + '\n' * bool(result.strip())
    remaining = tomllib.loads(result)
    if len(table) > 1 and not parent:
        remaining.setdefault(table[0], {})
    if remaining != expected:
        raise ValueError(f'edit [{".".join(table)}] manually in config.toml')
    return result


Table = tuple[str, ...]


def edit_tables(changes: list[tuple[Table, dict | None, dict | None]], validate: Callable[[dict], object]) -> None:
    """Replace whole tables at once, given their new and current content, or None for no table."""
    def update(text: str) -> str:
        for table, value, previous in changes:
            current: object = tomllib.loads(text)
            for part in table:
                current = current.get(part) if isinstance(current, dict) else None
            if current != previous:
                raise ValueError(f'[{".".join(table)}] has changed; reload before saving')
            if value is None:
                text = _remove_table(text, table) if current is not None else text
                continue
            if current is None:
                text = _add_table(text, table)
            keys = flatten(value)
            text = _update_table(text, table, dict.fromkeys(flatten(current or {}).keys() - keys.keys()) | keys)
        validate(tomllib.loads(text))
        return text

    _edit_config(update)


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
        elif key not in ('username', 'interval', *SHOWN_TITLES):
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
    if config.keys() - {*_SECTIONS, 'project', 'report', 'exclude'}:
        raise ValueError('expected [source.NAME], [project.NAME], [report] or [exclude] sections')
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
            if name == 'activitywatch':
                for key in SHOWN_TITLES:
                    options.pop(key, None)
        return cls(xdg('XDG_DATA_HOME', '.local/share'), socket.gethostname(), profiles, disabled, intervals)

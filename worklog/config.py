import fcntl
import os
import re
import socket
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .files import check_writable, replace_file, xdg
from .importers.activitywatch import ActivityWatch
from .importers.claude import Claude
from .importers.firefox import Firefox
from .importers.fish import Fish
from .importers.forge import Forge
from .importers.forgejo import Forgejo
from .importers.git import Git
from .importers.github import GitHub
from .importers.gitlab import GitLab
from .importers.pi import Pi
from .importers.zed import Zed
from .tomledit import LayoutError, add_table, flatten, remove_table, update_table

SOURCES = {
    'activitywatch': ActivityWatch,
    'claude': Claude,
    'firefox': Firefox,
    'fish': Fish,
    'forgejo': Forgejo,
    'git': Git,
    'github': GitHub,
    'gitlab': GitLab,
    'pi': Pi,
    'zed': Zed,
}
FORGES = {name: source for name, source in SOURCES.items() if issubclass(source, Forge)}
# Options which affect what reports show, not what is imported.
SHOWN_TITLES = ('window_title', 'window_id')
_REPORTED = {'activitywatch': SHOWN_TITLES, 'git': ('inherit',)}


def config_path() -> Path:
    return xdg('XDG_CONFIG_HOME', '.config') / 'worklog/config.toml'


def tasks_path() -> Path:
    return config_path().with_name('tasks.toml')


def data_path() -> Path:
    return xdg('XDG_DATA_HOME', '.local/share') / 'worklog'


def seconds(name: str, value: object) -> int:
    """Read a duration such as `15m` from the setting called `name`."""
    match = re.fullmatch(r'([0-9]+)([smhd])', value) if isinstance(value, str) else None
    if match is None or not (amount := int(match[1])):
        raise ValueError(f'{name} must be a positive whole number followed by s, m, h, or d')
    return amount * {'s': 1, 'm': 60, 'h': 3600, 'd': 86400}[match[2]]


def sources(config: dict) -> dict[str, dict]:
    """Return the options of each source from [source.NAME]."""
    tables = config.get('source', {})
    if not isinstance(tables, dict):
        raise ValueError('expected [source.NAME] sections')
    for name, options in tables.items():
        if name not in SOURCES or not isinstance(options, dict):
            raise ValueError(f'invalid source: {name}')
    return dict(tables)


def _check_regexes(name: str, value: object) -> None:
    for regex in value if isinstance(value, list) else [value]:
        if not isinstance(regex, str) or not regex:
            raise ValueError(f'{name} must be a regular expression, or a list of them')
        try:
            re.compile(regex)
        except (re.error, OverflowError) as exc:
            raise ValueError(f'{name}: {exc}') from None


def split_options(name: str, options: dict) -> tuple[bool, int | None, dict]:
    """Return whether a source is automatic, the seconds between polls, and the settings of its importer."""
    settings = dict(options)
    enabled = settings.pop('enabled', True)
    if not isinstance(enabled, bool):
        raise ValueError(f'{name}.enabled must be boolean')
    interval = seconds(f'{name}.interval', settings.pop('interval')) if 'interval' in settings else None
    for key in _REPORTED.get(name, ()):
        settings.pop(key, None)
    return enabled, interval, settings


def inherited(config: dict) -> tuple[str, ...]:
    """Return the commit trailers which other versions of a commit, and its branch, inherit."""
    value = sources(config).get('git', {}).get('inherit', [])
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise ValueError('git.inherit must be a list of trailers, such as sponsored-by')
    return tuple(sorted({item.lower() for item in value}))


def check_source(name: str, options: dict) -> None:
    _, _, settings = split_options(name, options)
    inherited({'source': {name: options}})
    for key in SHOWN_TITLES:
        _check_regexes(f'{name}.{key}', options.get(key, []))
    try:
        SOURCES[name](**settings)
    except TypeError:
        raise ValueError(f'invalid settings for {name}') from None


def _update(text: str, name: str, changes: dict, *, create: bool) -> str:
    config = tomllib.loads(text)
    table = 'source', name
    options = sources(config).get(name)
    if options is None:
        if not create:
            raise ValueError(f'no profile for {name}; create one with worklog config {name} KEY=VALUE')
        text = add_table(text, table)
        options = {}
        changes = {'enabled': False, **changes}
    if create:
        check_source(name, options | changes)
    return update_table(text, table, changes)


Table = tuple[str, ...]


def edit_tables(target: Path, changes: list[tuple[Table, dict | None, dict | None]], validate: Callable[[dict], object]) -> None:
    """Replace whole tables of a file at once, given their new and current content, or None for no table."""
    def update(text: str) -> str:
        for table, value, previous in changes:
            current: object = tomllib.loads(text)
            for part in table:
                current = current.get(part) if isinstance(current, dict) else None
            if current != previous:
                raise ValueError(f'[{".".join(table)}] has changed; reload before saving')
            if value is None:
                text = remove_table(text, table) if current is not None else text
                continue
            if current is None:
                text = add_table(text, table)
            keys = flatten(value)
            text = update_table(text, table, dict.fromkeys(flatten(current or {}).keys() - keys.keys()) | keys)
        validate(tomllib.loads(text))
        return text

    _edit_file(target, update)


def set_enabled(name: str, active: bool) -> None:
    _save(name, {'enabled': active}, create=False)


def configure(name: str, assignments: list[str]) -> None:
    changes = {}
    for assignment in assignments:
        key, sep, value = assignment.partition('=')
        if not sep or not value or key in changes:
            raise ValueError('expected distinct KEY=VALUE assignments')
        if key == 'enabled':
            if value not in ('true', 'false'):
                raise ValueError('enabled must be true or false')
            value = value == 'true'
        elif key == 'path' and name == 'claude' and ',' in value:
            value = [str(Path(part.strip()).expanduser().absolute()) for part in value.split(',') if part.strip()]
        elif key == 'path':
            value = str(Path(value).expanduser().absolute())
        elif key == 'instance':
            if ',' in value:
                raise ValueError(f'{name} supports only one instance; use instance=URL')
            value = value.strip()
        elif key in ('port', 'backfill_days'):
            value = int(value)
        elif key in ('identities', 'trailers', 'inherit'):
            value = [part.strip() for part in value.split(',')]
            if not all(value):
                raise ValueError(f'expected {key}=VALUE[,VALUE...]')
        elif key not in ('username', 'interval', 'match', 'ignore', *SHOWN_TITLES):
            raise ValueError(f'unsupported setting for {name}; use worklog auth for API tokens')
        changes[key] = value
    _save(name, changes, create=True)


def _save(name: str, changes: dict, *, create: bool) -> None:
    if name not in SOURCES:
        raise ValueError(f'unknown importer: {name}')
    _edit_file(config_path(), lambda text: _update(text, name, changes, create=create))


def read_config(target: Path) -> str:
    try:
        return target.read_bytes().decode('utf-8')
    except FileNotFoundError:
        return ''


def _edit_file(target: Path, update: Callable[[str], str]) -> None:
    target = target.resolve()
    check_writable(target)
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory = os.open(target.parent, os.O_DIRECTORY | os.O_RDONLY)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX)
        original = read_config(target)
        try:
            updated = update(original)
        except LayoutError as exc:
            raise ValueError(f'edit {exc} manually in {target.name}') from None
        if updated == original:
            return
        replace_file(target, updated.encode())
    finally:
        os.close(directory)


def load_config() -> dict:
    config = tomllib.loads(read_config(config_path()))
    if 'project' in config:
        raise ValueError('move each [project.NAME] section of config.toml to a [NAME] section in tasks.toml')
    return config


def load_tasks() -> dict:
    try:
        return tomllib.loads(read_config(tasks_path()))
    except ValueError as exc:
        raise ValueError(f'tasks.toml: {exc}') from None


def _load_sections() -> dict:
    config = load_config()
    if config.keys() - {'source', 'report', 'exclude'}:
        raise ValueError('expected [source.NAME], [report] or [exclude] sections')
    return config


def load_profiles() -> dict[str, dict]:
    return sources(_load_sections())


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
        sections = _load_sections()
        config = cls(data_path(), socket.gethostname(), {})
        for name, options in sources(sections).items():
            enabled, interval, config.options[name] = split_options(name, options)
            if not enabled:
                config.disabled.add(name)
            if interval is not None:
                config.intervals[name] = interval
        return config

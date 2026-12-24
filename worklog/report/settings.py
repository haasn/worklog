"""Reporting policy in config.toml, separate from synced reporting records."""

from pathlib import Path
from zoneinfo import TZPATH, ZoneInfo, ZoneInfoNotFoundError

from ..config import FORGES, SOURCES, Table, check_source, config_path, edit_tables, seconds, sources, tasks_path
from ..credentials import tokens_for
from .patterns import parse_exclude, parse_tasks


def _timezone(value: object) -> str:
    if (not isinstance(value, str) or value in ('localtime', 'posixrules')
            or value.startswith(('posix/', 'right/'))):
        raise ValueError('report.timezone must be an IANA timezone')
    try:
        ZoneInfo(value)
    except (ValueError, ZoneInfoNotFoundError, OSError):
        raise ValueError('report.timezone must be an IANA timezone') from None
    return value


def _local_timezone() -> str:
    try:
        zone = Path('/etc/localtime').resolve(strict=True)
    except (OSError, RuntimeError):
        return 'UTC'
    for path in map(Path, TZPATH):
        if zone.is_relative_to(path):
            try:
                return _timezone(zone.relative_to(path).as_posix())
            except ValueError:
                break
    return 'UTC'


def validate_policy(policy: dict) -> dict:
    if not isinstance(policy, dict) or policy.keys() - {'timezone', 'inactivity_grace', 'lead_in', 'rounding', 'block'}:
        raise ValueError('expected timezone, inactivity_grace, lead_in, rounding and block in [report]')
    result = {'inactivity_grace': '10m', 'lead_in': '0m', 'rounding': '15m', 'block': '5m', **policy}
    result['timezone'] = _timezone(result['timezone']) if 'timezone' in result else _local_timezone()
    for key in ('inactivity_grace', 'lead_in', 'rounding', 'block'):
        if result[key] != '0m' or key not in ('lead_in', 'rounding'):
            seconds(f'report.{key}', result[key])
    # Shorter blocks would only make reports slow.
    if seconds('report.block', result['block']) < 60:
        raise ValueError('report.block must be at least 1m')
    return result


def describe(config: dict) -> dict:
    """Return the raw tables of the config."""
    profiles = sources(config)
    rows = []
    for name in sorted(SOURCES):
        row = {'name': name, 'value': profiles.get(name)}
        if name in FORGES:
            try:
                row['token'] = bool(tokens_for(name))
            except ValueError:
                row['token'] = None
        rows.append(row)
    return {'report': config.get('report'), 'exclude': config.get('exclude'), 'sources': rows}


def check_table(config: dict, table: Table) -> None:
    """Validate one table of an edited config."""
    if table == ('report',):
        validate_policy(config.get('report', {}))
    elif len(table) == 2 and table[0] == 'source':
        if table[1] in (profiles := sources(config)):
            check_source(table[1], profiles[table[1]])
    elif table == ('exclude',):
        parse_exclude(config)
    else:
        raise ValueError('expected the report, a source or exclusions')


def save_tables(changes: list[tuple[Table, dict | None, dict | None]]) -> None:
    """Replace tables, given their new and current content, or None for no table."""
    def validate(config: dict) -> None:
        for table, _, _ in changes:
            check_table(config, table)

    edit_tables(config_path(), changes, validate)


def save_tasks(changes: list[tuple[str, dict | None, dict | None]]) -> None:
    """Replace tasks, given their ID and their new and current table, or None for no task."""
    edit_tables(tasks_path(), [((task,), value, expected) for task, value, expected in changes], parse_tasks)

"""Reporting policy in config.toml, separate from synced reporting records."""

import re
import tomllib
from datetime import timedelta
from pathlib import Path
from zoneinfo import TZPATH, ZoneInfo, ZoneInfoNotFoundError

from ..config import SOURCES, Table, _read_config, check_source, config_path, edit_tables, source_table, sources
from ..credentials import AUTH_SOURCES, tokens_for
from .patterns import parse_exclude, parse_projects


def duration(value: str) -> timedelta:
    match = re.fullmatch(r'([0-9]+)([smhd])', value)
    if not match:
        raise ValueError(f'invalid report duration: {value!r}')
    try:
        return timedelta(seconds=int(match[1]) * {'s': 1, 'm': 60, 'h': 3600, 'd': 86400}[match[2]])
    except OverflowError:
        raise ValueError(f'report duration is too large: {value!r}') from None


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
    if not isinstance(policy, dict) or policy.keys() - {'timezone', 'inactivity_grace', 'rounding', 'block'}:
        raise ValueError('expected timezone, inactivity_grace, rounding and block in [report]')
    result = {'inactivity_grace': '10m', 'rounding': '15m', 'block': '5m', **policy}
    result['timezone'] = _timezone(result['timezone']) if 'timezone' in result else _local_timezone()
    for key in ('inactivity_grace', 'rounding', 'block'):
        value = result[key]
        if key == 'rounding' and value == '0m':
            continue
        if not isinstance(value, str) or re.fullmatch(r'[1-9][0-9]*[smhd]', value) is None:
            raise ValueError(f'report.{key} must be a positive whole number followed by s, m, h, or d'
                             + (' or 0m' if key == 'rounding' else ''))
    # Shorter blocks would only make reports slow.
    if duration(result['block']) < timedelta(minutes=1):
        raise ValueError('report.block must be at least 1m')
    return result


def load_config() -> dict:
    return tomllib.loads(_read_config(config_path()))


def load_policy() -> dict:
    return validate_policy(load_config().get('report', {}))


def describe(config: dict) -> dict:
    """Return the raw tables of the config, along with where to save them."""
    profiles = sources(config)
    rows = []
    for name in sorted(SOURCES):
        row = {'name': name, 'table': source_table(config, name), 'value': profiles.get(name)}
        if name in AUTH_SOURCES:
            try:
                row['token'] = bool(tokens_for(name)) or 'token_files' in profiles.get(name, {})
            except ValueError:
                row['token'] = None
        rows.append(row)
    return {'report': config.get('report'), 'exclude': config.get('exclude'), 'sources': rows}


def check_table(config: dict, table: Table) -> None:
    """Validate one table of an edited config."""
    if table == ('report',):
        policy = validate_policy(config.get('report', {}))
        duration(policy['inactivity_grace'])
        duration(policy['rounding'])
    elif len(table) == 2 and table[0] in ('source', 'importers'):
        if table[1] in (profiles := sources(config)):
            check_source(table[1], profiles[table[1]])
    elif len(table) == 2 and table[0] == 'project':
        parse_projects(config)
    elif table == ('exclude',):
        parse_exclude(config)
    else:
        raise ValueError('expected the report, a source, a project or exclusions')


def save_tables(changes: list[tuple[Table, dict | None, dict | None]]) -> None:
    """Replace tables, given their new and current content, or None for no table."""
    def validate(config: dict) -> None:
        for table, _, _ in changes:
            check_table(config, table)

    edit_tables(changes, validate)

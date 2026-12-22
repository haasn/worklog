"""Reporting policy in config.toml, separate from synced reporting records."""

import re
import tomllib
from datetime import timedelta
from pathlib import Path
from zoneinfo import TZPATH, ZoneInfo, ZoneInfoNotFoundError

from ..config import _edit_config, _read_config, _update_table, config_path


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
    if not isinstance(policy, dict) or policy.keys() - {'timezone', 'inactivity_grace', 'rounding'}:
        raise ValueError('expected timezone, inactivity_grace and rounding in [report]')
    result = {'inactivity_grace': '10m', 'rounding': '15m', **policy}
    result['timezone'] = _timezone(result['timezone']) if 'timezone' in result else _local_timezone()
    for key in ('inactivity_grace', 'rounding'):
        value = result[key]
        if key == 'rounding' and value == '0m':
            continue
        if not isinstance(value, str) or re.fullmatch(r'[1-9][0-9]*[smhd]', value) is None:
            raise ValueError(f'report.{key} must be a positive whole number followed by s, m, h, or d'
                             + (' or 0m' if key == 'rounding' else ''))
    return result


def load_policy() -> dict:
    return validate_policy(tomllib.loads(_read_config(config_path())).get('report', {}))


def save_policy(policy: dict, expected: dict) -> dict:
    policy = validate_policy(policy)
    expected = validate_policy(expected)

    def update(text: str) -> str:
        config = tomllib.loads(text)
        if validate_policy(config.get('report', {})) != expected:
            raise ValueError('report policy has changed; reload settings before saving')
        if 'report' not in config:
            text += ('\n\n' if text else '') + '[report]\n'
        return _update_table(text, ('report',), config, config.setdefault('report', {}), policy)

    _edit_config(update)
    return policy

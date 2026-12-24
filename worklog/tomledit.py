"""Edit tables of a TOML file while keeping its comments and layout."""

import json
import re
import tomllib


class LayoutError(ValueError):
    """A table which cannot be edited safely."""


def add_table(text: str, table: tuple[str, ...]) -> str:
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


def update_table(text: str, table: tuple[str, ...], changes: dict) -> str:
    """Set keys of an existing table, or remove those set to None. Keys can be dotted."""
    # Edit only simple table assignments. Reparse before saving so unusual TOML
    # layouts cannot accidentally change another option or importer.
    expected = tomllib.loads(text)
    options = expected
    for part in table:
        options = options[part]
    current = flatten(options)
    lines = text.splitlines(keepends=True)
    problem = LayoutError(f'[{".".join(table)}]')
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
    if prune(tomllib.loads(result), len(table)) != prune(expected, len(table)):
        raise problem
    return result


def prune(config: dict, depth: int) -> dict:
    """Drop the empty tables left by removing their last dotted key, below those with a header."""
    tables = {key: prune(value, depth - 1) if isinstance(value, dict) else value for key, value in config.items()}
    return {key: value for key, value in tables.items() if value != {} or depth > 0}


def remove_table(text: str, table: tuple[str, ...]) -> str:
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
        raise LayoutError(f'[{".".join(table)}]')
    return result

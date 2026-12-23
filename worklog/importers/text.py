"""Mask likely credentials in free text before it reaches the synced journal."""

import re

_LIMIT = 4096
_NAME = r'[\w-]*(?:token|secret|passw(?:or)?d|passphrase|api[_-]?key|access[_-]?key|private[_-]?key)'
_VALUE = r"""(?:"(?:[^"\\]|\\.)*"?|'[^']*'?|[^\s"']+)"""
_SECRETS = [re.compile(pattern, re.IGNORECASE) for pattern in (
    rf'(\b{_NAME}["\']?\s*[=:]\s*){_VALUE}',
    rf'((?:^|\s)--?{_NAME}\s+)(?!-){_VALUE}',
    rf'(\bset\s+(?:-\S+\s+)*{_NAME}\s+)(?!-){_VALUE}',
    r'(\bauthorization\s*[:=]\s*(?:(?:basic|bearer|token)\s+)?)[^\s"\']+',
    r'(\w://[^\s/:@]*:)[^\s/@]+(?=@)',
    r'()\b(?:gh[a-z]_|github_pat_|glpat-|sk-|xox[a-z]-)[\w-]{16,}',
    r'()\bAKIA[0-9A-Z]{16}\b',
    r'()-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)',
)]


def redact(text: str) -> str:
    """Best effort: a secret in an unusual place is not recognized."""
    text = text[:2 * _LIMIT]
    for pattern in _SECRETS:
        text = pattern.sub(r'\1***', text)
    return text[:_LIMIT]


def pattern(name: str, value: object) -> re.Pattern[str]:
    values = value if isinstance(value, list) else [value]
    if not values or not all(isinstance(item, str) and item for item in values):
        raise ValueError(f'{name} must be a regular expression, or a list of them')
    try:
        return re.compile('|'.join(f'(?:{item})' for item in values), re.IGNORECASE)
    except (re.error, OverflowError) as exc:
        raise ValueError(f'{name}: {exc}') from None

"""Manage local API tokens in a separate, owner-only TOML file."""

import fcntl
import json
import os
import tomllib
import warnings
from getpass import GetPassWarning, getpass
from pathlib import Path

from .config import SOURCES, config_path
from .importers.forge import PublicForge, token_text
from .private import read_private, write_private


AUTH_SOURCES = {name: source for name, source in SOURCES.items()
                if issubclass(source, PublicForge) and source.auth_scheme}


def _secrets(path: Path) -> dict[str, dict[str, str]]:
    try:
        raw = read_private(path, 1024 * 1024)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        raise ValueError('secrets.toml must be a readable regular file owned by you with mode 0600') from None
    try:
        data = tomllib.loads(raw.decode('utf-8'))
        tokens = data.get('tokens', {})
        if data.keys() - {'tokens'} or not isinstance(tokens, dict):
            raise ValueError
        for name, instances in tokens.items():
            if name not in AUTH_SOURCES or not isinstance(instances, dict):
                raise ValueError
            for value in instances.values():
                if not isinstance(value, str) or token_text(value.encode('ascii') + b'\n') != value:
                    raise ValueError
    except ValueError:
        raise ValueError('invalid secrets.toml; expected [tokens.SOURCE] with instance-to-token entries') from None
    return tokens


def tokens_for(name: str) -> dict[str, str]:
    return _secrets(config_path().with_name('secrets.toml')).get(name, {})


def _prompt(name: str, instance: str) -> str:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', GetPassWarning)
            value = getpass(f'Paste API token for {name} ({instance}; allows private activity): ')
    except GetPassWarning:
        raise ValueError('auth requires a terminal for hidden input; use --token-file instead') from None
    except (EOFError, KeyboardInterrupt):
        raise ValueError('auth cancelled') from None
    if not value.isascii():
        raise ValueError('expected an ASCII API token')
    return token_text(value.encode('ascii') + b'\n')


def _config_text(path: Path) -> str:
    try:
        return path.read_text(encoding='utf-8')
    except FileNotFoundError:
        return ''


def configure_token(name: str, instance: str | None, token_file: str | None) -> str:
    config = config_path()
    original = _config_text(config)
    options = dict(tomllib.loads(original).get('importers', {}).get(name, {}))
    options.pop('enabled', None)
    if 'username' not in options:
        raise ValueError(f'set username and any custom instances in [importers.{name}] first')
    forge = AUTH_SOURCES[name](**options)
    if instance is None:
        if len(forge.instances) != 1:
            raise ValueError(f'specify an instance: {", ".join(forge.instances)}')
        origin, url = next(iter(forge.instances.items()))
    else:
        origin, url = forge.instance(instance)
        if forge.instances.get(origin) != url:
            raise ValueError(f'instance is not configured for {name}')
    if not url.startswith('https://'):
        raise ValueError('authentication requires an HTTPS instance')

    if token_file is None:
        token = _prompt(name, origin)
    else:
        try:
            token = forge.read_token(Path(token_file).expanduser())
        except RuntimeError as err:
            raise ValueError(str(err)) from None

    secret_file = config.with_name('secrets.toml')
    directory = os.open(config.parent, os.O_DIRECTORY | os.O_RDONLY)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX)
        if _config_text(config) != original:
            raise ValueError('configuration changed; run auth again')
        tokens = _secrets(secret_file)
        entries = tokens.setdefault(name, {})
        for key in list(entries):
            if forge.instance(key)[1] == url:
                del entries[key]
        entries[origin] = token
        sections = [f'[tokens.{source}]\n' + ''.join(
            f'{json.dumps(key)} = {json.dumps(value)}\n' for key, value in sorted(values.items()))
            for source, values in sorted(tokens.items())]
        write_private(secret_file, '\n'.join(sections).encode('ascii'))
    finally:
        os.close(directory)
    return origin

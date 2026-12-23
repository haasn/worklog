"""Read locally stored credentials."""

import os
import stat
from pathlib import Path


def read_private(path: Path, limit: int) -> bytes:
    with open(path, 'rb', opener=lambda name, flags: os.open(
            name, flags | os.O_NOFOLLOW | os.O_NONBLOCK)) as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise PermissionError('credential file must be regular, owned by you and not accessible to other users')
        result = stream.read(limit + 1)
    if len(result) > limit:
        raise ValueError('credential file exceeds size limit')
    return result

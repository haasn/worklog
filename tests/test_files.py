import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from worklog import files


class WritableTest(unittest.TestCase):
    def test_worktrees_only_write_where_allowed(self):
        base = Path(self.enterContext(TemporaryDirectory()))
        (base / 'copy').mkdir()
        (base / 'real').mkdir()
        (base / 'copy/link').symlink_to(base / 'real')
        for worktree, allowed, path, refused in ((True, 'copy', 'copy/new/file', False), (True, 'copy', 'real/file', True),
                                                 (True, 'copy', 'copy/link/file', True), (True, None, 'copy/file', True),
                                                 (False, None, 'real/file', False)):
            with (self.subTest(worktree=worktree, allowed=allowed, path=path),
                  patch.object(files, '_in_worktree', lambda: worktree),
                  patch.dict(os.environ, WORKLOG_WRITABLE=str(base / allowed) if allowed else '')):
                if refused:
                    self.assertRaises(ValueError, files.check_writable, base / path)
                else:
                    files.check_writable(base / path)

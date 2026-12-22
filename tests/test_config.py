import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from worklog.config import Config, config_path, configure, set_enabled


class ConfigTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.dict(os.environ, XDG_CONFIG_HOME=tmp.name))
        self.file = config_path()
        self.file.parent.mkdir()

    def test_edit_preserves_comments_and_other_importers(self):
        self.file.write_text("[importers.pi]\npath = 'old#path' # keep\n[importers.claude]")
        path = 'example #1 "sessions"'
        set_enabled('pi', False)
        config = Config.load()
        self.assertEqual(config.enabled, {'claude': {}})
        self.assertEqual(config.options['pi'], {'path': 'old#path'})
        configure('pi', [f'path={path}'])
        set_enabled('pi', True)
        self.assertIn('# keep', self.file.read_text())
        self.assertEqual(Config.load().enabled['pi'], {'path': str(Path(path).absolute())})
        set_enabled('claude', False)
        self.assertNotIn('claude', Config.load().enabled)

    def test_configure_manual_profile_and_validate_before_saving(self):
        configure('gitlab', ['username=alice', 'instances=one.example,two.example'])
        self.assertNotIn('gitlab', Config.load().enabled)
        configure('gitlab', ['instances=three.example', 'backfill_days=60'])
        self.assertEqual(Config.load().options['gitlab'], {
            'username': 'alice', 'instances': ['three.example'], 'backfill_days': 60})
        before = self.file.read_bytes()
        for invalid in ('backfill_days=-1', 'path=wrong', 'token=wrong', 'enabled=maybe'):
            with self.assertRaises(ValueError):
                configure('gitlab', ['username=bob', invalid])
            self.assertEqual(self.file.read_bytes(), before)

    def test_reject_unsupported_edits_without_overwriting(self):
        for original in ('importers.pi.enabled = true', 'importers = { pi = {} }', '[invalid'):
            with self.subTest(original=original):
                self.file.write_text(original)
                with self.assertRaises(ValueError):
                    set_enabled('pi', False)
                self.assertEqual(self.file.read_text(), original)

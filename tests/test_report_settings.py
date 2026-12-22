import os
import tempfile
import unittest
from unittest.mock import patch

from worklog.config import Config, config_path, configure
from worklog.report.settings import load_policy, save_policy, validate_policy


class ReportSettingsTest(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, XDG_CONFIG_HOME=tmp))
        self.path = config_path()
        self.path.parent.mkdir()

    def test_save_policy_preserves_importer_edits_comments_and_credentials(self):
        self.path.write_text("# config\n[importers.pi]\nenabled = false # manual\n\n"
                             "[report] # local\ntimezone = 'UTC' # reporting timezone\n")
        secrets = self.path.with_name('secrets.toml')
        secrets.write_text('# synthetic credentials\n')
        before = load_policy()
        self.assertEqual(before, {'timezone': 'UTC', 'inactivity_grace': '10m', 'rounding': '15m'})
        configure('pi', ['enabled=true'])
        saved = save_policy(dict(before, timezone='Europe/Berlin', rounding='0m'), before)
        self.assertEqual(load_policy(), saved)
        self.assertIn('[importers.pi]\nenabled = true # manual', self.path.read_text())
        self.assertIn('timezone = "Europe/Berlin" # reporting timezone', self.path.read_text())
        self.assertIn('[report] # local', self.path.read_text())
        self.assertEqual(Config.load().enabled, {'pi': {}})
        self.assertEqual(secrets.read_text(), '# synthetic credentials\n')

    def test_stale_policy_cannot_overwrite_newer_settings(self):
        before = load_policy()
        self.assertFalse(self.path.exists())
        saved = save_policy(dict(before, inactivity_grace='20m'), before)
        original = self.path.read_bytes()
        with self.assertRaisesRegex(ValueError, 'policy has changed'):
            save_policy(dict(before, rounding='0m'), before)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(load_policy(), saved)

    def test_invalid_policy_is_rejected(self):
        before = load_policy()
        for fields in ({'timezone': 'not/a/timezone'}, {'rounding': '0s'}, {'rounding': 15},
                       {'inactivity_grace': '0m'}, {'inactivity_grace': '1.5m'}, {'unknown': '1m'}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                save_policy(dict(before, **fields), before)
        self.assertFalse(self.path.exists())
        self.assertEqual(validate_policy({'timezone': 'UTC', 'rounding': '0m'}),
                         {'timezone': 'UTC', 'inactivity_grace': '10m', 'rounding': '0m'})

    def test_refuses_unsupported_report_layout_without_writing(self):
        original = 'report = { timezone = "UTC" }\n[importers.pi]\n'
        self.path.write_text(original)
        before = load_policy()
        with self.assertRaisesRegex(ValueError, r'edit \[report\] manually'):
            save_policy(dict(before, rounding='0m'), before)
        self.assertEqual(self.path.read_text(), original)

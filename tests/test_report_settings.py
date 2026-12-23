import os
import tempfile
import unittest
from unittest.mock import patch

from worklog.config import Config, config_path, configure, load_config
from worklog.report.settings import save_tables, validate_policy


def save_policy(**fields):
    before = load_config().get('report')
    save_tables([(('report',), {**(before or {}), **fields}, before)])


def load_policy():
    return validate_policy(load_config().get('report', {}))


class ReportSettingsTest(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, XDG_CONFIG_HOME=tmp))
        self.path = config_path()
        self.path.parent.mkdir()

    def test_save_policy_preserves_importer_edits_comments_and_credentials(self):
        self.path.write_text("# config\n[source.pi]\nenabled = false # manual\n\n"
                             "[report] # local\ntimezone = 'UTC' # reporting timezone\n")
        secrets = self.path.with_name('secrets.toml')
        secrets.write_text('# synthetic credentials\n')
        before = load_policy()
        self.assertEqual(before, {'timezone': 'UTC', 'inactivity_grace': '10m', 'rounding': '15m', 'block': '5m'})
        configure('pi', ['enabled=true'])
        save_policy(timezone='Europe/Berlin', rounding='0m')
        self.assertEqual(load_policy(), {'timezone': 'Europe/Berlin', 'inactivity_grace': '10m', 'rounding': '0m', 'block': '5m'})
        self.assertIn('[source.pi]\nenabled = true # manual', self.path.read_text())
        self.assertIn('timezone = "Europe/Berlin" # reporting timezone', self.path.read_text())
        self.assertIn('[report] # local', self.path.read_text())
        self.assertEqual(Config.load().enabled, {'pi': {}})
        self.assertEqual(secrets.read_text(), '# synthetic credentials\n')

    def test_invalid_policy_is_rejected(self):
        for fields in ({'timezone': 'not/a/timezone'}, {'rounding': '0s'}, {'rounding': 15},
                       {'inactivity_grace': '0m'}, {'inactivity_grace': '1.5m'}, {'block': '59s'}, {'unknown': '1m'}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                save_policy(**fields)
        self.assertFalse(self.path.exists())
        self.assertEqual(validate_policy({'timezone': 'UTC', 'rounding': '0m'}),
                         {'timezone': 'UTC', 'inactivity_grace': '10m', 'rounding': '0m', 'block': '5m'})

    def test_refuses_unsupported_report_layout_without_writing(self):
        original = 'report = { timezone = "UTC" }\n[source.pi]\n'
        self.path.write_text(original)
        with self.assertRaisesRegex(ValueError, r'edit \[report\] manually'):
            save_policy(rounding='0m')
        self.assertEqual(self.path.read_text(), original)

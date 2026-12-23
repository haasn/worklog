import io
import os
import tempfile
import tomllib
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

from worklog.cli import main
from worklog.config import Config, check_source, config_path, configure, edit_tables, set_enabled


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
        configure('gitlab', ['username=alice', 'instances=one.example'])
        self.assertNotIn('gitlab', Config.load().enabled)
        self.assertEqual(Config.load().options['gitlab']['instance'], 'one.example')
        configure('gitlab', ['instance=three.example', 'backfill_days=60'])
        self.assertEqual(Config.load().options['gitlab'], {
            'username': 'alice', 'instance': 'three.example', 'backfill_days': 60})
        before = self.file.read_bytes()
        for invalid in ('backfill_days=-1', 'path=wrong', 'token=wrong', 'enabled=maybe'):
            with self.assertRaises(ValueError):
                configure('gitlab', ['username=bob', invalid])
            self.assertEqual(self.file.read_bytes(), before)

    def test_source_settings_are_checked(self):
        for name, options in (('fish', {'path': 5}), ('git', {'path': ''}), ('activitywatch', {'port': '5600'}),
                              ('activitywatch', {'port': 0}), ('pi', {'port': 5600})):
            with self.subTest(name=name, options=options), self.assertRaises(ValueError):
                check_source(name, options)

    def test_shown_titles_are_not_passed_to_the_importer(self):
        configure('activitywatch', [r'window_title=\bGit'])
        self.assertEqual(Config.load().options, {'activitywatch': {}})
        with self.assertRaisesRegex(ValueError, 'activitywatch.window_id: '):
            configure('activitywatch', ['window_id=['])

    def test_interval_validation_and_separation(self):
        for value, seconds in [('5s', 5), ('2m', 120), ('12h', 43200), ('1d', 86400)]:
            configure('github', ['username=alice', f'interval={value}'])
            config = Config.load()
            self.assertEqual(config.intervals, {'github': seconds})
            self.assertEqual(config.options['github'], {'username': 'alice'})
        before = self.file.read_bytes()
        for value in ('0h', '-1h', '0.5h', '12', '1w'):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'github.interval'):
                configure('github', [f'interval={value}'])
            self.assertEqual(self.file.read_bytes(), before)
        self.file.write_text('[importers.github]\ninterval = 12\n')
        with self.assertRaisesRegex(ValueError, 'github.interval'):
            Config.load()

    def test_configure_instance_replaces_legacy_list(self):
        self.file.write_text('[importers.gitlab]\nusername = "alice"\n'
                             'instances = ["old.example", "new.example"] # keep\n')
        configure('gitlab', ['instance=new.example'])
        self.assertEqual(Config.load().enabled['gitlab'], {'username': 'alice', 'instance': 'new.example'})
        self.assertIn('# keep', self.file.read_text())

    def test_cli_rejects_multiple_instances_without_saving(self):
        for key in ('instance', 'instances'):
            with self.subTest(key=key), redirect_stderr(io.StringIO()) as errors:
                self.assertEqual(main(['config', 'gitlab', 'username=alice', f'{key}=one.example,two.example']), 1)
                self.assertIn('only one instance', errors.getvalue())
                self.assertFalse(self.file.exists())

    def test_source_section_replaces_importers(self):
        self.file.write_text('[importers.pi]\n[source.claude]\n')
        for name in ('pi', 'claude', 'zed'):
            configure(name, ['interval=2h'])
        self.assertEqual(self.file.read_text(), '[importers.pi]\ninterval = "2h"\n[source.claude]\ninterval = "2h"\n'
                                                '\n[source.zed]\nenabled = false\ninterval = "2h"\n')
        self.file.write_text('[importers.pi]\n[source.pi]\n')
        with self.assertRaisesRegex(ValueError, 'both'):
            Config.load()

    def test_reject_unsupported_edits_without_overwriting(self):
        for original in ('importers.pi.enabled = true', 'importers = { pi = {} }', '[invalid'):
            with self.subTest(original=original):
                self.file.write_text(original)
                with self.assertRaises(ValueError):
                    set_enabled('pi', False)
                self.assertEqual(self.file.read_text(), original)

    def test_edit_tables(self):
        def edit(*changes):
            edit_tables(list(changes), lambda config: None)
            return self.file.read_text()

        table = ('project', 'a')
        original = ('# top\n[project.a] # first\nname = "A" # keep\ngit . branch = \'^x[\\]"]\'\n'
                    'match = [\n  "]",\n  "b",\n]\nover = ["b"]\n\n# about b\n[project.b]\nname = "B"\n')
        self.file.write_text(original)
        before = {'name': 'A', 'git': {'branch': r'^x[\]"]'}, 'match': [']', 'b'], 'over': ['b']}
        after = {'name': 'New', 'git': {'branch': r'\bx', 'sponsored-by': 'y'}, 'match': [r'\d', "it's\\"], 'fish': {'args': 'z'}}
        text = edit((table, after, before))
        self.assertEqual(text, '# top\n[project.a] # first\ngit.sponsored-by = "y"\nfish.args = "z"\nname = "New" # keep\n'
                               'git . branch = \'\\bx\'\nmatch = [\'\\d\', "it\'s\\\\"]\n\n# about b\n[project.b]\nname = "B"\n')
        with self.assertRaisesRegex(ValueError, 'has changed'):
            edit((table, after, before))
        self.assertEqual(edit((table, None, after)), '# top\n# about b\n[project.b]\nname = "B"\n')
        self.assertEqual(edit((('project', 'b'), None, {'name': 'B'})), '# top\n# about b\n')
        self.assertEqual(edit((table, {'name': 'A'}, None)), '# top\n# about b\n\n[project.a]\nname = "A"\n')

    def test_edit_tables_refuses_unusual_layouts(self):
        for text in ('[project]\na.name = "A"\n', '[project.a]\nname = """A"""\n', '[project]\na = {name = "A"}\n',
                     '[project.a]\nname = "A"\n[project.a.git]\nbranch = "x"\n'):
            self.file.write_text(text)
            value = tomllib.loads(text)['project']['a']
            changed = {'name': 'B'} | ({'git': {'branch': 'y'}} if 'git' in value else {})
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, 'manually'):
                edit_tables([(('project', 'a'), changed, value)], lambda config: None)
            self.assertEqual(self.file.read_text(), text)

import io
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from worklog.cli import main
from worklog.config import config_path
from worklog.credentials import tokens_for
from worklog.importers.forgejo import Forgejo
from worklog.importers.github import GitHub


class AuthTest(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, XDG_CONFIG_HOME=temp, XDG_DATA_HOME=temp + '/data'))
        self.config = config_path()
        self.config.parent.mkdir()
        self.secrets = self.config.with_name('secrets.toml')

    def test_auth_stores_secrets_separately_and_import_uses_them(self):
        unused_token = self.config.parent / 'unused-legacy-token'
        settings = ('[importers.github]\nusername = "octocat" # keep\ninterval = "12h"\n'
                    f'token_files = {{ "github.com" = "{unused_token}" }}\n')
        self.config.write_text(settings)
        output = io.StringIO()
        with patch('worklog.credentials.getpass', return_value='fixture-secret'), redirect_stdout(output):
            self.assertEqual(main(['auth', 'github', '--json']), 0)
        self.assertNotIn('fixture-secret', output.getvalue())
        self.assertEqual(self.config.read_text(), settings)
        self.assertEqual(self.secrets.stat().st_mode & 0o777, 0o600)
        self.assertEqual(tokens_for('github'), {'github.com': 'fixture-secret'})

        with (patch.object(GitHub, 'request', side_effect=[({'login': 'octocat'}, {}), ([], {})]) as request,
              redirect_stdout(io.StringIO())):
            self.assertEqual(main(['import', 'github', '--dry-run']), 0)
        self.assertEqual(request.call_args.args[:3], ('https://api.github.com', 'users/octocat/events',
                                                      {'Authorization': 'Bearer fixture-secret'}))

    def test_copy_for_configured_instance_and_reject_open_permissions(self):
        self.config.write_text('[importers.forgejo]\nusername = "alice"\n'
                               'instances = ["forge.example.org"]\nenabled = false\n')
        token = Path(self.config.parent, 'existing-token')
        token.write_text('fixture\n')
        token.chmod(0o644)
        args = ['auth', 'forgejo', '--token-file', str(token)]
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(main(args), 1)
            self.assertFalse(self.secrets.exists())
            token.chmod(0o600)
            self.assertEqual(main(args), 0)
        self.assertEqual(tokens_for('forgejo'), {'forge.example.org': 'fixture'})
        self.assertIn('enabled = false', self.config.read_text())

    def test_saved_token_is_not_used_for_a_different_api_url(self):
        settings = '[importers.forgejo]\nusername = "alice"\ninstance = "{}"\n'
        self.config.write_text(settings.format('https://forge.example.org/one'))
        with patch('worklog.credentials.getpass', return_value='fixture'), redirect_stdout(io.StringIO()):
            self.assertEqual(main(['auth', 'forgejo']), 0)

        for url in ('https://forge.example.org/two', 'http://forge.example.org/one'):
            with self.subTest(url=url), redirect_stdout(io.StringIO()):
                self.config.write_text(settings.format(url))
                with patch.object(Forgejo, 'request', return_value=([], {})) as request:
                    self.assertEqual(main(['import', 'forgejo', '--dry-run']), 0)
                request.assert_called_once_with(f'{url}/api/v1', 'users/alice/activities/feeds', None,
                                                page=1, limit=50, **{'only-performed-by': 'true'})

    def test_auth_rejects_multiple_legacy_instances_before_prompting(self):
        self.config.write_text('[importers.forgejo]\nusername = "alice"\n'
                               'instances = ["one.example.org", "two.example.org"]\n')
        with redirect_stderr(io.StringIO()) as errors, patch('worklog.credentials.getpass') as prompt:
            self.assertEqual(main(['auth', 'forgejo']), 1)
        self.assertIn('must contain exactly one', errors.getvalue())
        prompt.assert_not_called()
        self.assertFalse(self.secrets.exists())

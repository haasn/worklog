import unittest

from worklog.importers.text import redact


class RedactTest(unittest.TestCase):
    def test_masks_credentials_only(self):
        for text, expected in (
                ('GITHUB_TOKEN=hunter2 make', 'GITHUB_TOKEN=*** make'),
                ('set -gx API_KEY "hunter 2"; ls', 'set -gx API_KEY ***; ls'),
                ('tool --password hunter2 file', 'tool --password *** file'),
                ("curl -H 'Authorization: Bearer hunter2' x", "curl -H 'Authorization: Bearer ***' x"),
                ('git clone https://me:hunter2@host/repo', 'git clone https://me:***@host/repo'),
                ('echo ghp_0123456789abcdefghij', 'echo ***'),
                ('git commit -m "swscale: fix token parsing"', 'git commit -m "swscale: fix token parsing"'),
                ('cd ~/dev/FFmpeg', 'cd ~/dev/FFmpeg'),
                ('rsync a host:b', 'rsync a host:b')):
            with self.subTest(text=text):
                self.assertEqual(redact(text), expected)

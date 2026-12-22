import unittest
from threading import Event
from unittest.mock import patch

from worklog.cli import main


class GuiLauncherTest(unittest.TestCase):
    def test_gui_opens_browser_by_default_and_closes_on_interrupt(self):
        url = 'http://127.0.0.1:41234'
        opened = Event()

        def interrupt():
            self.assertTrue(opened.wait(5))
            raise KeyboardInterrupt

        with (patch('worklog.gui.server.GuiServer') as server_type,
              patch('worklog.gui.server.webbrowser.open', side_effect=lambda url: opened.set()) as browser,
              patch('builtins.print') as output):
            server = server_type.return_value.__enter__.return_value
            server.url = url
            server.serve_forever.side_effect = interrupt
            self.assertEqual(main(['gui']), 0)
        server_type.assert_called_once_with(0)
        output.assert_called_once_with(url, flush=True)
        browser.assert_called_once_with(url)
        self.assertIs(server_type.return_value.__exit__.call_args.args[0], KeyboardInterrupt)

    def test_gui_honors_port_and_no_browser(self):
        with (patch('worklog.gui.server.GuiServer') as server_type,
              patch('worklog.gui.server.webbrowser.open') as browser,
              patch('builtins.print')):
            self.assertEqual(main(['gui', '--port', '41234', '--no-browser']), 0)
        server_type.assert_called_once_with(41234)
        browser.assert_not_called()

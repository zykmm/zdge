"""Release/onboarding regressions. No administrator rights or system changes."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import ui_server


class Onboarding(unittest.TestCase):
    def test_install_requires_desktop_binary(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(ui_server, 'ROOT', Path(folder)), mock.patch.object(ui_server, '_runas') as elevate:
            with self.assertRaisesRegex(RuntimeError, 'ZDGE.exe'):
                ui_server.gm_install()
            elevate.assert_not_called()

    def test_cancelled_permission_is_reported(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(ui_server, 'ROOT', Path(folder)), mock.patch.object(ui_server, '_runas', return_value=False):
            (Path(folder) / 'ZDGE.exe').touch()
            with self.assertRaisesRegex(RuntimeError, 'Permission'):
                ui_server.gm_install()

    def test_install_requests_only_engine_registration(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(ui_server, 'ROOT', Path(folder)), mock.patch.object(ui_server, '_runas', return_value=True) as elevate:
            (Path(folder) / 'ZDGE.exe').touch()
            self.assertEqual(ui_server.gm_install(), {'requested': True})
            elevate.assert_called_once_with(['install'])

    def test_resume_creates_data_directory_on_fresh_install(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(ui_server, 'DATA', Path(folder) / 'new'), mock.patch.object(ui_server.time, 'sleep'), mock.patch.object(ui_server, 'gm_status', return_value={}):
            ui_server._flag('unfreeze.flag')
            self.assertEqual((Path(folder) / 'new/unfreeze.flag').read_text(), '1')

    def test_release_defaults_are_not_personal_configuration(self):
        cfg = json.loads(Path('config.default.json').read_text(encoding='utf-8-sig'))
        self.assertEqual(cfg['targets'], [])
        self.assertEqual(cfg['suspend'], [])
        self.assertEqual(cfg['touch_game'], [])
        self.assertFalse(cfg['aggressive_services'])

    def test_retired_account_endpoints_are_absent(self):
        self.assertNotIn('auth_restore', ui_server.COMMANDS)
        self.assertNotIn('license', ui_server.COMMANDS)


if __name__ == '__main__':
    unittest.main()

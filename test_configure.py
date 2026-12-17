from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import configure


class FirstRunTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name in ("gammu.conf", "telegram.conf"):
            shutil.copyfile(Path(__file__).with_name(name + ".example"), self.root / name)
        self.stock = self.root / "stock.conf"
        self.stock.write_text("[gammu]\nport=/dev/tty\nconnection=at115200\n"
                              "[smsd]\nPIN=1234\nService=files\nRunOnReceive=old-hook\n")

    def test_import_only_modem_settings_and_prompt_once(self):
        with patch("configure.ask", side_effect=["1:test", "-123"]) as ask:
            configure.configure(self.root, self.stock)
            self.stock.unlink()
            configure.configure(self.root, self.stock)
        self.assertEqual(ask.call_count, 2)
        ask.assert_any_call("Telegram bot token", secret=True)
        modem = configure.read_ini(self.root / "gammu.conf")
        self.assertEqual(modem["gammu"]["device"], "/dev/tty")
        self.assertEqual(modem["gammu"]["connection"], "at115200")
        self.assertEqual(modem["smsd"]["pin"], "1234")
        self.assertEqual(modem["smsd"]["service"], "sql")
        self.assertNotIn("RunOnReceive", modem["smsd"])

    def test_no_terminal_fails_without_saving_partial_configuration(self):
        before = (self.root / "gammu.conf").read_bytes()
        with patch("sys.stdin.isatty", return_value=False), self.assertRaisesRegex(SystemExit, "preconfigure"):
            configure.configure(self.root, self.stock)
        self.assertEqual((self.root / "gammu.conf").read_bytes(), before)

import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import relay


class RelayTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "inbox.db"
        schema = Path(os.environ.get("GAMMU_SCHEMA", "/usr/share/doc/gammu-smsd/examples/sqlite.sql"))
        if not schema.is_file():
            schema = schema.with_suffix(".sql.gz")
        relay.initialize(self.path, schema)
        self.db = relay.connect(self.path)
        self.addCleanup(self.db.close)

    def enqueue(self, text):
        with self.db:
            self.db.execute("INSERT INTO inbox(Text, UDH, RecipientID, TextDecoded) "
                            "VALUES ('', '', 'pi-relay', ?)", (text,))

    def test_outage_and_restart_mid_message(self):
        body = "a" + "\U0001f600" * 2800 + "\nend"
        self.enqueue(body)
        self.enqueue("next SMS")
        self.assertRaises(relay.DeliveryError, relay.deliver_one, self.db,
                          Mock(side_effect=relay.DeliveryError("offline")))
        sent = []
        relay.deliver_one(self.db, sent.append)
        self.db.close()
        db = relay.connect(self.path)
        self.addCleanup(db.close)
        while relay.deliver_one(db, sent.append):
            pass
        self.assertEqual(len(sent), 3)
        self.assertTrue(all(len(s.encode("utf-16-le")) <= 8192 for s in sent))
        parts = [s.split("\n\n", 1)[1] for s in sent]
        self.assertEqual("".join(parts[:-1]), body)
        self.assertEqual(parts[-1], "next SMS")
        self.assertEqual(db.execute("SELECT COUNT(*) FROM relay_progress").fetchone()[0], 0)

    def test_http_ack_or_retry(self):
        with patch("relay.http.client.HTTPSConnection") as https:
            response = https.return_value.getresponse.return_value
            response.status = 429
            response.read.return_value = b'{"ok":false,"parameters":{"retry_after":430}}'
            with self.assertRaises(relay.DeliveryError) as err:
                relay.post("test", "1", "hi")
            self.assertEqual(err.exception.retry_after, 430)
            response.status = 200
            for raw in [b"{}", b"not-json", b'{"ok":false}']:
                response.read.return_value = raw
                with self.assertRaises(relay.DeliveryError):
                    relay.post("test", "1", "hi")
            response.read.return_value = b'{"ok":true,"result":{"message_id":1}}'
            relay.post("test", "1", "hi")

    def test_idle_heartbeat_then_frozen_receiver(self):
        child = Mock()
        child.wait.side_effect = subprocess.TimeoutExpired("dummy", 1)
        db = Mock()
        db.execute.return_value.fetchone.side_effect = [(None,), ("A",), ("B",), ("B",), ("B",)]
        times = iter([0, 60, 120, 300, 540, 600])
        ready = Mock()
        with self.assertRaisesRegex(SystemExit, "No Gammu heartbeat"):
            relay.supervise(db, child, None, clock=times.__next__, ready=ready)
        ready.assert_called_once_with()
        self.assertEqual(child.wait.call_count, 5)
        child.wait.side_effect = None
        child.wait.return_value = 1
        with self.assertRaisesRegex(SystemExit, "Gammu exited"):
            relay.supervise(db, child, None)

    def test_stale_heartbeat_is_not_startup_readiness(self):
        child, db, ready = Mock(), Mock(), Mock()
        child.wait.side_effect = subprocess.TimeoutExpired("dummy", 1)
        db.execute.return_value.fetchone.return_value = ("old",)
        with self.assertRaisesRegex(SystemExit, "No Gammu heartbeat"):
            relay.supervise(db, child, "old", clock=iter([0, 60, 300]).__next__, ready=ready)
        ready.assert_not_called()

    def test_packaged_gammu_receives_from_dummy_phone(self):
        """Real Gammu and SQLite driver; no serial device, internet or credentials."""
        phone = self.root / "phone"
        inbox = phone / "sms/1"
        inbox.mkdir(parents=True)
        (inbox / "1").write_text(
            '[SMSBackup000]\nSMSC = "+100"\nNumber = "+101"\nSent = 20260101T120000\n'
            'PDU = Deliver\nState = UnRead\nText00 = 00700069006E0067\n'
            'Coding = Default\nFolder = 1\nLength = 4\nClass = -1\n')
        config = self.root / "test.conf"
        template = Path(__file__).with_name("gammu.conf.example").read_text()
        config.write_text(template.replace("/dev/serial/by-id/REPLACE_WITH_MODEM_PORT", str(phone))
                          .replace("connection = at", "model = dummy\nconnection = none")
                          .replace("/var/lib/pi-sms-relay", str(self.root))
                          .replace("StatusFrequency = 60", "StatusFrequency = 1\nCommTimeout = 1"))
        program = os.environ.get("GAMMU_SMSD", "/usr/bin/gammu-smsd")
        if "GAMMU_DRIVERS" in os.environ:
            with config.open("a") as f:
                f.write(f"\nDriversPath = {os.environ['GAMMU_DRIVERS']}\n")
        with (self.root / "gammu.log").open("w+") as log:
            proc = subprocess.Popen([program, "-c", str(config)], stdout=log, stderr=log)
            try:
                deadline = time.monotonic() + 25
                stamps, sent = set(), []
                while time.monotonic() < deadline and proc.poll() is None:
                    stamps.update(value for value, in self.db.execute(
                        "SELECT TimeOut FROM phones WHERE ID='pi-relay'"))
                    relay.deliver_one(self.db, sent.append)
                    if len(stamps) >= 2 and sent:
                        break
                    time.sleep(0.25)
                log.flush()
                log.seek(0)
                details = log.read()
                self.assertGreaterEqual(len(stamps), 2, details)
                self.assertEqual(len(sent), 1, details)
                self.assertTrue(sent[0].endswith("\n\nping"), details)
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/python3
"""Receive with Gammu; deliver committed inbox rows to one Telegram chat."""

import configparser
import gzip
import http.client
import json
import logging
import os
from pathlib import Path
import re
import signal
import socket
import sqlite3
import subprocess
import sys
import time


DB = Path("/var/lib/pi-sms-relay/inbox.db")
GAMMU_CONFIG = "/etc/pi-sms-relay/gammu.conf"
PENDING = "Processed = 'false' AND TextDecoded <> ''"


def connect(path=DB):
    # Do not silently create an empty database if the initialized one is missing.
    return sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=10)


def initialize(path, schema):
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA journal_mode=WAL")
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table'").fetchone():
            read = gzip.open if schema.suffix == ".gz" else open
            with read(schema, "rt", encoding="utf-8") as sql:
                db.executescript("BEGIN;\n" + sql.read() + "\nCOMMIT;")
        db.execute("SELECT ID, TimeOut FROM phones LIMIT 0")
        db.execute(f"CREATE INDEX IF NOT EXISTS relay_pending ON inbox(ID) WHERE {PENDING}")
        db.execute("CREATE TABLE IF NOT EXISTS relay_progress "
                   "(inbox_id INTEGER PRIMARY KEY, offset INTEGER NOT NULL)")


def heartbeat(db):
    return db.execute("SELECT MAX(TimeOut) FROM phones WHERE ID='pi-relay'").fetchone()[0]


def notify_ready():
    address = os.environ.get("NOTIFY_SOCKET")
    if address:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            sock.sendto(b"READY=1", "\0" + address[1:] if address.startswith("@") else address)


def supervise(db, child, last_value, *, poll=15, grace=300, clock=time.monotonic, ready=notify_ready):
    last_change = clock()
    while True:
        try:
            status = child.wait(timeout=poll)
        except subprocess.TimeoutExpired:
            pass
        else:
            raise SystemExit(f"Gammu exited (status {status}); requesting restart")
        value = heartbeat(db)
        now = clock()
        if value is not None and value != last_value:
            last_change = now
            last_value = value
            if ready is not None:
                ready()
                ready = None
        if now - last_change >= grace:
            # On main-process exit systemd stops the whole cgroup before restarting.
            raise SystemExit("No Gammu heartbeat for five minutes; requesting modem service restart")


def credentials():
    cfg = configparser.ConfigParser(interpolation=None)
    try:
        with (Path(os.environ["CREDENTIALS_DIRECTORY"]) / "telegram").open() as f:
            cfg.read_file(f)
        token = cfg["telegram"]["token"].strip()
        chat = cfg["telegram"]["chat_id"].strip()
    except (OSError, UnicodeError, KeyError, configparser.Error):
        raise SystemExit("Cannot read [telegram] token and chat_id from service credential") from None
    validate_credentials(token, chat)
    return token, chat


def validate_credentials(token, chat):
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token) or not re.fullmatch(r"-?[0-9]+", chat):
        raise SystemExit("Set a valid bot token and numeric chat_id in telegram.conf")


class DeliveryError(Exception):
    def __init__(self, reason, retry_after=0):
        super().__init__(reason)
        self.retry_after = retry_after


def post(token, chat, text):
    body = json.dumps({"chat_id": chat, "text": text,
                       "link_preview_options": {"is_disabled": True}}).encode()
    conn = http.client.HTTPSConnection("api.telegram.org", timeout=20)
    # Also bound DNS and slow trickle responses. On SIGALRM systemd restarts us;
    # the inbox row hasn't been acknowledged.
    signal.alarm(60)
    try:
        conn.request("POST", f"/bot{token}/sendMessage", body,
                     {"Content-Type": "application/json"})
        response = conn.getresponse()
        raw = response.read(65537)
        try:
            data = json.loads(raw) if len(raw) <= 65536 else None
        except (ValueError, UnicodeError):
            data = None
        if not isinstance(data, dict):
            raise DeliveryError(f"Unrecognized Telegram response (HTTP {response.status})")
        result = data.get("result")
        if (response.status == 200 and data.get("ok") is True
                and isinstance(result, dict) and isinstance(result.get("message_id"), int)):
            return
        params = data.get("parameters")
        wait = params.get("retry_after") if isinstance(params, dict) else None
        raise DeliveryError(f"Telegram rejected delivery (HTTP {response.status})",
                            wait if type(wait) is int and wait > 0 else 0)
    except (OSError, http.client.HTTPException) as err:
        # Exception messages, request URLs and Telegram error bodies can contain secrets.
        raise DeliveryError(f"Telegram connection failed ({type(err).__name__})") from None
    finally:
        conn.close()
        signal.alarm(0)


def message_part(header, body, offset):
    # Count UTF-16 units conservatively without splitting non-BMP characters.
    budget = 4096 - len(header.encode("utf-16-le")) // 2
    end = offset
    while end < len(body):
        cost = 1 + (ord(body[end]) > 0xffff)
        if cost > budget:
            break
        budget -= cost
        end += 1
    return header + body[offset:end], end


def deliver_one(db, send):
    cur = db.execute(f"""
        SELECT ID, SenderNumber, ReceivingDateTime, TextDecoded, COALESCE(offset, 0)
        FROM inbox LEFT JOIN relay_progress ON inbox_id = ID
        WHERE {PENDING} ORDER BY ID LIMIT 1
    """)
    row = cur.fetchone()
    cur.close()  # No SQLite read transaction held during the network call.
    if row is None:
        return False
    row_id, sender, received, body, offset = row
    if not 0 <= offset < len(body):
        raise RuntimeError(f"Invalid delivery offset for inbox row {row_id}")
    header = f"SMS #{row_id} from {sender[:100]}\n{str(received)[:64]}\n\n"
    text, end = message_part(header, body, offset)
    send(text)
    with db:
        if end == len(body):
            db.execute("DELETE FROM inbox WHERE ID=?", (row_id,))
            db.execute("DELETE FROM relay_progress WHERE inbox_id=?", (row_id,))
        else:
            db.execute("INSERT OR REPLACE INTO relay_progress VALUES (?, ?)", (row_id, end))
    logging.info("Telegram accepted inbox row %d%s", row_id, "" if end == len(body) else " (part)")
    return True


def forward(db):
    token, chat = credentials()
    backoff = 5
    while True:
        try:
            sent = deliver_one(db, lambda text: post(token, chat, text))
        except DeliveryError as err:
            delay = max(backoff, err.retry_after)
            logging.warning("%s; retaining SMS, retry in %ds", err, delay)
            time.sleep(delay)
            backoff = min(300, backoff * 2)
        else:
            backoff = 5
            time.sleep(1 if sent else 5)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if len(sys.argv) == 3 and sys.argv[1] == "init":
        initialize(DB, Path(sys.argv[2]))
    elif sys.argv[1:] == ["receive"]:
        db = connect()
        previous = heartbeat(db)
        child = subprocess.Popen(["/usr/bin/gammu-smsd", "-c", GAMMU_CONFIG])
        supervise(db, child, previous)
    elif sys.argv[1:] == ["forward"]:
        forward(connect())
    else:
        sys.exit("Usage: relay.py init SCHEMA | receive | forward")

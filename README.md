# Pi SMS relay

Forward incoming text messages from one USB modem to one private Telegram chat.
Designed for Raspberry Pi OS Lite/Desktop 64-bit based on Debian 13 (Trixie).
Uses distro Gammu, Python 3's standard library and systemd. No pip, containers,
webhook, inbound network ports or Telegram polling.

## Install on the Pi

1. On the Pi, check the OS, install the runtime, and clone this repository:

   ```sh
   cat /etc/os-release
   sudo apt update
   sudo apt install git python3 gammu-smsd libdbd-sqlite3 ca-certificates
   git clone https://github.com/imaxct/pi-sms.git
   cd pi-sms
   ```

2. Leave the modem plugged in. If the old script is a `RunOnReceive` hook,
   there is nothing to stop manually; the relay doesn't import that hook. If
   you instead scheduled a separate script that opens the modem, turn off that
   job first. Start your bot in the destination Telegram chat, then run:

   ```sh
   sudo sh install.sh
   ```

   The installer reuses a configured relay or imports the modem settings from
   `/etc/gammu-smsdrc`. If needed, it prompts for the correct serial port, bot
   token (hidden) and numeric chat ID. It never searches old scripts for
   secrets. For unattended installs, preconfigure `gammu.conf` and
   `telegram.conf` under `/etc/pi-sms-relay/` using the examples; keep the
   latter root-only (0600). Missing input without a terminal stops installation
   before any service switch.

   The installer starts the forwarder and switches the modem from stock Gammu
   to `pi-sms-modem`. It waits for a new modem heartbeat before enabling both
   relay units at boot and disabling stock Gammu. If the supervised modem
   fails to start, it restarts the stock daemon if it was previously running.
   The original Gammu configuration and inbox are not replaced or imported;
   the relay uses its own `/var/lib/pi-sms-relay/inbox.db`.

3. Send a harmless test SMS from another phone. For an offline-queue test, stop
   **only** `pi-sms-telegram`, send another SMS, wait for Gammu to receive it,
   then start `pi-sms-telegram`. The queued SMS should arrive without resending
   it. Both services start automatically on subsequent boots.

## Recovery and delivery guarantees

The modem service is the **only** process that opens the serial port. Gammu
stores incoming SMS locally. Its main loop updates `phones.TimeOut` every
minute, even with no incoming texts. If Gammu exits or that value does not
advance for five minutes (including startup), systemd stops the receiver's
process group (SIGKILL after 15 seconds if it ignores SIGTERM) and starts it
again after 30 seconds. This does not reboot the Pi,
reset the SIM, or kill unrelated USB devices.

The independent forwarder sends the oldest queued decoded text first. It
deletes a row only after Telegram confirms delivery; long messages are split
and each confirmed part is checkpointed. On network/API failure it retains the
queue, backs off from 5 seconds to 5 minutes, and honors longer Telegram
`retry_after` values. A bad token or chat ID also leaves the queue in place.
One ambiguous failure (Telegram accepted a part but the reply or local commit
was lost) can produce a duplicate with the same `SMS #` identifier. This is
**at-least-once**, not exactly-once delivery.

Only nonempty `TextDecoded` rows are forwarded, in Gammu's decoded form.
Binary SMS, MMS payloads and empty multipart continuation rows are not sent
or deleted. Gammu may expose multipart texts as separate segments. An extended
outage or many non-text messages can fill the disk; monitor free space.
The inbox is not an archive, and deleting delivered rows is not secure erasure.
SMS content and senders are transmitted to Telegram; bot chats are not
end-to-end encrypted. Use a private chat, especially for login codes.

## If it stops

```sh
sudo journalctl -u pi-sms-modem -u pi-sms-telegram --since '30 minutes ago' --no-pager
df -h /var/lib/pi-sms-relay
sudo journalctl -k -b --grep='ttyUSB|ttyACM|disconnect|under.?voltage'
```

For a queue check that does not expose message text or phone numbers:

```sh
sudo -u pi-sms-relay python3 -c "import sqlite3; db=sqlite3.connect('file:/var/lib/pi-sms-relay/inbox.db?mode=ro', uri=True); print('Queued text:', db.execute(\"SELECT count(*) FROM inbox WHERE Processed='false' AND TextDecoded<>''\").fetchone()[0]); print('Modem heartbeat:', db.execute(\"SELECT max(TimeOut) FROM phones WHERE ID='pi-relay'\").fetchone()[0])"
```

- **Queue grows, heartbeat changes:** check internet/DNS, the Pi's clock and
  certificates, and the forwarder journal. HTTP 401/404 usually means a wrong
  token; 400/403 can mean a wrong chat ID, a blocked bot or a chat not started.
  Correct the credential and run `sudo systemctl restart pi-sms-telegram`.
- **No heartbeat, missing serial port, or repeated restarts:** check the device
  symlink, serial interface and SIM PIN. Check `ls -lL` on the serial device:
  the receiver has supplementary group `dialout`. Check that another daemon
  is not using the same port. Don't issue `gammu` commands against a live
  receiver; stop `pi-sms-modem` first and start it again afterward.
- **Modem still appears alive but no texts:** the heartbeat proves Gammu's loop
  is running, not that the cellular network can deliver SMS. Check registration,
  signal and the SIM. A modem that disappears electrically or needs a physical
  power cycle may require replugging, a better power supply or a powered USB
  hub. A service restart cannot fix undervoltage.

To roll back, `sudo systemctl disable --now pi-sms-modem pi-sms-telegram`, then
`sudo systemctl enable --now gammu-smsd` and re-enable your old script if
needed. Queued rows stay in the relay database; the stock setup won't send them.
To run the offline tests on the Pi, use `python3 -m unittest -v` from the
repository directory. The tests use a temporary dummy modem, not your SIM.

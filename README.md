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
   sudo sh install.sh
   ```

   The installer does **not** stop your old setup, start a service, replace
   `/etc/gammu-smsdrc`, overwrite existing relay settings, or import old SMS.
   The new inbox is `/var/lib/pi-sms-relay/inbox.db`. Use this dedicated
   database, not an existing shared Gammu database.

2. Set the modem port:

   ```sh
   ls -l /dev/serial/by-id/
   sudoedit /etc/pi-sms-relay/gammu.conf
   ```

   Use the serial interface that your **working** `[gammu]` section uses. If
   the modem exposes several ports, match your existing `ttyUSB` or `ttyACM`
   to its symlink; don't just pick the first one. If there is no `by-id` link,
   keep the known-working path or use its `/dev/serial/by-path/` link. Keep
   any required connection, model and SIM PIN settings, in their original
   sections. Keep the new `[smsd]` database settings, `PhoneID` and
   `StatusFrequency`; don't copy your old `RunOnReceive` hook.

3. Configure your existing bot:

   ```sh
   sudoedit /etc/pi-sms-relay/telegram.conf
   ```

   Enter the bot token and numeric chat ID from your old script, **without
   quotes**. Open the bot in the destination private chat and press **Start**
   if you haven't already. Don't paste the token into chat or put it in a shell
   command. This file is root-only; systemd passes it to the forwarder as a
   credential. After editing it later, restart `pi-sms-telegram`.

4. Stop your old polling script or cron job so it cannot relaunch and compete
   for the modem. Switch from the stock daemon to the supervised one:

   ```sh
   sudo systemctl disable --now gammu-smsd.service
   sudo systemctl enable --now pi-sms-modem.service pi-sms-telegram.service
   sudo systemctl status pi-sms-modem pi-sms-telegram --no-pager
   ```

   Send a harmless test SMS from another phone. For an offline-queue test, stop
   **only** `pi-sms-telegram`, send another SMS, wait for Gammu to receive it,
   then start `pi-sms-telegram`. The queued SMS should arrive without resending
   it. Both services start automatically on subsequent boots.

## Recovery and delivery guarantees

The modem service is the **only** process that opens the serial port. Gammu
stores incoming SMS locally. Its main loop updates `phones.TimeOut` every
minute, even with no incoming texts. If Gammu exits or that value does not
advance for five minutes (including startup), systemd stops the receiver's
process group and starts it again after 30 seconds. This does not reboot the Pi,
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

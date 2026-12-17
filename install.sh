#!/bin/sh
set -eu
cd "$(dirname "$0")"
[ "$(id -u)" = 0 ] || { echo "Run with sudo." >&2; exit 1; }
schema=/usr/share/doc/gammu-smsd/examples/sqlite.sql
[ -f "$schema" ] || schema=$schema.gz
[ -r "$schema" ] || { echo "Install gammu-smsd with its packaged SQLite schema first." >&2; exit 1; }

if ! getent passwd pi-sms-relay >/dev/null; then
    adduser --system --group --no-create-home --home /nonexistent pi-sms-relay
fi
install -d -m 0755 /usr/local/lib/pi-sms-relay
install -m 0644 relay.py /usr/local/lib/pi-sms-relay/
install -d -o pi-sms-relay -g pi-sms-relay -m 0700 /var/lib/pi-sms-relay
install -d -o root -g pi-sms-relay -m 0750 /etc/pi-sms-relay
if [ ! -e /etc/pi-sms-relay/gammu.conf ]; then
    install -o root -g pi-sms-relay -m 0640 gammu.conf.example /etc/pi-sms-relay/gammu.conf
fi
if [ ! -e /etc/pi-sms-relay/telegram.conf ]; then
    install -o root -g root -m 0600 telegram.conf.example /etc/pi-sms-relay/telegram.conf
fi
umask 077
runuser -u pi-sms-relay -- /usr/bin/python3 -I /usr/local/lib/pi-sms-relay/relay.py init "$schema"
install -m 0644 pi-sms-modem.service pi-sms-telegram.service /etc/systemd/system/
systemctl daemon-reload
echo "Installed; configs and existing inbox preserved. Follow README.md before enabling the units."

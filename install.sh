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
chown root:pi-sms-relay /etc/pi-sms-relay/gammu.conf
chmod 0640 /etc/pi-sms-relay/gammu.conf
chown root:root /etc/pi-sms-relay/telegram.conf
chmod 0600 /etc/pi-sms-relay/telegram.conf
umask 077
/usr/bin/python3 -EsB configure.py
runuser -u pi-sms-relay -- /usr/bin/python3 -I /usr/local/lib/pi-sms-relay/relay.py init "$schema"
install -m 0644 pi-sms-modem.service pi-sms-telegram.service /etc/systemd/system/
systemctl daemon-reload
systemctl start pi-sms-telegram.service

# Starting the modem unit stops stock Gammu via Conflicts=. Leave the stock
# boot setting intact until both replacements have started.
stock_running=no
if systemctl is-active --quiet gammu-smsd.service; then stock_running=yes; fi
echo "Starting the supervised modem; waiting for a fresh Gammu heartbeat..."
if ! systemctl start pi-sms-modem.service; then
    echo "Could not start the supervised modem." >&2
    if [ "$stock_running" = yes ]; then
        systemctl stop pi-sms-modem.service
        systemctl start gammu-smsd.service
    fi
    exit 1
fi
systemctl enable pi-sms-modem.service pi-sms-telegram.service
systemctl disable --now gammu-smsd.service
echo "Relay services started and enabled; stock gammu-smsd disabled."

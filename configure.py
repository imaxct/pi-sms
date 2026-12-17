"""First-run configuration, invoked only by install.sh."""

import configparser
import getpass
from pathlib import Path
import sys

from relay import validate_credentials


def read_ini(path):
    cfg = configparser.ConfigParser(interpolation=None)
    try:
        with path.open() as f:
            cfg.read_file(f)
    except (OSError, UnicodeError, configparser.Error):
        raise SystemExit(f"Cannot read {path}; check its permissions and INI syntax.") from None
    return cfg


def ask(label, *, secret=False):
    if not sys.stdin.isatty():
        raise SystemExit(f"Missing {label}. Run install.sh in a terminal or preconfigure "
                         "/etc/pi-sms-relay; no services have been switched.")
    return (getpass.getpass if secret else input)(f"{label}: ").strip()


def configure(directory, stock):
    modem_path, bot_path = directory / "gammu.conf", directory / "telegram.conf"
    modem, bot = read_ini(modem_path), read_ini(bot_path)
    if not (modem.has_section("gammu") and modem.has_section("smsd") and bot.has_section("telegram")):
        raise SystemExit("Missing [gammu], [smsd] or [telegram] configuration section.")
    serial, telegram = modem["gammu"], bot["telegram"]
    port = serial.get("device") or serial.get("port")
    setup_modem = not port or port == "/dev/serial/by-id/REPLACE_WITH_MODEM_PORT"
    if setup_modem:
        if stock.is_file():
            old = read_ini(stock)
            if old.has_section("gammu"):
                serial.update({k: v for k, v in old["gammu"].items() if k not in ("port", "device")})
                port = old["gammu"].get("device") or old["gammu"].get("port")
            for key in ("pin", "networkcode", "phonecode"):
                if old.has_option("smsd", key):
                    modem["smsd"][key] = old["smsd"][key]
        if not port or port == "/dev/null" or not Path(port).is_char_device():
            port = ask("Modem serial device (for example /dev/ttyUSB0)")
        serial["device"] = port
    if not port or port == "/dev/null" or not Path(port).is_char_device():
        raise SystemExit(f"Configured modem port is not a connected serial device. Check {modem_path}.")

    token, chat = telegram.get("token", ""), telegram.get("chat_id", "")
    if not token or token == "REPLACE_WITH_BOT_TOKEN":
        token = ask("Telegram bot token", secret=True)
    if not chat or chat == "REPLACE_WITH_NUMERIC_CHAT_ID":
        chat = ask("Numeric Telegram chat ID")
    validate_credentials(token, chat)

    # install.sh creates the destination files with restricted ownership/modes.
    if setup_modem:
        with modem_path.open("w") as f:
            modem.write(f)
    if token != telegram.get("token") or chat != telegram.get("chat_id"):
        telegram.update(token=token, chat_id=chat)
        with bot_path.open("w") as f:
            bot.write(f)


if __name__ == "__main__":
    configure(Path("/etc/pi-sms-relay"), Path("/etc/gammu-smsdrc"))

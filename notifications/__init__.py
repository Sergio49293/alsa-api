"""Console and optional Telegram notifications for the user."""
import urllib.parse
import urllib.request


class Notifier:
    def __init__(self, log, telegram_token=None, telegram_chat=None, send=None):
        self.log = log
        self.token, self.chat = telegram_token, telegram_chat
        self._send = send or self._send_telegram

    def __call__(self, message):
        self.log("NOTICE: " + message)
        print("\a", end="")
        if self.token and self.chat:
            try:
                self._send("Alsa: " + message)
            except Exception as exc:
                self.log(f"(Telegram notification failed: {type(exc).__name__})")

    def _send_telegram(self, text):
        data = urllib.parse.urlencode({"chat_id": self.chat, "text": text}).encode()
        urllib.request.urlopen(
            f"https://api.telegram.org/bot{self.token}/sendMessage", data=data, timeout=15
        )



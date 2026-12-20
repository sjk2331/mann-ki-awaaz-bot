"""Telegram bot: send the preview video with buttons, read your replies."""
import json

import requests

from .util import env, log, mask


class Telegram:
    def __init__(self):
        self.token = env("TELEGRAM_BOT_TOKEN")
        self.chat_id = str(env("TELEGRAM_CHAT_ID", ""))
        if not self.token or not self.chat_id:
            raise RuntimeError("TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID must be set")
        self.base = f"https://api.telegram.org/bot{self.token}"

    def _post(self, method, data=None, files=None, timeout=120):
        r = requests.post(f"{self.base}/{method}", data=data, files=files, timeout=timeout)
        try:
            j = r.json()
        except Exception:
            raise RuntimeError(f"telegram {method}: HTTP {r.status_code}")
        if not j.get("ok"):
            raise RuntimeError(mask(f"telegram {method} failed: {j.get('description')}", self.token))
        return j["result"]

    def send_text(self, text, buttons=None):
        d = {"chat_id": self.chat_id, "text": text[:4000], "disable_web_page_preview": "true"}
        if buttons:
            d["reply_markup"] = json.dumps({"inline_keyboard": buttons})
        return self._post("sendMessage", d)

    def send_video(self, path, caption, buttons=None, width=1080, height=1920, duration=None):
        d = {"chat_id": self.chat_id, "caption": caption[:1000], "supports_streaming": "true",
             "width": width, "height": height}
        if duration:
            d["duration"] = int(duration)
        if buttons:
            d["reply_markup"] = json.dumps({"inline_keyboard": buttons})
        with open(path, "rb") as fh:
            return self._post("sendVideo", d, files={"video": fh}, timeout=300)

    def send_audio(self, path, caption, title=None):
        d = {"chat_id": self.chat_id, "caption": caption[:900]}
        if title:
            d["title"] = title
        with open(path, "rb") as fh:
            return self._post("sendAudio", d, files={"audio": fh}, timeout=120)

    def get_updates(self, offset):
        return self._post("getUpdates", {"offset": offset, "timeout": 0,
                                         "allowed_updates": json.dumps(["message", "callback_query"])})

    def answer_callback(self, cb_id, text=""):
        try:
            self._post("answerCallbackQuery", {"callback_query_id": cb_id, "text": text[:180]})
        except Exception as e:  # noqa
            log.info("answerCallback ignored: %s", str(e)[:100])

    def clear_buttons(self, message_id):
        try:
            self._post("editMessageReplyMarkup", {"chat_id": self.chat_id, "message_id": message_id,
                                                  "reply_markup": json.dumps({"inline_keyboard": []})})
        except Exception as e:  # noqa
            log.info("clear_buttons ignored: %s", str(e)[:100])


def buttons_for(key, version):
    return [[{"text": "✅ Approve", "callback_data": f"a|{key}|{version}"},
             {"text": "❌ Drop", "callback_data": f"d|{key}|{version}"}],
            [{"text": "🔁 Make a new version", "callback_data": f"r|{key}|{version}"}]]

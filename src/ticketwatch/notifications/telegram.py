"""Telegram Bot API sender. The bot token is never logged."""
from __future__ import annotations

import requests

API = "https://api.telegram.org/bot{token}/sendMessage"


class TelegramError(RuntimeError):
    pass


def make_sender(token: str, chat_id: str, session=None, timeout: int = 20):
    if not token or not chat_id:
        return None
    sess = session or requests.Session()

    def send(text: str):
        try:
            resp = sess.post(API.format(token=token), timeout=timeout, json={
                "chat_id": chat_id, "text": text[:4000], "parse_mode": "HTML",
                "disable_web_page_preview": True,
            })
        except requests.RequestException as e:
            raise TelegramError(f"Telegram request failed: {type(e).__name__}") from None
        if resp.status_code != 200:
            try:
                desc = resp.json().get("description", "")
            except ValueError:
                desc = ""
            raise TelegramError(f"Telegram HTTP {resp.status_code} {desc}".replace(token, "***"))

    return send

"""Notifications: Telegram, ntfy, Discord and email (SMTP). Every channel is optional."""
from __future__ import annotations

import logging
import smtplib
from email.message import EmailMessage

import requests

from .config import Config

log = logging.getLogger(__name__)
TIMEOUT = 15


class Notifier:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.channels = []
        if cfg.telegram_bot_token and cfg.telegram_chat_id:
            self.channels.append(("telegram", self._telegram))
        if cfg.ntfy_topic:
            self.channels.append(("ntfy", self._ntfy))
        if cfg.discord_webhook_url:
            self.channels.append(("discord", self._discord))
        if cfg.smtp_host and cfg.smtp_user and cfg.smtp_password and cfg.email_to:
            self.channels.append(("email", self._email))
        if not self.channels:
            log.warning("No notification channel configured; alerts will only be logged.")

    def send(self, title: str, message: str, url: str = "", urgent: bool = False) -> None:
        log.info("ALERT: %s | %s %s", title, message.replace("\n", " / "), url)
        for name, fn in self.channels:
            try:
                fn(title, message, url, urgent)
            except Exception as exc:  # one broken channel must not stop the others
                log.error("Notification via %s failed: %s", name, exc)

    def _telegram(self, title: str, message: str, url: str, urgent: bool) -> None:
        text = f"{'🚨 ' if urgent else ''}{title}\n\n{message}"
        if url:
            text += f"\n\n{url}"
        resp = requests.post(
            f"https://api.telegram.org/bot{self.cfg.telegram_bot_token}/sendMessage",
            json={"chat_id": self.cfg.telegram_chat_id, "text": text},
            timeout=TIMEOUT,
        )
        resp.raise_for_status()

    def _ntfy(self, title: str, message: str, url: str, urgent: bool) -> None:
        headers = {
            # HTTP headers must be latin-1, so strip anything else from the title
            "Title": title.encode("latin-1", "ignore").decode("latin-1"),
            "Priority": "urgent" if urgent else "default",
            "Tags": "rotating_light,movie_camera" if urgent else "movie_camera",
        }
        if url:
            headers["Click"] = url
        resp = requests.post(
            f"{self.cfg.ntfy_server}/{self.cfg.ntfy_topic}",
            data=message.encode("utf-8"),
            headers=headers,
            timeout=TIMEOUT,
        )
        resp.raise_for_status()

    def _discord(self, title: str, message: str, url: str, urgent: bool) -> None:
        content = f"{'@everyone ' if urgent else ''}**{title}**\n{message}"
        if url:
            content += f"\n{url}"
        resp = requests.post(
            self.cfg.discord_webhook_url, json={"content": content[:1900]}, timeout=TIMEOUT
        )
        resp.raise_for_status()

    def _email(self, title: str, message: str, url: str, urgent: bool) -> None:
        msg = EmailMessage()
        msg["Subject"] = f"{'[URGENT] ' if urgent else ''}{title}"
        msg["From"] = self.cfg.email_from
        msg["To"] = ", ".join(self.cfg.email_to)
        if urgent:
            msg["X-Priority"] = "1"
            msg["Importance"] = "high"
        msg.set_content(f"{message}\n\n{url}".strip())
        port = self.cfg.smtp_port
        if port == 465:
            server = smtplib.SMTP_SSL(self.cfg.smtp_host, port, timeout=TIMEOUT)
        else:
            server = smtplib.SMTP(self.cfg.smtp_host, port, timeout=TIMEOUT)
            server.starttls()
        with server:
            server.login(self.cfg.smtp_user, self.cfg.smtp_password)
            server.send_message(msg)

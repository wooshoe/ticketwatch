"""Encrypted SMTP email: implicit TLS on port 465, STARTTLS otherwise. Credentials never logged."""
from __future__ import annotations

import smtplib
import ssl
from email.message import EmailMessage
from email.utils import make_msgid
from pathlib import Path


class EmailError(RuntimeError):
    pass


def build_message(sender: str, recipients: list[str], subject: str, html_body: str,
                  text_body: str, images: list[Path]) -> EmailMessage:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = ", ".join(recipients)
    msg["Message-ID"] = make_msgid(domain="ticketwatch.local")
    msg.set_content(text_body)
    msg.add_alternative(html_body, subtype="html")
    html_part = msg.get_payload()[-1]
    for img in images:
        html_part.add_related(Path(img).read_bytes(), maintype="image", subtype="png",
                              cid=f"<{Path(img).name}>", filename=Path(img).name)
    return msg


def make_sender(secrets: dict, smtp_factory=None):
    host = secrets.get("SMTP_HOST")
    user = secrets.get("SMTP_USERNAME")
    password = secrets.get("SMTP_APP_PASSWORD")
    sender = secrets.get("EMAIL_FROM") or user
    to = [a.strip() for a in (secrets.get("EMAIL_TO") or "").split(",") if a.strip()]
    if not (host and user and password and sender and to):
        return None
    port = int(secrets.get("SMTP_PORT") or 587)

    def send(subject: str, html_body: str, text_body: str, images: list[Path] = ()):
        msg = build_message(sender, to, subject, html_body, text_body, list(images))
        ctx = ssl.create_default_context()
        try:
            if smtp_factory:
                server = smtp_factory(host, port)
            elif port == 465:
                server = smtplib.SMTP_SSL(host, port, context=ctx, timeout=30)
            else:
                server = smtplib.SMTP(host, port, timeout=30)
            with server:
                if port != 465 and not smtp_factory:
                    server.starttls(context=ctx)
                server.login(user, password)
                server.send_message(msg)
        except (smtplib.SMTPException, OSError) as e:
            raise EmailError(f"SMTP delivery failed: {type(e).__name__}") from None

    return send

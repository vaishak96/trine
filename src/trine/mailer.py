"""Email: the agent drafts, the user sends. SMTP only, standard library only.

The password never lives in config.json or the database: it comes from an environment
variable or the macOS Keychain (``security find-generic-password``). Nothing here is called
without the user pressing Send in the UI (or answering y at the CLI prompt).
"""

from __future__ import annotations

import os
import re
import shutil
import smtplib
import ssl
import subprocess
from dataclasses import dataclass
from datetime import datetime, timedelta
from email.message import EmailMessage

from .db import DB
from .parsing import ParseError

ADDR = re.compile(r"^[A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9\-]+(\.[A-Za-z0-9\-]+)+$")
MAX_BODY = 5000
MAX_SUBJECT = 150
LOOPBACK = {"localhost", "127.0.0.1", "::1"}


class MailError(RuntimeError):
    """Sending failed or is not allowed. Message is safe to show (never contains the password)."""


@dataclass
class SmtpConfig:
    host: str
    port: int
    user: str
    sender: str
    security: str = "starttls"  # starttls | ssl | none (none only for localhost)
    password_env: str = "TRINE_SMTP_PASSWORD"
    keychain_service: str = ""  # macOS Keychain item name, optional
    per_hour: int = 5
    per_day: int = 20

    @classmethod
    def from_dict(cls, d: dict) -> SmtpConfig:
        if "password" in d:
            raise ValueError("config.json smtp: put the password in an environment variable "
                             "or the macOS Keychain, never in this file")
        host = str(d.get("host") or "")
        if not host:
            raise ValueError("config.json smtp: host is required")
        sec = str(d.get("security", "starttls"))
        if sec not in ("starttls", "ssl", "none"):
            raise ValueError("config.json smtp: security must be starttls, ssl or none")
        if sec == "none" and host not in LOOPBACK:
            raise ValueError("config.json smtp: security 'none' is only allowed for localhost")
        user = str(d.get("user") or "")
        return cls(host, int(d.get("port") or (465 if sec == "ssl" else 587)), user,
                   str(d.get("from") or user), sec,
                   str(d.get("password_env") or "TRINE_SMTP_PASSWORD"),
                   str(d.get("keychain_service") or ""), int(d.get("per_hour", 5)),
                   int(d.get("per_day", 20)))

    def password(self) -> str:
        pw = os.environ.get(self.password_env, "")
        if not pw and self.keychain_service and shutil.which("security"):
            try:
                out = subprocess.run(
                    ["security", "find-generic-password", "-s", self.keychain_service,
                     "-a", self.user, "-w"], capture_output=True, text=True, timeout=15)
                pw = out.stdout.strip() if out.returncode == 0 else ""
            except (OSError, subprocess.SubprocessError):
                pw = ""
        return pw


def validate_draft(to: object, subject: object, body: object) -> dict:
    """One recipient, no header injection, bounded size. Raises ParseError."""
    to, subject, body = str(to or "").strip(), str(subject or "").strip(), str(body or "")
    if not ADDR.match(to):
        raise ParseError("'to' must be one plain email address")
    if not subject or len(subject) > MAX_SUBJECT or re.search(r"[\r\n]", subject):
        raise ParseError(f"subject must be 1-{MAX_SUBJECT} characters on one line")
    if not body.strip() or len(body) > MAX_BODY:
        raise ParseError(f"body must be 1-{MAX_BODY} characters")
    return {"to": to, "subject": subject, "body": body}


def check_rate(db: DB, conf: SmtpConfig, now: datetime) -> None:
    if db.sent_since((now - timedelta(hours=1)).isoformat(timespec="seconds")) >= conf.per_hour:
        raise MailError(f"rate limit: at most {conf.per_hour} emails per hour")
    if db.sent_since((now - timedelta(days=1)).isoformat(timespec="seconds")) >= conf.per_day:
        raise MailError(f"rate limit: at most {conf.per_day} emails per day")


def send(conf: SmtpConfig, draft: dict, timeout: float = 30.0) -> None:
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = conf.sender, draft["to"], draft["subject"]
    msg.set_content(draft["body"])
    pw = conf.password()
    try:
        if conf.security == "ssl":
            smtp: smtplib.SMTP = smtplib.SMTP_SSL(conf.host, conf.port, timeout=timeout,
                                                  context=ssl.create_default_context())
        else:
            smtp = smtplib.SMTP(conf.host, conf.port, timeout=timeout)
        with smtp:
            if conf.security == "starttls":
                smtp.starttls(context=ssl.create_default_context())
            if pw and conf.user:
                smtp.login(conf.user, pw)
            smtp.send_message(msg)
    except (smtplib.SMTPException, OSError) as e:
        text = str(e)
        if pw:
            text = text.replace(pw, "***")
        raise MailError(f"could not send: {text[:200]}") from None

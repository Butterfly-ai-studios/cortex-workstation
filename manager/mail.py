#!/usr/bin/env python3
"""
Email connector for the Manager (stdlib smtplib/imaplib only).

Gmail preset: SMTP smtp.gmail.com:587 (STARTTLS), IMAP imap.gmail.com:993.
The app password lives in the vault (agentworkstation:email:main) -- never
in config, chat, or logs. Boss creates it in his Google Account (needs 2FA
on); the dashboard validates with a real SMTP login before storing.

RULE: the Manager never sends mail by itself. send_mail() is only called
from an approved job action.
"""

import imaplib
import json
import smtplib
from email.message import EmailMessage

import vault  # noqa: E402

VAULT_TARGET = "agentworkstation:email:main"
SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = 587
IMAP_HOST = "imap.gmail.com"
IMAP_PORT = 993


class MailError(Exception):
    pass


def _creds():
    try:
        username, secret = vault.vault_get(VAULT_TARGET)
    except Exception:
        raise MailError("no email credentials saved yet")
    if not username or not secret:
        raise MailError("saved email credentials are incomplete")
    return username, secret


def validate_and_store(username, app_password):
    """SMTP-login with the given app password; store in vault only if valid."""
    username = (username or "").strip()
    app_password = (app_password or "").strip()
    if not username or not app_password:
        raise MailError("username and app password are required")
    try:
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=20) as smtp:
            smtp.starttls()
            smtp.login(username, app_password)
    except smtplib.SMTPAuthenticationError:
        raise MailError(
            "Gmail rejected the login. Check the address, and make sure "
            "you're using an App Password (Google Account -> Security -> "
            "2-Step Verification -> App passwords), not your normal password.")
    except (smtplib.SMTPException, OSError) as e:
        raise MailError("could not reach Gmail SMTP: %s" % str(e)[:150])
    vault.vault_set(VAULT_TARGET, username, app_password)
    return {"ok": True, "username": username}


def test_connection():
    """Login check + send a test mail to self."""
    username, secret = _creds()
    try:
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=20) as smtp:
            smtp.starttls()
            smtp.login(username, secret)
            msg = EmailMessage()
            msg["From"] = username
            msg["To"] = username
            msg["Subject"] = "Manager test email"
            msg.set_content(
                "This is a test from your Manager agent. "
                "Email connector works, Boss.")
            smtp.send_message(msg)
    except smtplib.SMTPAuthenticationError:
        return {"ok": False,
                "error": "saved credentials rejected -- re-save the app password"}
    except (smtplib.SMTPException, OSError) as e:
        return {"ok": False, "error": "mail failed: %s" % str(e)[:150]}
    return {"ok": True, "detail": "test email sent to %s" % username}


def send_mail(to, subject, body):
    """Send one email. Only called from an approved job action."""
    to = (to or "").strip()
    subject = (subject or "").strip()
    body = (body or "").strip()
    if not to or not subject:
        raise MailError("to and subject are required")
    username, secret = _creds()
    try:
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=30) as smtp:
            smtp.starttls()
            smtp.login(username, secret)
            msg = EmailMessage()
            msg["From"] = username
            msg["To"] = to
            msg["Subject"] = subject
            msg.set_content(body)
            smtp.send_message(msg)
    except smtplib.SMTPAuthenticationError:
        raise MailError("saved credentials rejected -- re-save the app password")
    except (smtplib.SMTPException, OSError) as e:
        raise MailError("send failed: %s" % str(e)[:150])
    return {"ok": True, "to": to}


def recent(n=10):
    """Latest inbox messages (subject/from/date only -- no bodies)."""
    username, secret = _creds()
    n = max(1, min(int(n or 10), 25))
    try:
        imap = imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT)
    except OSError as e:
        raise MailError("cannot reach Gmail IMAP: %s" % str(e)[:150])
    try:
        typ, _ = imap.login(username, secret)
        if typ != "OK":
            raise MailError("IMAP login rejected")
        imap.select("INBOX", readonly=True)
        typ, data = imap.search(None, "ALL")
        if typ != "OK":
            return []
        ids = data[0].split()
        out = []
        for num in ids[-n:][::-1]:
            typ, msg_data = imap.fetch(num, "(BODY[HEADER.FIELDS (FROM SUBJECT DATE)])")
            if typ != "OK" or not msg_data or not msg_data[0]:
                continue
            raw = msg_data[0][1].decode("utf-8", "replace")
            headers = {}
            for line in raw.splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    headers[k.strip().lower()] = v.strip()
            out.append({
                "from": headers.get("from", "")[:120],
                "subject": headers.get("subject", "")[:160],
                "date": headers.get("date", "")[:60],
            })
        return out
    finally:
        try:
            imap.logout()
        except Exception:
            pass

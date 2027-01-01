"""Invite links by email (decision record 0019), over any SMTP server, with the standard library only.

Off until CENTRAL_SMTP_HOST, CENTRAL_SMTP_USER and CENTRAL_SMTP_PASSWORD are set, and PUBLIC_URL: the link in a mail is
never built from the request's own Host header. The link is still shown once on the page, so a mail that fails loses
nothing. Only invites are mailed, never a password reset. The connection is always encrypted (TLS from the start on port
465, else STARTTLS). The link, the address and the password never reach the log.
"""
import logging
import smtplib
import ssl
from email.message import EmailMessage

from flask import current_app

from . import config, invites

log = logging.getLogger(__name__)

TIMEOUT = 8                          # seconds per network step: the admin's request waits for it
SENT, FAILED, OFF = "sent", "failed", ""

BODY = """Hello,

You have been invited to Central: Auto-Runner. Open this link to set your password and sign in:

%s

The link works once and expires after %d hours. If you did not expect this, ignore this email.
"""


def send_invite(email, raw):
    """Mail the one-time invite link of token `raw` to `email` -> SENT, FAILED or OFF (not set up). Never raises."""
    settings = config.smtp(current_app.config)
    if settings is None:
        return OFF
    try:
        message = EmailMessage()
        message["Subject"] = "Your invite to Central: Auto-Runner"
        message["From"] = settings["sender"]
        message["To"] = email
        message["Auto-Submitted"] = "auto-generated"
        message.set_content(BODY % (invites.link(raw), int(invites.LIFETIME.total_seconds() // 3600)))
        _deliver(settings, message, email)
    except Exception as exc:         # whatever goes wrong, the page still shows the link
        log.warning("an invite email could not be sent: %s", type(exc).__name__)
        return FAILED
    return SENT


def _deliver(settings, message, email):
    context = ssl.create_default_context()
    if settings["port"] == 465:
        server = smtplib.SMTP_SSL(settings["host"], settings["port"], timeout=TIMEOUT, context=context)
    else:
        server = smtplib.SMTP(settings["host"], settings["port"], timeout=TIMEOUT)
    with server:
        if settings["port"] != 465:
            server.starttls(context=context)
        server.login(settings["user"], settings["password"])
        server.send_message(message, to_addrs=[email])

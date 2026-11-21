"""One transactional mail after a paid order. The key stays in the server env.

The HTTPS API is blocked from this server, so mail goes through Resend's SMTP.
"""
import os
import smtplib
from email.message import EmailMessage

HOST = "smtp.resend.com"
FROM = os.environ.get("RESEND_FROM") or "ViraNet <noreply@nvlshop.site>"


def send(to, subject, text, html=None):
    key = (os.environ.get("RESEND_API_KEY") or "").strip()
    if not key or not to:
        return False
    msg = EmailMessage()
    msg["From"] = FROM
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(text)
    if html:
        msg.add_alternative(html, subtype="html")
    try:
        with smtplib.SMTP(HOST, 587, timeout=20) as smtp:
            smtp.starttls()
            smtp.login("resend", key)
            smtp.send_message(msg)
    except Exception:
        return False
    return True

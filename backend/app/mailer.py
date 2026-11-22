"""One transactional mail after a paid order. The key stays in the server env.

The HTTPS API is blocked from this server, so mail goes through Resend's SMTP.
"""
import os
import smtplib
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr

HOST = "smtp.resend.com"
FROM = os.environ.get("RESEND_FROM") or "ViraNet <noreply@nvlshop.site>"


# Total attachment budget per mail (raw bytes, before base64). Seven profiles are ~60 KB.
MAX_ATTACHMENT_BYTES = 2 * 1024 * 1024


def _sender_domain():
    addr = parseaddr(FROM)[1]
    return addr.rpartition("@")[2] or None


def send(to, subject, text, html=None, attachments=None):
    """Send one mail. attachments: [{"filename", "content" (bytes), "content_type"}].

    Layout: multipart/mixed [ multipart/alternative [text, html], attachments... ].
    """
    key = (os.environ.get("RESEND_API_KEY") or "").strip()
    if not key or not to:
        return False
    msg = EmailMessage()
    msg["From"] = FROM
    msg["To"] = to
    msg["Subject"] = subject
    # smtplib does not add these; a missing Date/Message-ID is a spam signal.
    msg["Date"] = formatdate(localtime=False)
    msg["Message-ID"] = make_msgid(domain=_sender_domain())
    reply_to = (os.environ.get("RESEND_REPLY_TO") or "").strip()
    if reply_to and "\n" not in reply_to and "\r" not in reply_to:
        msg["Reply-To"] = reply_to
    msg.set_content(text)
    if html:
        msg.add_alternative(html, subtype="html")
    total = 0
    for item in attachments or []:
        name = str((item or {}).get("filename") or "")
        data = (item or {}).get("content")
        ctype = str((item or {}).get("content_type") or "application/octet-stream")
        if not name or "/" in name or "\\" in name or "\n" in name or "\r" in name:
            return False
        if not isinstance(data, (bytes, bytearray)):
            return False
        total += len(data)
        if total > MAX_ATTACHMENT_BYTES:
            return False
        maintype, _, subtype = ctype.partition("/")
        msg.add_attachment(bytes(data), maintype=maintype or "application",
                           subtype=subtype or "octet-stream", filename=name)
    try:
        with smtplib.SMTP(HOST, 587, timeout=20) as smtp:
            smtp.starttls()
            smtp.login("resend", key)
            smtp.send_message(msg)
    except Exception:
        return False
    return True

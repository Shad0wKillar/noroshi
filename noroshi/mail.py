"""One email per failure episode, retried until the SMTP server accepts it."""
import os
import smtplib
import ssl
import time
import uuid
from datetime import datetime, timezone
from email.message import EmailMessage

from .store import transaction


def send(row):
    env = os.environ
    username = env.get("KA_SMTP_USER") or env.get("Sender")
    sender = env.get("KA_FROM") or username
    recipient = env.get("KA_TO") or env.get("Receiver")
    if not sender or not recipient:
        raise ValueError("set KA_TO and KA_FROM or KA_SMTP_USER")
    msg = EmailMessage()
    msg["From"], msg["To"] = sender, recipient
    msg["Subject"] = f"Keep-alive failed: {row['name']}"
    when = datetime.fromtimestamp(row["created"], timezone.utc).isoformat()
    msg.set_content(f"Job: {row['name']}\nDetected: {when}\nReason: {row['reason']}\n")
    host = env.get("KA_SMTP_HOST", "smtp.gmail.com")
    port = int(env.get("KA_SMTP_PORT", "587"))
    with smtplib.SMTP(host, port, timeout=15) as smtp:
        smtp.starttls(context=ssl.create_default_context())
        if username:
            password = env.get("KA_SMTP_PASSWORD") or env.get("SMTP")
            if not password:
                raise ValueError("missing SMTP password")
            smtp.login(username, password)
        smtp.send_message(msg)


def deliver(db, transport=send):
    while True:
        token = uuid.uuid4().hex
        with transaction(db):
            row = db.execute("SELECT * FROM alerts WHERE lease<=? ORDER BY id LIMIT 1",
                             (time.time(),)).fetchone()
            if not row:
                return
            db.execute("UPDATE alerts SET lease=?,token=?,attempts=attempts+1 WHERE id=?",
                       (time.time()+120, token, row["id"]))
        try:
            transport(row)
        except Exception:
            db.execute("UPDATE alerts SET lease=0 WHERE id=? AND token=?", (row["id"], token))
            raise
        db.execute("DELETE FROM alerts WHERE id=? AND token=?", (row["id"], token))

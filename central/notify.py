"""Deliver queued notifications (webhook, e-mail) with retries. The queue lives in the database, so a restart
or an outage of the mail server loses nothing."""
import json
import logging
import smtplib
import time
import urllib.request
from email.message import EmailMessage

from .db import jloads, org_settings

log = logging.getLogger("central.notify")
MAX_ATTEMPTS = 6


def _post_webhook(url, payload):
    req = urllib.request.Request(url, json.dumps(payload).encode(), {"Content-Type": "application/json",
                                                                   "User-Agent": "aed-central"})
    with urllib.request.urlopen(req, timeout=10) as r:
        if r.status >= 300:
            raise OSError("webhook answered %d" % r.status)


def _send_mail(smtp, to, payload):
    if not smtp.get("host"):
        raise OSError("SMTP is not configured on the server")
    m = EmailMessage()
    m["From"], m["To"] = smtp.get("from") or "aed-central@localhost", ", ".join(to)
    m["Subject"] = "[%s] %s: %s - %s" % (payload["severity"].upper(), payload["kind"], payload["site"] + "/" + payload["cabinet"],
                                         payload["title"])
    m.set_content("%s\n\n%s\n\nCabinet: %s / %s\nState: %s" % (payload["title"], payload["detail"], payload["site"],
                                                              payload["cabinet"], payload["state"]))
    with smtplib.SMTP(smtp["host"], smtp.get("port", 587), timeout=15) as s:
        if smtp.get("starttls", True):
            s.starttls()
        if smtp.get("user"):
            s.login(smtp["user"], smtp.get("password", ""))
        s.send_message(m)


def deliver_pending(db, smtp=None, now=None, webhook=_post_webhook, mail=_send_mail):
    """Try every due notification once. Returns the number delivered."""
    now = now or time.time()
    sent = 0
    for n in db.q("SELECT * FROM notifications WHERE state='pending' AND next_try<=? ORDER BY id LIMIT 50", (now,)):
        payload = jloads(n["payload_json"])
        cfg = org_settings(db, n["org_id"])["notify"]
        try:
            if n["channel"] == "webhook":
                webhook(cfg["webhook_url"], payload)
            else:
                mail(smtp or {}, cfg["emails"], payload)
            db.run("UPDATE notifications SET state='sent', sent_at=?, attempts=attempts+1, error='' WHERE id=?",
                   (now, n["id"]))
            sent += 1
        except Exception as e:
            attempts = n["attempts"] + 1
            state = "failed" if attempts >= MAX_ATTEMPTS else "pending"
            log.warning("notification %s failed (%s)", n["id"], e)
            db.run("UPDATE notifications SET state=?, attempts=?, error=?, next_try=? WHERE id=?",
                   (state, attempts, str(e)[:200], now + min(3600, 60 * 2 ** attempts), n["id"]))
    return sent

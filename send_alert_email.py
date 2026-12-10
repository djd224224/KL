#!/usr/bin/env python3
"""Send a one-off alert email using the ALERT_EMAIL_* env vars (the same
ones bq_retention_guard.py uses). Recipient falls back to the sender when
ALERT_EMAIL_TO is unset.

Usage: python send_alert_email.py SUBJECT [BODY] [HTML_FILE]

With HTML_FILE (wave_alert.py's pages, 2026-12-07) the email carries BODY as
its plain part and the file as its HTML part; without it, BODY alone, as
before.
"""
import os
import re
import smtplib
import sys
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText


def build(subject: str, body: str, html: str = None):
    """The message: BODY as plain text, or plain + HTML alternatives."""
    if html:
        msg = MIMEMultipart("alternative")
        msg.attach(MIMEText(body, "plain", "utf-8"))
        msg.attach(MIMEText(html, "html", "utf-8"))
    else:
        msg = MIMEText(body)
    msg["Subject"] = subject
    return msg


USAGE = "usage: send_alert_email.py SUBJECT [BODY] [HTML_FILE]"
# A flag where the subject goes is a person asking for usage, never an email
# (2026-12-09: "python send_alert_email.py --help" sent Jack an email with the
# subject "--help" and no body on 12/06).
FLAG_RX = re.compile(r"^--?[A-Za-z][\w-]*$")


def main() -> None:
    if len(sys.argv) >= 2 and sys.argv[1] in ("-h", "--help"):
        print(USAGE)
        return
    if len(sys.argv) < 2 or FLAG_RX.match(sys.argv[1]):
        sys.exit(USAGE)
    frm = os.environ.get("ALERT_EMAIL_FROM", "")
    pw = os.environ.get("ALERT_EMAIL_PASSWORD", "")
    to = os.environ.get("ALERT_EMAIL_TO", "") or frm
    if not frm or not pw:
        sys.exit("ALERT_EMAIL_FROM / ALERT_EMAIL_PASSWORD not configured")
    html = None
    if len(sys.argv) > 3 and sys.argv[3]:
        with open(sys.argv[3], encoding="utf-8") as fh:
            html = fh.read()
    msg = build(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "", html)
    msg["From"] = frm
    msg["To"] = to
    recipients = [r.strip() for r in to.split(",") if r.strip()]
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=15) as server:
        server.login(frm, pw)
        server.sendmail(frm, recipients, msg.as_string())
    print(f"alert sent to {to}")


if __name__ == "__main__":
    main()

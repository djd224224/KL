#!/usr/bin/env python3
"""alert_email_check.py -- does the box's alert email sign-in still work?

Every email and text alert on the box signs in to Gmail with one app password
(ALERT_EMAIL_FROM / ALERT_EMAIL_PASSWORD). On 2026-12-27 16:33 ET a Google
password change cancelled it: every alert failed from that minute, the email
saying the phone link was down included, and nothing said so for 3 hours
(Jack 2026-12-28: "Ensure there are no issues communicating between mobile
and Claude and desktop going forward"). The hourly remote_control_check.ps1
runs this, so a dead sign-in is on record within the hour and the all-clear
says how long the alerts were dark.

    python alert_email_check.py      # signs in and out; sends nothing

Exit 0 = the sign-in works; 3 = Gmail refused it on every try (a new app
password is needed); 4 = Gmail could not be reached (network: says nothing
about the password); 2 = the two settings are not there. One line on stdout,
never the password.

The settings are read from the user's environment in the registry first, the
process environment second: the registry is what a job started fresh will
get, and a long-lived process can still hold the password from before a
change.
"""
from __future__ import annotations

import os
import smtplib
import sys
import time
from typing import Callable, Tuple

HOST, PORT = "smtp.gmail.com", 465


def setting(name: str) -> str:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            v = str(winreg.QueryValueEx(k, name)[0] or "")
            if v:
                return v
    except Exception:
        pass
    return os.environ.get(name, "")


def _why(e: BaseException) -> str:
    return f"{type(e).__name__}: {e}".replace("\n", " ")[:160]


def probe(frm: str, pw: str, smtp: Callable = smtplib.SMTP_SSL, timeout: int = 15) -> Tuple[str, str]:
    """One sign-in. ("ok" | "refused" | "unreachable", why). Refused = Gmail
    was reached and turned the sign-in down: its 535, or the connection it
    drops at the sign-in step (what the cancelled password looked like on
    12/27: EHLO answered, then "Connection unexpectedly closed")."""
    try:
        server = smtp(HOST, PORT, timeout=timeout)
    except Exception as e:
        return "unreachable", _why(e)
    try:
        try:
            server.login(frm, pw)
        except (smtplib.SMTPAuthenticationError, smtplib.SMTPServerDisconnected) as e:
            return "refused", _why(e)
        except Exception as e:
            return "unreachable", _why(e)
        return "ok", ""
    finally:
        try:
            server.quit()
        except Exception:
            pass


def check(frm: str, pw: str, tries: int = 2, wait_s: float = 10.0, smtp: Callable = smtplib.SMTP_SSL,
          sleep: Callable = time.sleep) -> Tuple[str, str]:
    """Refused only when every try is refused: one dropped connection is not
    a dead password. Ok as soon as one try signs in."""
    seen = []
    for i in range(tries):
        if i:
            sleep(wait_s)
        state, why = probe(frm, pw, smtp=smtp)
        if state == "ok":
            return "ok", ""
        seen.append((state, why))
    if all(s == "refused" for s, _ in seen):
        return "refused", seen[-1][1]
    return "unreachable", next(w for s, w in seen if s == "unreachable")


def main() -> int:
    frm, pw = setting("ALERT_EMAIL_FROM"), setting("ALERT_EMAIL_PASSWORD")
    if not frm or not pw:
        print("not set: ALERT_EMAIL_FROM / ALERT_EMAIL_PASSWORD")
        return 2
    state, why = check(frm, pw)
    print(state + (f": {why}" if why else ""))
    return {"ok": 0, "refused": 3}.get(state, 4)


if __name__ == "__main__":
    sys.exit(main())

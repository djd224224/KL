"""os.replace that waits out a reader holding the target open (Windows).

On Windows, os.replace(tmp, dst) fails with PermissionError ([WinError 5] access denied, or
[WinError 32] sharing violation) while another process has dst open: the bot reads
post_vote_dead_books.json every cycle, and the wave dashboards read it and last_scan.json.
By 2026-11-25 the wave relight task had lost 40 list writes that way (39 in a wave's tune,
3 in its scan, 1 in datefix, plus 3 last_scan.json swaps), each one a wave pass that wrote
nothing until the next pass 15 minutes later; the 11/25 elections budget raise failed its
first write on one. Jack 2026-11-25: "Yes, add the retry".

A reader holds the file for milliseconds, so a short retry clears it; a file still locked
after TRIES x WAIT_S (~10 s) raises as before.
"""
from __future__ import annotations

import os
import time

TRIES = 40
WAIT_S = 0.25


def replace_retry(src: str, dst: str, tries: int = TRIES, wait: float = WAIT_S, sleep=time.sleep) -> int:
    """os.replace(src, dst), retried on PermissionError up to `tries` times `wait` s apart.
    Returns how many retries it took (0 = first try); re-raises the last error."""
    for i in range(max(1, tries)):
        try:
            os.replace(src, dst)
            return i
        except PermissionError:
            if i >= tries - 1:
                raise
            sleep(wait)
    return 0

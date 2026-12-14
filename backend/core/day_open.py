"""day_open.py — opening references for ES and OB when the backend starts after
09:15. The real reference is the 09:15 candle open, which the boot backfill brings
in from Kite a few minutes after start. Until then Zerodha's official day open is
used as a stand-in, and it is kept only if no 09:15 candle ever arrives."""

import threading
import time as _time
from datetime import date, datetime, time as dtime
from typing import Dict, Iterable

from backend.core.broker import broker

# The backend counts as a late start if it booted at/after 09:16 today: its own
# candles then begin mid-session, so their first open is not the day's open.
LATE_START_FROM = dtime(9, 16)
OPEN_BUCKET_END = dtime(9, 20)   # the 09:15 five-minute candle ends here
_BOOT_AT = datetime.now()


def started_late() -> bool:
    return _BOOT_AT.date() == date.today() and _BOOT_AT.time() >= LATE_START_FROM


def backfill_done() -> bool:
    """True once the boot backfill has loaded Kite's 5-min history, which holds the
    real 09:15 candle (the same open a full-day run builds from ticks)."""
    from backend.core.backfill import get_status
    return bool(get_status().get("finished"))


_lock  = threading.Lock()
_day   = None
_opens: Dict[str, float] = {}
_last_try = 0.0
RETRY_SEC = 30      # wait between attempts for tokens still missing
BATCH     = 500     # instruments per Kite ohlc call


def day_opens(tokens: Iterable[str]) -> Dict[str, float]:
    """{token: today's open} for the given tokens. Fetched once per day in batches;
    tokens still missing are retried at most every RETRY_SEC. Never raises."""
    global _day, _last_try
    with _lock:
        today = date.today()
        if _day != today:
            _day, _last_try = today, 0.0
            _opens.clear()
        missing = [str(t) for t in tokens if str(t) not in _opens]
        if missing and _time.time() - _last_try >= RETRY_SEC:
            _last_try = _time.time()
            try:
                kite = broker.kite()
                for i in range(0, len(missing), BATCH):
                    for tok, d in kite.ohlc(missing[i:i + BATCH]).items():
                        o = (d.get("ohlc") or {}).get("open")
                        if o and o > 0:
                            _opens[str(tok)] = float(o)
                print(f"[DAY-OPEN] Zerodha day opens loaded: {len(_opens)}")
            except Exception as e:
                print(f"[DAY-OPEN] Zerodha day-open fetch failed: {e}")
        return {str(t): _opens[str(t)] for t in tokens if str(t) in _opens}

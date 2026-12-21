"""kite_subscription.py — Reminder before the Kite Connect subscription runs out.

When the paid Kite Connect app subscription lapses, Zerodha rejects the API
key ("Invalid `api_key`") and nothing can sign in or trade -- that happened
on 21 Dec 2026. Zerodha's API has no call that returns the subscription end
date, so it is recorded here (DATA_DIR/kite_subscription.json) and updated
from the reminder itself after each renewal.

From REMIND_DAYS before the end date, a warning appears on every dashboard
(the alerts banner). Dismissing it hides it for the rest of that day only.
On or after the end date it turns critical.
"""

import json
import os
import threading
from datetime import date, timedelta

from backend.core.clock import now_ist
from backend.storage.data_dir import DATA_DIR

ALERT_KEY = "kite_subscription"
REMIND_DAYS = 7
PERIOD_DAYS = 30                    # one paid month, used to suggest the next end date
CHECK_SEC = 600
_PATH = os.path.join(DATA_DIR, "kite_subscription.json")
# Renewed 21 Dec 2026 at 09:04 IST; first end date assumed one month on.
_DEFAULT = {"expires": "2027-01-20", "renewed": "2026-12-21"}

_lock = threading.Lock()
_dismissed_on = None                # date the warning was last dismissed


def _load() -> dict:
    try:
        with open(_PATH, encoding="utf-8") as f:
            d = json.load(f)
        date.fromisoformat(d["expires"])
        return d
    except Exception:
        return dict(_DEFAULT)


def status() -> dict:
    d = _load()
    exp = date.fromisoformat(d["expires"])
    left = (exp - now_ist().date()).days
    return {"expires": exp.isoformat(), "renewed": d.get("renewed"), "days_left": left,
            "remind_from": (exp - timedelta(days=REMIND_DAYS)).isoformat(),
            "due": left <= REMIND_DAYS,
            "suggested_next": (max(exp, now_ist().date()) + timedelta(days=PERIOD_DAYS)).isoformat()}


def set_expiry(expires: str) -> dict:
    """Record the new end date after a renewal and clear the reminder."""
    global _dismissed_on
    exp = date.fromisoformat(expires)
    with _lock:
        tmp = _PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"expires": exp.isoformat(), "renewed": now_ist().date().isoformat()}, f)
        os.replace(tmp, _PATH)
        _dismissed_on = None
    check()
    return status()


def dismissed():
    """The user closed the warning: keep it hidden until tomorrow (not when expired)."""
    global _dismissed_on
    _dismissed_on = now_ist().date()


def check():
    from backend.core.alerts import raise_alert, clear_alert
    s = status()
    if not s["due"]:
        clear_alert(ALERT_KEY)
        return
    left, exp = s["days_left"], date.fromisoformat(s["expires"])
    when = exp.strftime("%a %d %b")
    if left < 0:
        raise_alert(ALERT_KEY, f"Kite Connect subscription ended on {when}: Zerodha login and trading "
                               f"stop until it is renewed at developers.kite.trade", "critical")
        return
    if _dismissed_on == now_ist().date():
        return
    days = "today" if left == 0 else "tomorrow" if left == 1 else f"in {left} days"
    raise_alert(ALERT_KEY, f"Kite Connect subscription ends {days} ({when}). Renew it at "
                           f"developers.kite.trade, then save the new end date here", "warning")


def _loop():
    import time
    while True:
        try:
            check()
        except Exception as e:
            print(f"[KITE-SUB] {e}")
        time.sleep(CHECK_SEC)


def start():
    threading.Thread(target=_loop, daemon=True, name="KiteSubscription").start()

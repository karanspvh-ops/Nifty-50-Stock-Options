"""ist_clock.py — pin this process's local clock to India Standard Time.

The strategies follow Indian market hours (09:15–15:30 IST) and read the time with
datetime.now(). Pinning the process to IST means they run on India time whatever
time zone the laptop is set to (for example UAE while travelling). Imported first
in backend/main.py.
"""

import os
import time
from datetime import datetime, timedelta, timezone

IST_TZ = "IST-5:30"          # C runtime TZ format: name, then offset from UTC reversed
_IST   = timezone(timedelta(hours=5, minutes=30))


def pin_ist() -> None:
    os.environ["TZ"] = IST_TZ
    try:
        if hasattr(time, "tzset"):          # Linux / macOS
            time.tzset()
        else:                               # Windows: tell the C runtime to re-read TZ
            import ctypes
            ctypes.cdll.ucrtbase._tzset()
    except Exception as e:
        print(f"[CLOCK] Could not pin IST: {e}")
    drift = abs((datetime.now() - datetime.now(_IST).replace(tzinfo=None)).total_seconds())
    if drift > 60:
        print(f"[CLOCK] WARNING: local clock is {drift / 60:.0f} min off IST - strategy times will be wrong")
    else:
        print(f"[CLOCK] Running on IST ({datetime.now():%H:%M:%S}), whatever the laptop's time zone")


pin_ist()

"""
market_state.py — Thread-safe in-memory store for all live market data.

Single global instance (MarketState) shared across:
  - Tick engine (writer)
  - Candle builder (writer)
  - Trading logic (reader)
  - FastAPI WebSocket relay (reader)

No Redis required — pure Python threading.Lock().
"""

import threading
from datetime import datetime
from typing import Dict, List, Optional


class MarketState:
    def __init__(self):
        self._lock = threading.Lock()

        # token → latest tick
        # {"ltp": float, "volume": int, "timestamp": datetime, "prev_close": float}
        self._ticks: Dict[str, dict] = {}

        # token → callable(token, ltp) — called on every tick for that token
        self._tick_callbacks: Dict[str, object] = {}
        self._depth: Dict[str, tuple] = {}       # token -> (bid, ask, monotonic time) from FULL ticks

        # token → {"pct_change": float, "direction": "up"/"down"/"flat"}
        self._stock_moves: Dict[str, dict] = {}

        # sector → {"pct_change": float, "direction": str, "stocks": [...]}
        self._sector_moves: Dict[str, dict] = {}

        # token → list of completed 5-min candles (max 100 kept in memory)
        # Each candle: {"ts": str, "open": f, "high": f, "low": f, "close": f, "volume": int}
        self._candles: Dict[str, List[dict]] = {}

        # Real-time 1-min candle builder (built from WebSocket ticks, not Kite polling)
        # _rt_forming:  token → current in-progress candle (not yet closed)
        #               {"date": datetime, "open", "high", "low", "close", "volume", "_vol_start"}
        # _rt_candles:  token → list of closed 1-min candles (max 100 per token)
        #               {"date": datetime, "open", "high", "low", "close", "volume"}
        self._rt_forming: Dict[str, dict] = {}
        self._rt_candles: Dict[str, List[dict]] = {}

        # Global feed health
        self._feed_connected: bool = False
        self._feed_last_tick: Optional[datetime] = None
        self._feed_error: Optional[str] = None

        # Trading halt flag (set by portfolio SL or feed disconnect)
        self._trading_halted: bool = False
        self._halt_day = None          # date of a halt_trading() halt; None = feed halt
        self._halt_reason: str = ""

        # Trade WebSocket push bridge — market_router registers queues here
        self._trade_queues: list = []
        self._trade_loop  = None
        self._tq_lock     = threading.Lock()

    # ── Tick updates ──────────────────────────────────────────────────────────

    def update_tick(self, token: str, ltp: float, volume: int,
                    prev_close: float, timestamp: datetime):
        cb = None
        with self._lock:
            self._ticks[token] = {
                "ltp":        ltp,
                "volume":     volume,
                "prev_close": prev_close,
                "timestamp":  timestamp,
            }
            self._feed_last_tick = timestamp

            # Compute % move
            if prev_close and prev_close > 0:
                pct = round(((ltp - prev_close) / prev_close) * 100, 2)
                self._stock_moves[token] = {
                    "pct_change": pct,
                    "direction":  "up" if pct > 0 else ("down" if pct < 0 else "flat"),
                    "ltp":        ltp,
                }

            # Build real-time 1-min candle from this tick
            self._update_1m_candle(token, ltp, volume, timestamp)

            cb = self._tick_callbacks.get(token)

        # Call outside lock to avoid deadlock — callbacks must be lightweight
        if cb:
            try:
                cb(token, ltp)
            except Exception:
                pass

    def _update_1m_candle(self, token: str, ltp: float, vol_cumulative: int, ts: datetime):
        """Build real-time 1-min OHLCV candles from WebSocket ticks.

        Called under self._lock on every tick. vol_cumulative is the day's
        cumulative volume_traded from Zerodha — delta vs candle start = bar volume.
        """
        minute = ts.replace(second=0, microsecond=0)
        cur    = self._rt_forming.get(token)

        if cur is None:
            self._rt_forming[token] = {
                "date": minute, "open": ltp, "high": ltp, "low": ltp, "close": ltp,
                "volume": 0, "_vol_start": vol_cumulative,
            }
            return

        if minute > cur["date"]:
            # Minute boundary crossed — close the forming candle
            closed = {
                "date":   cur["date"],
                "open":   cur["open"],
                "high":   cur["high"],
                "low":    cur["low"],
                "close":  cur["close"],
                "volume": max(vol_cumulative - cur["_vol_start"], 0),
            }
            hist = self._rt_candles.setdefault(token, [])
            hist.append(closed)
            if len(hist) > 100:
                self._rt_candles[token] = hist[-100:]
            # Start fresh forming candle for the new minute
            self._rt_forming[token] = {
                "date": minute, "open": ltp, "high": ltp, "low": ltp, "close": ltp,
                "volume": 0, "_vol_start": vol_cumulative,
            }
        else:
            # Same minute — update OHLCV
            cur["high"]   = max(cur["high"],  ltp)
            cur["low"]    = min(cur["low"],   ltp)
            cur["close"]  = ltp
            cur["volume"] = max(vol_cumulative - cur["_vol_start"], 0)

    def register_tick_callback(self, token: str, fn) -> None:
        with self._lock:
            self._tick_callbacks[token] = fn

    def unregister_tick_callback(self, token: str) -> None:
        with self._lock:
            self._tick_callbacks.pop(token, None)

    # ── Real-time 1-min candles ───────────────────────────────────────────────

    def get_1m_candles(self, token: str, include_forming: bool = True) -> List[dict]:
        """Return tick-built 1-min candles for today.

        include_forming=True (default): appends the current in-progress candle
        so callers always see the freshest close/high/low, not a 60-second-stale
        snapshot from a historical API call.
        """
        from datetime import date as _date
        today = _date.today()
        with self._lock:
            closed = [c for c in self._rt_candles.get(token, [])
                      if c["date"].date() == today]
            if include_forming:
                cur = self._rt_forming.get(token)
                if cur and cur["date"].date() == today:
                    closed = closed + [{
                        "date":   cur["date"],
                        "open":   cur["open"],
                        "high":   cur["high"],
                        "low":    cur["low"],
                        "close":  cur["close"],
                        "volume": cur["volume"],
                    }]
            return closed

    def seed_1m_candles(self, token: str, candles: list):
        """One-time backfill from Kite historical data (called at scan start
        for stocks not yet seen by the tick engine today).
        No-op if tick-built history already exists for this token."""
        with self._lock:
            if self._rt_candles.get(token):
                return  # tick data already flowing — don't overwrite
            self._rt_candles[token] = list(candles)[-100:]

    def update_depth(self, token: str, bid: Optional[float], ask: Optional[float]) -> None:
        """Best bid/ask from a FULL-mode tick (option contracts)."""
        import time as _t
        with self._lock:
            self._depth[token] = (bid, ask, _t.monotonic())

    def get_bid_ask(self, token: str, max_age: float = 3.0):
        """(bid, ask) from the live feed if a FULL tick arrived within max_age s, else None."""
        import time as _t
        with self._lock:
            d = self._depth.get(str(token)) if token is not None else None
        if not d or _t.monotonic() - d[2] > max_age:
            return None
        return d[0], d[1]

    def get_tick(self, token: str) -> Optional[dict]:
        with self._lock:
            return self._ticks.get(token)

    def get_ltp(self, token: str) -> Optional[float]:
        with self._lock:
            t = self._ticks.get(token)
            return t["ltp"] if t else None

    def get_all_ticks(self) -> Dict[str, dict]:
        with self._lock:
            return dict(self._ticks)

    def get_stock_move(self, token: str) -> Optional[dict]:
        with self._lock:
            return self._stock_moves.get(token)

    def get_all_stock_moves(self) -> Dict[str, dict]:
        with self._lock:
            return dict(self._stock_moves)

    # ── Sector moves ──────────────────────────────────────────────────────────

    def update_sector_moves(self, sector_data: Dict[str, dict]):
        """Called by sector scanner every tick batch."""
        with self._lock:
            self._sector_moves = sector_data

    def get_sector_moves(self) -> Dict[str, dict]:
        with self._lock:
            return dict(self._sector_moves)

    def get_top_sector(self) -> Optional[dict]:
        """Return the sector with highest absolute % move."""
        with self._lock:
            if not self._sector_moves:
                return None
            return max(
                self._sector_moves.items(),
                key=lambda x: abs(x[1].get("pct_change", 0))
            )

    # ── Candles ───────────────────────────────────────────────────────────────

    def push_candle(self, token: str, candle: dict):
        with self._lock:
            if token not in self._candles:
                self._candles[token] = []
            self._candles[token].append(candle)
            # Keep last 260 candles per stock (enough for EMA200 + headroom)
            if len(self._candles[token]) > 260:
                self._candles[token] = self._candles[token][-260:]

    def seed_candles(self, token: str, candles: list):
        """Bulk-load historical candles (backfill). Replaces existing history."""
        with self._lock:
            self._candles[token] = list(candles)[-260:]

    def get_candles(self, token: str, n: int = 50) -> List[dict]:
        with self._lock:
            return list(self._candles.get(token, []))[-n:]

    def get_latest_candle(self, token: str) -> Optional[dict]:
        with self._lock:
            candles = self._candles.get(token, [])
            return candles[-1] if candles else None

    # ── Feed health ───────────────────────────────────────────────────────────

    def set_feed_connected(self, connected: bool, error: str = ""):
        with self._lock:
            self._feed_connected = connected
            self._feed_error     = error if not connected else ""
            if not connected:
                # Critical: halt all trading on feed loss (keeping the reason of a
                # kill-switch / loss-limit halt that is already in force)
                if not self._own_halt_today():
                    self._trading_halted = True
                    self._halt_reason    = f"Feed disconnected: {error or 'unknown'}"
                    self._halt_day       = None

    def _own_halt_today(self) -> bool:
        """A halt set today by halt_trading() (kill switch, loss limit), not by the feed."""
        return self._trading_halted and self._halt_day == datetime.now().date()

    def set_feed_reconnected(self):
        """Lifts a halt caused by the feed. A kill-switch / loss-limit halt set
        today stays until it is resumed by hand; one from an earlier day ends."""
        with self._lock:
            self._feed_connected  = True
            self._feed_error      = ""
            if not self._own_halt_today():
                self._trading_halted  = False
                self._halt_reason     = ""
                self._halt_day        = None

    def is_feed_connected(self) -> bool:
        with self._lock:
            return self._feed_connected

    def get_feed_health(self) -> dict:
        with self._lock:
            return {
                "connected":  self._feed_connected,
                "last_tick":  str(self._feed_last_tick) if self._feed_last_tick else None,
                "error":      self._feed_error,
            }

    # ── Trading halt ──────────────────────────────────────────────────────────

    def halt_trading(self, reason: str):
        with self._lock:
            self._trading_halted = True
            self._halt_reason    = reason
            self._halt_day       = datetime.now().date()

    def resume_trading(self):
        with self._lock:
            if self._feed_connected:
                self._trading_halted = False
                self._halt_reason    = ""

    def is_trading_halted(self) -> bool:
        with self._lock:
            return self._trading_halted

    def get_halt_reason(self) -> str:
        with self._lock:
            return self._halt_reason

    # ── Trade WS push bridge ──────────────────────────────────────────────────

    def register_trade_queue(self, loop, q) -> None:
        with self._tq_lock:
            self._trade_loop = loop
            if q not in self._trade_queues:
                self._trade_queues.append(q)

    def unregister_trade_queue(self, q) -> None:
        with self._tq_lock:
            if q in self._trade_queues:
                self._trade_queues.remove(q)

    def push_trade_update(self, payload: dict) -> None:
        """Thread-safe: push a trade tick payload to all connected WS clients.
        Called from Zerodha tick callback thread — must be fast."""
        with self._tq_lock:
            if not self._trade_queues or self._trade_loop is None:
                return
            queues = list(self._trade_queues)
            loop   = self._trade_loop
        for q in queues:
            try:
                loop.call_soon_threadsafe(q.put_nowait, payload)
            except Exception:
                pass

    def get_status(self) -> dict:
        with self._lock:
            return {
                "feed_connected":  self._feed_connected,
                "trading_halted":  self._trading_halted,
                "halt_reason":     self._halt_reason,
                "stocks_tracked":  len(self._ticks),
                "last_tick":       str(self._feed_last_tick) if self._feed_last_tick else None,
            }


# ── Global singleton ──────────────────────────────────────────────────────────
market = MarketState()

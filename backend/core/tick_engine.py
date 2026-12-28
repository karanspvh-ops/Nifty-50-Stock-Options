"""
tick_engine.py — Zerodha KiteTicker real-time feed manager.

Streams live ticks for the full NIFTY200 stock universe (and, on demand,
ATM option contracts) via Kite's WebSocket. Pushes every tick into
MarketState + the candle builder, and recomputes sector momentum every
few seconds.

Requires a valid Zerodha access token (broker.has_token()). If the feed
drops, trading halts immediately (no blind trades); KiteTicker auto-reconnects.

Watchdog: KiteTicker's own retries give up after ~50 attempts, and Zerodha
refuses ticker connections (403) for a while early in the morning even with
a valid token. So if the feed stays down for WATCHDOG_DOWN_SEC, the ticker is
rebuilt from scratch with the current token, every WATCHDOG_RETRY_SEC, until
it connects -- an early start can never leave the desk without a feed at 9:15.

Silent feed: after an internet drop the connection can stay "open" while no
price arrives, with no close or error event (22 Dec 2026: ES sat on frozen
prices for its whole entry window). In market hours, ~230 liquid stocks are
never all quiet, so SILENT_SEC without one tick halts trading, raises an alert
and rebuilds the ticker, backing off while it stays silent.
"""

import os, sys, time, threading
from datetime import datetime, time as dtime

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

from kiteconnect import KiteTicker
from twisted.internet import reactor

from backend.core.market_state   import market
from backend.core.candle_builder import process_tick
from backend.core.stock_universe import (
    get_stocks_for_index, get_meta, get_sectors_for_index, get_stocks_in_sector,
)
from backend.core.settings_manager import get_active_index
from backend.core.broker import broker

SECTOR_UPDATE_INTERVAL = 5      # seconds between sector aggregation
WATCHDOG_DOWN_SEC  = 120        # feed down this long -> rebuild the ticker
WATCHDOG_RETRY_SEC = 120        # then at most one rebuild per this interval
WATCHDOG_TICK_SEC  = 5
SILENT_SEC         = 30         # market hours, "connected" but no tick at all -> rebuild
SILENT_MAX_GAP_SEC = 120        # repeated silent rebuilds back off up to this
MARKET_OPEN, MARKET_END = dtime(9, 15), dtime(15, 29)
ALERT_KEY          = "price_feed"


class TickEngine:
    def __init__(self):
        self._kws: KiteTicker = None
        self._running:   bool = False
        self._sector_thread: threading.Thread = None
        self._subscribed_tokens: list = []     # ints
        self._option_meta: dict = {}           # token(str) -> {symbol, name}
        self._down_since = None                # monotonic time the feed went down (None = up)
        self._last_rebuild = 0.0
        self._watchdog_thread: threading.Thread = None
        self._last_tick_mono = 0.0             # monotonic time of the last price from the current ticker
        self._connected_mono = 0.0             # ... and of its last (re)connect
        self._silent_tries   = 0
        self._alerted        = False
        self.market_closed_on = None           # date the cloud collector reported an exchange holiday

    # ── Token list ────────────────────────────────────────────────────────────
    def _stock_tokens(self) -> list:
        # Stream the full F&O-tradable universe (NIFTY 200 + extras = ~211 stocks).
        stocks = get_stocks_for_index("FNO")
        toks = []
        for s in stocks:
            try:
                toks.append(int(s["token"]))
            except (ValueError, TypeError):
                pass
        return toks

    # ── KiteTicker callbacks ──────────────────────────────────────────────────
    def _on_connect(self, ws, response):
        if self._kws is not None and ws is not self._kws:
            try:
                ws.close()                      # a ticker the watchdog replaced came back late
            except Exception:
                pass
            return
        toks = self._stock_tokens()
        self._subscribed_tokens = toks
        ws.subscribe(toks)
        ws.set_mode(ws.MODE_QUOTE, toks)   # QUOTE: ltp + ohlc + volume

        # Re-subscribe every dynamically-added option/index token too -- this fires
        # on EVERY reconnect (including after the machine wakes from sleep, not just
        # the first connect), and previously only the base stock universe came back.
        # Found via the NIFTY collector's index candles silently going stale after a
        # laptop-sleep reconnect on 3 Sep while everything else (stocks, ES/OB) kept
        # working fine -- this was the actual cause, not the collector itself.
        if self._option_meta:
            opt_toks = [int(t) for t in self._option_meta.keys()]
            ws.subscribe(opt_toks)
            ws.set_mode(ws.MODE_FULL, opt_toks)   # FULL: includes the 5-level order book
            print(f"[TICK ENGINE] Re-subscribed {len(opt_toks)} option/index contracts after (re)connect.")

        market.set_feed_reconnected()
        self._down_since = None
        self._connected_mono = time.monotonic()
        print(f"[TICK ENGINE] Connected. Subscribed to {len(toks)} stocks.")

    def _on_ticks(self, ws, ticks):
        if self._kws is not None and ws is not self._kws:
            return                              # a ticker the watchdog already replaced
        ts = datetime.now()
        if ticks:
            self._last_tick_mono = time.monotonic()
        for tk in ticks:
            try:
                token = str(tk.get("instrument_token", ""))
                ltp   = float(tk.get("last_price", 0))          # already in ₹
                vol   = int(tk.get("volume_traded", 0) or 0)
                ohlc  = tk.get("ohlc") or {}
                prev_close = float(ohlc.get("close", 0) or 0)   # prev-day close
                if not token or ltp <= 0:
                    continue
                meta   = get_meta(token)
                symbol = meta.get("symbol") or self._option_meta.get(token, {}).get("symbol") or token
                market.update_tick(token, ltp, vol, prev_close, ts)
                depth = tk.get("depth")
                if depth:
                    buys, sells = depth.get("buy") or [], depth.get("sell") or []
                    bid = float(buys[0]["price"]) if buys and buys[0].get("price") else None
                    ask = float(sells[0]["price"]) if sells and sells[0].get("price") else None
                    market.update_depth(token, bid, ask)
                process_tick(token, symbol, ltp, vol, ts)
            except Exception as e:
                print(f"[TICK ENGINE] tick parse error: {e}")

    def _on_order_update(self, ws, data):
        # Zerodha pushes every order status change here; the balance moves on
        # these, so refresh the account straight away.
        from backend.core.account_monitor import account_monitor
        from backend.execution.live_orders import on_order_update
        on_order_update(data)
        account_monitor.poke()

    def _on_close(self, ws, code, reason):
        if ws is not self._kws:
            return                              # a ticker the watchdog already replaced
        print(f"[TICK ENGINE] WebSocket closed: {code} {reason}")
        market.set_feed_connected(False, f"closed: {reason}")
        if self._down_since is None:
            self._down_since = time.monotonic()

    def _on_error(self, ws, code, reason):
        if ws is not self._kws:
            return
        print(f"[TICK ENGINE] WebSocket error: {code} {reason}")
        market.set_feed_connected(False, f"error: {reason}")
        if self._down_since is None:
            self._down_since = time.monotonic()

    def _on_reconnect(self, ws, attempts):
        print(f"[TICK ENGINE] Reconnecting… attempt {attempts}")

    def _on_noreconnect(self, ws):
        if ws is not self._kws:
            return
        print("[TICK ENGINE] Reconnect failed permanently -- the watchdog will rebuild the ticker.")
        market.set_feed_connected(False, "reconnect failed")
        if self._down_since is None:
            self._down_since = time.monotonic()

    # ── Dynamic option subscription (real option prices for trades) ───────────
    def subscribe_options(self, contracts: list):
        """contracts: list of dicts {token, tradingsymbol, name}. Subscribes
        these option instruments so their live LTP flows into market_state."""
        if not self._kws:
            return
        new = []
        for c in contracts:
            tok = str(c["token"])
            if tok in self._option_meta:
                continue
            self._option_meta[tok] = {"symbol": c.get("tradingsymbol", tok), "name": c.get("name")}
            try:
                new.append(int(tok))
            except (ValueError, TypeError):
                pass
        if new:
            try:
                self._kws.subscribe(new)
                # FULL mode carries bid/ask, so entries, exits and stop-loss
                # checks read the order book from the feed, not the 1/s quote API
                self._kws.set_mode(self._kws.MODE_FULL, new)
                print(f"[TICK ENGINE] Subscribed {len(new)} option contracts.")
            except Exception as e:
                print(f"[TICK ENGINE] option subscribe error: {e}")

    # ── Sector aggregator ─────────────────────────────────────────────────────
    def _sector_loop(self):
        while self._running:
            try:
                index   = "FNO"                 # combined F&O-tradable universe…
                sectors = get_sectors_for_index(index, fno_only=True)   # …F&O only
                result  = {}
                moves   = market.get_all_stock_moves()
                for sector in sectors:
                    stocks, pcts, lst = get_stocks_in_sector(sector, index, fno_only=True), [], []
                    for s in stocks:
                        mv = moves.get(s["token"])
                        if mv:
                            pcts.append(mv["pct_change"])
                            lst.append({"token": s["token"], "symbol": s["symbol"],
                                        "pct_change": mv["pct_change"], "direction": mv["direction"],
                                        "ltp": mv["ltp"]})
                    if pcts:
                        avg = round(sum(pcts)/len(pcts), 2)
                        result[sector] = {"pct_change": avg,
                            "direction": "up" if avg > 0 else ("down" if avg < 0 else "flat"),
                            "stocks": sorted(lst, key=lambda x: abs(x["pct_change"]), reverse=True)}
                market.update_sector_moves(result)
            except Exception as e:
                print(f"[SECTOR] aggregation error: {e}")
            time.sleep(SECTOR_UPDATE_INTERVAL)

    # ── Lifecycle ─────────────────────────────────────────────────────────────
    def start(self):
        if self._running:
            print("[TICK ENGINE] already running.")
            return
        if not broker.has_token():
            print("[TICK ENGINE] No Zerodha access token — feed not started. Login required.")
            return
        self._running = True

        self._down_since = None
        self._connect_ticker()
        market.set_feed_connected(True)

        self._sector_thread = threading.Thread(target=self._sector_loop, daemon=True)
        self._sector_thread.start()
        if self._watchdog_thread is None or not self._watchdog_thread.is_alive():
            self._watchdog_thread = threading.Thread(target=self._watchdog_loop, daemon=True, name="FeedWatchdog")
            self._watchdog_thread.start()
        print("[TICK ENGINE] Started (KiteTicker).")

    def _connect_ticker(self):
        """Build a KiteTicker on the current token and connect it (non-blocking)."""
        kws = KiteTicker(broker.api_key, broker.access_token)
        kws.on_connect      = self._on_connect
        kws.on_ticks        = self._on_ticks
        kws.on_close        = self._on_close
        kws.on_error        = self._on_error
        kws.on_reconnect    = self._on_reconnect
        kws.on_noreconnect  = self._on_noreconnect
        kws.on_order_update = self._on_order_update
        self._kws = kws
        self._connected_mono = time.monotonic()
        # Twisted only allows new connections from its own thread once it runs
        if reactor.running:
            reactor.callFromThread(kws.connect, threaded=True)
        else:
            kws.connect(threaded=True)          # background thread, non-blocking

    @staticmethod
    def _drop(kws):
        """Cut a ticker's connection at once (a dead link can't close politely)."""
        try:
            kws.stop_retry()                    # stop its own retry loop; keep the shared reactor
            if kws.ws:
                kws.ws.dropConnection(abort=True)
        except Exception as e:
            print(f"[TICK ENGINE] Dropping the old ticker: {e}")

    def _rebuild(self):
        old = self._kws
        self._last_rebuild = time.monotonic()
        try:
            self._connect_ticker()              # replaces self._kws, so the old one's events are ignored
        except Exception as e:
            print(f"[TICK ENGINE] Watchdog: rebuild failed: {e}")
        if old:
            reactor.callFromThread(self._drop, old)

    def _market_seconds(self):
        """Seconds since the 09:15 open, or None outside market hours / on a holiday."""
        now = datetime.now()
        if now.weekday() >= 5 or not (MARKET_OPEN <= now.time() < MARKET_END) \
                or self.market_closed_on == now.date():
            return None
        return (now - datetime.combine(now.date(), MARKET_OPEN)).total_seconds()

    def _alert(self, message):
        """Raise the feed alert once per problem; None clears it."""
        from backend.core.alerts import raise_alert, clear_alert
        if message and not self._alerted:
            raise_alert(ALERT_KEY, message, "critical")
        elif not message and self._alerted:
            clear_alert(ALERT_KEY)
        self._alerted = bool(message)

    def _check_silence(self, now: float):
        """Market hours: spot a feed that is up but sends no prices."""
        open_for = self._market_seconds()
        if open_for is None:
            self._silent_tries = 0
            self._alert(None)
            return
        if self._down_since is not None:        # closed/error: ticker retries, then the watchdog below
            if now - self._down_since >= SILENT_SEC:
                self._alert("Price feed is disconnected: no new entries until it is back. Check the internet")
            return
        up_for = now - self._connected_mono
        quiet  = min(now - self._last_tick_mono, open_for)
        if quiet < 10 and up_for >= 10:         # prices are flowing (not just the first snapshot)
            self._alert(None)
            if up_for >= 60:
                self._silent_tries = 0
            return
        if quiet < SILENT_SEC or up_for < SILENT_SEC:
            return
        gap = min(SILENT_MAX_GAP_SEC, SILENT_SEC * 2 ** self._silent_tries) if self._silent_tries else 0
        if now - self._last_rebuild < gap:
            return
        self._silent_tries += 1
        print(f"[TICK ENGINE] Watchdog: no prices for {quiet:.0f}s while connected -- rebuilding the ticker "
              f"(try {self._silent_tries})")
        market.set_feed_connected(False, f"no prices for {quiet:.0f}s")
        self._down_since = now
        self._alert(f"Price feed froze (no prices for {quiet:.0f} s): trading paused, reconnecting. Check the internet")
        self._rebuild()

    def _watchdog_loop(self):
        while True:
            time.sleep(WATCHDOG_TICK_SEC)
            if not self._running or not broker.has_token():
                continue
            now = time.monotonic()
            try:
                self._check_silence(now)
            except Exception as e:
                print(f"[TICK ENGINE] Watchdog: silence check error: {e}")
            if self._down_since is None:
                continue
            if now - self._down_since < WATCHDOG_DOWN_SEC or now - self._last_rebuild < WATCHDOG_RETRY_SEC:
                continue
            down_min = (now - self._down_since) / 60
            print(f"[TICK ENGINE] Watchdog: feed down {down_min:.1f} min -- rebuilding the ticker")
            self._rebuild()

    def stop(self):
        self._running = False
        if self._kws:
            try:
                self._kws.close()
            except Exception:
                pass
        market.set_feed_connected(False, "engine stopped")
        print("[TICK ENGINE] Stopped.")

    def get_kite(self):
        """Shared authenticated Kite session (used by backfill / orders)."""
        return broker.kite()

    def get_status(self) -> dict:
        return {**market.get_status(),
                "subscribed_tokens": len(self._subscribed_tokens),
                "option_contracts":  len(self._option_meta),
                "active_index":      get_active_index()}


tick_engine = TickEngine()

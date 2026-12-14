"""filters.py — ES signal detection filters (gap, move, candles, volume, OI).

Edit this file when refining entry filter criteria.
"""

import time as _time
from datetime import datetime, time as dtime
from typing import Optional

from backend.core.market_state   import market
from backend.core.stock_universe import get_meta
from backend.core.broker         import broker
from backend.core.day_open       import day_opens, started_late, backfill_done, OPEN_BUCKET_END
from backend.strategies.es.params import WARM_START, CANDLE_REFREQ


class ESFiltersMixin:
    """All signal-detection methods for ES.  Touch only this file for filter changes."""

    # ── 9:15 open reference capture ───────────────────────────────────────────

    def _session_open_from_candles(self, token: str, day) -> Optional[float]:
        for c in market.get_candles(token, n=260):
            ts = c.get("ts")
            if not ts:
                continue
            try:
                dt = datetime.fromisoformat(ts)
            except (ValueError, TypeError):
                continue
            if dt.date() == day and dt.time() >= WARM_START:
                if started_late() and dt.time() >= OPEN_BUCKET_END:
                    return None   # first candle is from after the restart, not 09:15
                return c.get("open")
        return None

    def _capture_open_refs(self):
        today = datetime.now().date()
        moves = market.get_all_stock_moves()
        # Backend started after 09:15: Zerodha day open as a stand-in (see day_open.py).
        zopens = (day_opens(t for t in moves if t not in self._open_ref_final)
                  if started_late() else {})
        for token, mv in moves.items():
            ltp = mv.get("ltp")
            pct = mv.get("pct_change", 0)
            if ltp and pct and token not in self._prev_close:
                try:
                    self._prev_close[token] = ltp / (1 + pct / 100)
                except ZeroDivisionError:
                    pass

            if token in self._open_ref_final:
                continue
            ref = self._session_open_from_candles(token, today)
            if ref is not None:
                self._open_ref[token] = ref
                self._open_ref_final.add(token)
            elif str(token) in zopens:
                # Late start: Zerodha day open until the 09:15 candle arrives
                self._open_ref[token] = zopens[str(token)]
                if backfill_done():
                    self._open_ref_final.add(token)
            elif token not in self._open_ref and ltp:
                self._open_ref[token] = ltp

    # ── Price helpers ─────────────────────────────────────────────────────────

    def _opening_move(self, token: str, ltp: float) -> float:
        ref = self._open_ref.get(token)
        if not ref:
            return 0.0
        return round((ltp - ref) / ref * 100, 2)

    def _gap_pct(self, token: str, ltp: float) -> float:
        pc = self._prev_close.get(token)
        if not pc:
            mv = market.get_stock_move(token)
            return round(mv.get("pct_change", 0), 2) if mv else 0.0
        return round((ltp - pc) / pc * 100, 2)

    # ── Candle helpers ────────────────────────────────────────────────────────

    def _maybe_refresh_candles(self, now: datetime):
        """Log the top-20 scan list and seed from Kite for any stock with no tick history.

        1-min candles are now built in real time from WebSocket ticks (market_state.py).
        Kite historical_data is called at most once per CANDLE_REFREQ as a one-time seed
        for stocks that haven't received a tick yet (e.g. backend started after 9:15).
        """
        if _time.time() - self._last_candle_time < CANDLE_REFREQ:
            return
        self._last_candle_time = _time.time()

        moves = market.get_all_stock_moves()
        ranked = sorted(
            [(tok, mv) for tok, mv in moves.items()
             if abs(mv.get("pct_change", 0)) >= float(self._p("gap_min_pct")) * 0.5],
            key=lambda x: abs(x[1].get("pct_change", 0)),
            reverse=True
        )[:20]

        top20_syms = [mv.get("symbol") or get_meta(tok).get("symbol", tok)
                      for tok, mv in ranked]
        print(f"[ES] Top-20 ({now.strftime('%H:%M:%S')}): {top20_syms}")

        # Seed from Kite only for stocks that have no tick-built candle history yet
        today = now.date()
        kite  = broker.kite()
        start = datetime.combine(today, dtime(9, 0))

        for token, mv in ranked:
            sym = mv.get("symbol") or get_meta(token).get("symbol", "")
            if not sym:
                continue
            if market.get_1m_candles(token, include_forming=False):
                continue  # already has tick-built history — no seed needed
            try:
                cs = kite.historical_data(int(token), start, now, "minute")
                cs = [c for c in cs if c["date"].date() == today]
                market.seed_1m_candles(token, cs)
                print(f"[ES] Seeded {sym}: {len(cs)} candles from Kite (no tick history yet)")
            except Exception as e:
                print(f"[ES] Seed FAILED {sym}: {e}")

    def _consec_candles(self, candles: list, direction: str) -> int:
        """Trailing consecutive green (call) or red (put) candles."""
        count = 0
        for c in reversed(candles[-6:]):
            if direction == "call":
                if c.get("close", 0) >= c.get("open", 0):
                    count += 1
                else:
                    break
            else:
                if c.get("close", 0) <= c.get("open", 0):
                    count += 1
                else:
                    break
        return count

    def _to_3min(self, candles_1m: list) -> list:
        """Aggregate 1-min candles into 3-min candles."""
        result = []
        for i in range(0, len(candles_1m), 3):
            grp = candles_1m[i:i + 3]
            if not grp:
                continue
            result.append({
                "date":   grp[0]["date"],
                "open":   grp[0]["open"],
                "high":   max(c["high"] for c in grp),
                "low":    min(c["low"]  for c in grp),
                "close":  grp[-1]["close"],
                "volume": sum(c.get("volume", 0) for c in grp),
            })
        return result

    def _vol_ratio(self, candles_1m: list) -> float:
        if len(candles_1m) < 3:
            return 0.0
        vols = [c.get("volume", 0) for c in candles_1m[:-1]]
        avg  = sum(vols) / max(len(vols), 1)
        last = candles_1m[-1].get("volume", 0)
        return round(last / avg, 2) if avg else 0.0

    # ── OI fetch ──────────────────────────────────────────────────────────────

    def _fetch_oi(self, symbol: str, ltp: float, direction: str) -> dict:
        import time as _t
        cached = self._oi_cache.get(symbol, {})
        if cached.get("fetched_at") and _t.time() - cached["fetched_at"] < 120:
            return cached

        try:
            from backend.execution.option_selector import select_option
            tok_ce, sym_ce, strike, expiry = select_option(symbol, ltp, "call")
            tok_pe, sym_pe, _,      _      = select_option(symbol, ltp, "put")
            if not sym_ce or not sym_pe:
                return {"oi_ce": 0, "oi_pe": 0, "signal": "neutral"}

            from backend.core.quotes import quotes
            q = quotes.get([f"NFO:{sym_ce}", f"NFO:{sym_pe}"], max_age=5.0)
            ce_oi = q.get(f"NFO:{sym_ce}", {}).get("oi", 0) or 0
            pe_oi = q.get(f"NFO:{sym_pe}", {}).get("oi", 0) or 0

            if ce_oi > pe_oi * 1.25:
                signal = "bullish"
            elif pe_oi > ce_oi * 1.25:
                signal = "bearish"
            else:
                signal = "neutral"

            result = {"oi_ce": int(ce_oi), "oi_pe": int(pe_oi),
                      "signal": signal, "fetched_at": _t.time()}
            self._oi_cache[symbol] = result
            return result
        except Exception:
            return {"oi_ce": 0, "oi_pe": 0, "signal": "neutral"}

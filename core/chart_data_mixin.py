"""
core/chart_data_mixin.py
-------------------------
Mixin für Candle-Lade- und Datenverwaltungs-Logik von ChartView.

Kapselt:
  - load_candles_for_range() inkl. async Threading + Cancel-Token
  - _on_async_candles()
  - _convert_candles()
  - _apply_candles()
  - _generate_dummy_candles()
  - scroll_to_current()
  - Data-Stream-State (_data_buffer, _stream_active, _connection_status)
  - Fetch-Cancel-Token (_fetch_cancel_token)

Kein __init__ — State wird in _init_data_state() gesetzt,
das ChartView.__init__ aufruft.

──────────────────────────────────────────────────────────────
DATENQUELLEN-STRATEGIE
──────────────────────────────────────────────────────────────
  Timeframe         Primärquelle          Zeitraum
  ─────────────────────────────────────────────────────
  MN1, MN3, W2      Historische Daten     2 Monate zurück
  W1 … M1           Broker (Live)         2 Wochen zurück
  Zoom (Drill-Down) Broker (Live)         angefragter Bereich

Fallback-Kette (bei jedem Fetch):
  1. RAM-Cache (CandleCache)          → sofort, kein Netzwerk
  2. Primärquelle (Live oder Hist.)   → async Thread
  3. Fallback-Quelle                  → async Thread (nur wenn Primär leer)
  4. Dummy-Candles                    → kein Provider vorhanden

_source_for_tf(tf, is_zoom) gibt zurück: "live" | "historical"
  "live"        → self._market_data_provider.fetch_candles()
  "historical"  → self._market_data_provider.fetch_historical_candles()
                  (oder fetch_candles() als Fallback wenn Methode fehlt)

Historischer Standardzeitraum:
  MN1 / MN3     → 2 Monate  (ca. 60 Tage)
  W2            → 2 Wochen  (14 Tage)
──────────────────────────────────────────────────────────────
"""

from __future__ import annotations

import time
import math
import random
import logging
import calendar as _calendar
import threading
from datetime import datetime as _dtc
from typing import Optional, List, TYPE_CHECKING

_log = logging.getLogger(__name__)

try:
    from core.constants import TIMEFRAME_SECONDS, MAX_CANDLE_HISTORY
    from utils.geometry import clamp
except ImportError:
    TIMEFRAME_SECONDS  = {}
    MAX_CANDLE_HISTORY = 5000
    def clamp(v, lo, hi): return max(lo, min(hi, v))  # type: ignore[misc]

try:
    from core.objects.base import Candle
except ImportError:
    from core.fallbacks import Candle  # type: ignore[no-redef]

try:
    from core.demo_data import get_dummy_price_params
except ImportError:
    def get_dummy_price_params(symbol: str):  # type: ignore[misc]
        return (1.1000, 0.0015, 0.0008)

# ---------------------------------------------------------------------------
# Datenquellen-Konfiguration
# ---------------------------------------------------------------------------

# Timeframes die IMMER historische Daten verwenden (kein Live-Broker nötig)
_HISTORICAL_ONLY_TF: frozenset[str] = frozenset({"MN1", "MN3", "W2"})

# Standard-Zeiträume für historische Timeframes (Sekunden zurück von jetzt)
_HIST_DEFAULT_WINDOW: dict[str, float] = {
    "MN1":  60  * 86_400,   # 2 Monate
    "MN3":  60  * 86_400,   # 2 Monate
    "W2":   14  * 86_400,   # 2 Wochen
}

# Standard-Zeiträume für Live-Timeframes (Sekunden zurück von jetzt)
_LIVE_DEFAULT_WINDOW: dict[str, float] = {
    "W1":   14  * 86_400,   # 2 Wochen
    "D1":   14  * 86_400,
    "H4":   14  * 86_400,
    "H1":   14  * 86_400,
    "M30":  14  * 86_400,
    "M15":  14  * 86_400,
    "M5":   14  * 86_400,
    "M1":   14  * 86_400,
}


def _source_for_tf(tf: str, is_zoom: bool = False) -> str:
    """Gibt die Primärquelle für einen Timeframe zurück: 'live' oder 'historical'.

    Regel:
      - Zoom-Drill-Down → immer 'live' (Detail-Analyse)
      - MN1, MN3, W2   → immer 'historical'
      - alle anderen   → 'live'
    """
    if is_zoom:
        return "live"
    if tf.upper() in _HISTORICAL_ONLY_TF:
        return "historical"
    return "live"


def _default_window(tf: str) -> float:
    """Gibt den Standard-Lookback-Zeitraum in Sekunden zurück."""
    tf_up = tf.upper()
    if tf_up in _HIST_DEFAULT_WINDOW:
        return _HIST_DEFAULT_WINDOW[tf_up]
    return _LIVE_DEFAULT_WINDOW.get(tf_up, 14 * 86_400)


class ChartDataMixin:
    """
    Reine Candle-Lade- und Datenverwaltungs-Methoden.
    Kein eigener __init__ — wird von ChartView.__init__ über
    _init_data_state() initialisiert.
    """

    # ------------------------------------------------------------------
    # State-Initialisierung (wird von ChartView.__init__ aufgerufen)
    # ------------------------------------------------------------------
    def _init_data_state(self) -> None:
        self._fetch_cancel_token: int = 0
        self._data_buffer:        list = []
        self._max_buffer_size:    int  = 1000
        self._stream_active:      bool = False
        self._connection_status:  str  = "disconnected"
        self._loaded_tf:          str  = ""   # RAM-Schnellpfad: zuletzt geladener TF

    # ------------------------------------------------------------------
    # Öffentliche API
    # ------------------------------------------------------------------
    def set_timeframe(self, tf: str) -> None:
        """Wechselt den Timeframe und lädt neue Candles.

        Setzt _zoom_tf_switch_pending VOR dem Fetch, damit _on_async_candles
        das Ergebnis nicht verwirft (Race-Condition-Schutz).

        Ruft load_candles_for_range() mit reason="tf_switch" auf,
        was den RAM-Schnellpfad und den Cache-Pfad nutzt wenn verfügbar.
        """
        if tf == self.timeframe and self.candles:
            return  # Nichts zu tun
        self._zoom_tf_switch_pending = True
        self.timeframe = tf
        self._emit_status(f"⏱ Timeframe → {tf}")
        self.load_candles_for_range(tf, reason="tf_switch")

    def load_candles_for_range(self, tf: str,
                                t_start: Optional[float] = None,
                                t_end:   Optional[float] = None,
                                limit: int = 2000,
                                reason: str = "") -> bool:
        """Lädt Kerzen für tf — wählt automatisch Live- oder historische Quelle.

        Datenquellen-Entscheidung (siehe Modul-Docstring):
          MN1, MN3, W2  → _fetch_historical_candles()
          W1 … M1       → _fetch_live_candles()
          Zoom-Reason   → immer _fetch_live_candles(), Fallback auf historisch
        """
        is_zoom = "zoom" in reason.lower()
        source  = _source_for_tf(tf, is_zoom)

        now    = time.time()
        dt     = TIMEFRAME_SECONDS.get(tf, 3600)
        # Bei explizitem t_start/t_end: immer respektieren.
        # Ohne t_start: _default_window für historische TF, dt*limit für Live-TF
        # (dt*limit deckt den gleichen Zeitraum ab wie vorher).
        t_end_eff = t_end if t_end is not None else now
        if t_start is not None:
            t_start_eff = t_start
        elif source == "historical":
            t_start_eff = t_end_eff - _default_window(tf)
        else:
            t_start_eff = t_end_eff - dt * limit

        # Laufenden Fetch abbrechen — verhindert Race Conditions
        self._fetch_cancel_token += 1
        my_token = self._fetch_cancel_token
        _log.debug(
            "load_candles_for_range: %s %s source=%s token=%d reason=%r",
            self.symbol, tf, source, my_token, reason,
        )

        # ── 0. Schnellpfad: gleicher TF bereits im Speicher, Bereich passt ──
        # Bei TF-Zoom-Buttons (reason="zoom tf up/down") ist der neue TF
        # oft bereits von einem früheren Wechsel im RAM. Statt Cache oder
        # Netzwerk: sofort _apply_candles mit den vorhandenen Candles.
        # Bedingung: self.candles gehören zum angefragten TF UND decken
        # mindestens t_start_eff … t_end_eff ab.
        is_tf_zoom = "zoom tf" in reason.lower()
        if (is_tf_zoom
                and self.candles
                and getattr(self, "_loaded_tf", None) == tf
                and self._candles_ts):
            first_loaded = self._candles_ts[0]
            last_loaded  = self._candles_ts[-1]
            # Toleranz: 10 % des angefragten Bereichs
            tol = (t_end_eff - t_start_eff) * 0.10
            if first_loaded <= t_start_eff + tol and last_loaded >= t_end_eff - tol:
                _log.debug(
                    "load_candles_for_range: RAM-Schnellpfad für %s %s", self.symbol, tf)
                self._apply_candles(
                    self.candles, tf,
                    restore_visible_count=getattr(self, "_zoom_restore_count", 0),
                    restore_visible_first=getattr(self, "_zoom_restore_first", -1),
                    anchor_t=t_start_eff if is_tf_zoom else None,
                )
                self._zoom_restore_count = 0
                self._zoom_restore_first = -1
                self._zoom_tf_switch_pending = False
                self.timeframe_changed.emit(tf)
                self._emit_status(f"[ram] {self.symbol} {tf} {len(self.candles)} candles")
                return True

        # ── 1. Cache-Hit: synchron und sofort ──────────────────────────
        if self._candle_cache:
            cached = self._candle_cache.get(self.symbol, tf, t_start_eff, t_end_eff)
            if cached:
                candles = self._convert_candles(cached)
                if candles:
                    self._apply_candles(
                        candles, tf,
                        restore_visible_count=getattr(self, "_zoom_restore_count", 0),
                        restore_visible_first=getattr(self, "_zoom_restore_first", -1),
                        anchor_t=t_start_eff if is_zoom else None,
                    )
                    self._zoom_restore_count = 0
                    self._zoom_restore_first = -1
                    self.timeframe_changed.emit(tf)
                    self._emit_status(
                        f"[cache] {self.symbol} {tf} {len(candles)} candles")
                    return True

        # ── 2. Provider vorhanden → async Fetch ────────────────────────
        if self._market_data_provider:
            symbol_snap = self.symbol
            tf_snap     = tf

            if source == "historical":
                threading.Thread(
                    target=self._fetch_historical_candles,
                    args=(symbol_snap, tf_snap, t_start_eff, t_end_eff,
                          limit, my_token),
                    daemon=True,
                ).start()
            else:
                # Live; bei Zoom sofort starten, kein weiteres Warten
                threading.Thread(
                    target=self._fetch_live_candles,
                    args=(symbol_snap, tf_snap, t_start_eff, t_end_eff,
                          limit, my_token, is_zoom),
                    daemon=True,
                ).start()
            return True

        # ── 3. Kein Provider → Dummy-Candles ───────────────────────────
        # _zoom_tf_switch_pending immer zurücksetzen — sonst bleibt Flag hängen.
        self._zoom_tf_switch_pending = False
        self._generate_dummy_candles(tf, t_start_eff, t_end_eff)
        return False

    # ------------------------------------------------------------------
    # Interne Fetch-Methoden (laufen im Hintergrund-Thread)
    # ------------------------------------------------------------------
    def _fetch_live_candles(self,
                             symbol: str, tf: str,
                             t_start: float, t_end: float,
                             limit: int, token: int,
                             is_zoom: bool = False) -> None:
        """Holt Live-Daten vom Broker (W1 … M1, und immer bei Zoom).

        Fallback auf _fetch_historical_candles() wenn Broker keine Daten liefert.
        """
        try:
            provider = self._market_data_provider
            if not hasattr(provider, "fetch_candles"):
                _log.warning("_fetch_live_candles: provider hat kein fetch_candles()")
                self._fetch_historical_candles(
                    symbol, tf, t_start, t_end, limit, token)
                return

            _log.debug("_fetch_live_candles: %s %s (zoom=%s)", symbol, tf, is_zoom)
            raw = provider.fetch_candles(
                symbol=symbol, tf=tf,
                t_start=t_start, t_end=t_end, limit=limit,
            )

            if self._fetch_cancel_token != token:
                _log.debug("_fetch_live: token %d veraltet, verwerfe", token)
                return

            if raw:
                candles = self._convert_candles(raw)
                if candles:
                    self._candles_ready.emit(
                        candles, tf, symbol, raw, t_start, t_end)
                    return

            # Broker hat nichts geliefert → auf historische Daten zurückgreifen
            _log.info(
                "_fetch_live_candles: keine Live-Daten für %s %s — "
                "Fallback auf historische Daten", symbol, tf)
            self._emit_status(
                f"📡 Keine Live-Daten für {symbol} {tf} — lade historische Daten …")
            self._fetch_historical_candles(
                symbol, tf, t_start, t_end, limit, token)

        except Exception as e:
            _log.exception("_fetch_live_candles: %s %s: %s", symbol, tf, e)
            self._emit_status(f"[live] Fehler {symbol} {tf}: {e}")
            # Fehler beim Live-Fetch → Fallback historisch
            self._fetch_historical_candles(
                symbol, tf, t_start, t_end, limit, token)

    def _fetch_historical_candles(self,
                                   symbol: str, tf: str,
                                   t_start: float, t_end: float,
                                   limit: int, token: int) -> None:
        """Holt historische Daten (MN1, MN3, W2 — oder als Fallback).

        Verwendet fetch_historical_candles() wenn vorhanden,
        sonst fetch_candles() als Fallback.
        """
        try:
            provider = self._market_data_provider

            # Bevorzuge dedizierte historische Methode
            if hasattr(provider, "fetch_historical_candles"):
                _log.debug("_fetch_historical_candles: %s %s (dediziert)", symbol, tf)
                raw = provider.fetch_historical_candles(
                    symbol=symbol, tf=tf,
                    t_start=t_start, t_end=t_end, limit=limit,
                )
            elif hasattr(provider, "fetch_candles"):
                _log.debug(
                    "_fetch_historical_candles: %s %s (via fetch_candles)", symbol, tf)
                raw = provider.fetch_candles(
                    symbol=symbol, tf=tf,
                    t_start=t_start, t_end=t_end, limit=limit,
                )
            else:
                _log.warning(
                    "_fetch_historical_candles: provider hat keine fetch-Methode")
                self._emit_status(
                    f"[hist] Kein Provider für {symbol} {tf}")
                return

            if self._fetch_cancel_token != token:
                _log.debug("_fetch_historical: token %d veraltet, verwerfe", token)
                return

            if raw:
                candles = self._convert_candles(raw)
                if candles:
                    self._candles_ready.emit(
                        candles, tf, symbol, raw, t_start, t_end)
                    return

            _log.warning(
                "_fetch_historical_candles: keine Daten für %s %s", symbol, tf)
            self._emit_status(
                f"[hist] Keine historischen Daten für {symbol} {tf}")

        except Exception as e:
            _log.exception(
                "_fetch_historical_candles: %s %s: %s", symbol, tf, e)
            self._emit_status(f"[hist] Fehler {symbol} {tf}: {e}")

    def scroll_to_current(self) -> None:
        if not self.candles:
            return
        self.visible_count = int(clamp(self.visible_count, 10, len(self.candles)))
        last_candle_idx = len(self.candles) - 1
        self.visible_first_index = max(0, last_candle_idx - self.visible_count + 1)
        self._update_view_state()
        self.cache.invalidate_candles()
        self.cache.invalidate_objects()
        self._indicators_dirty = True
        self.update()
        self._emit_status("▶ Jetzt")

    # ------------------------------------------------------------------
    # Intern: Signal-Slot (UI-Thread)
    # ------------------------------------------------------------------
    def _on_async_candles(self, candles, tf, symbol, raw, t_start_eff, t_end_eff):
        """Wird im UI-Thread aufgerufen wenn async Fetch fertig ist."""
        current_sym = (self.symbol or "").upper()
        current_tf  = (self.timeframe or "").upper()
        fetched_sym = (symbol or "").upper()
        fetched_tf  = (tf or "").upper()

        # Verwerfen wenn Symbol nicht mehr aktuell
        if current_sym and fetched_sym and current_sym != fetched_sym:
            _log.debug("_on_async_candles: verwerfe (symbol %r != %r)",
                       fetched_sym, current_sym)
            return

        # TF-Guard: Verwerfe veraltete Fetch-Ergebnisse.
        #
        # _zoom_tf_switch_pending wird von _zoom_to_adjacent_timeframe() gesetzt
        # (Zoom-Buttons) und erlaubt den Bypass wenn fetched_tf noch nicht mit
        # self.timeframe übereinstimmt (normales Race-Window beim TF-Wechsel).
        #
        # Beim normalen TF-Wechsel (Toolbar-Combo o.ä.) gilt: self.timeframe
        # wurde bereits auf new_tf gesetzt BEVOR der Thread antwortet —
        # fetched_tf == current_tf, Guard greift also nicht.
        # Kommt trotzdem ein veraltetes Ergebnis eines früheren TF an
        # (Schnell-Klick auf mehrere TF-Buttons), wird es still verworfen.
        if not self._zoom_tf_switch_pending:
            if current_tf and fetched_tf and current_tf != fetched_tf:
                _log.debug("_on_async_candles: verwerfe veraltetes Ergebnis "
                           "(tf %r != aktuell %r)", fetched_tf, current_tf)
                return

        _log.debug("_on_async_candles: wende %d Kerzen an für %s %s",
                   len(candles), symbol, tf)
        restore_count = getattr(self, "_zoom_restore_count", 0)
        restore_first = getattr(self, "_zoom_restore_first", -1)
        # Bei Drill-Down-Zoom (restore_count>0, restore_first==-1): anchor_t=t_start_eff
        # damit _apply_candles den Sichtbereich auf den gezoomten Bereich positioniert.
        anchor = (t_start_eff
                  if restore_count > 0 and restore_first == -1
                  else None)
        self._apply_candles(
            candles, fetched_tf or current_tf,
            restore_visible_count=restore_count,
            restore_visible_first=restore_first,
            anchor_t=anchor,
        )
        self._zoom_restore_count = 0
        self._zoom_restore_first = -1
        active_tf = fetched_tf or current_tf
        self.timeframe_changed.emit(active_tf)
        self._emit_status(f"[data] {symbol} {tf} {len(candles)} candles")
        if self._candle_cache:
            self._candle_cache.put(symbol, tf, raw, t_start_eff, t_end_eff)

        # ── UI-Sync: bottom_bar und toolbar nach TF-Wechsel aktualisieren ──
        # Wichtig für Zoom-Drill-Down und normalen TF-Wechsel damit die
        # aktiven TF-Buttons korrekt hervorgehoben werden.
        try:
            mw = self.parent()
            while mw and not hasattr(mw, "toolbar"):
                mw = mw.parent()
            if mw:
                tb = getattr(mw, "toolbar", None)
                if tb is not None:
                    tc = getattr(tb, "timeframe_combo", None)
                    if tc is not None:
                        tc.blockSignals(True)
                        tc.setCurrentText(active_tf)
                        tc.blockSignals(False)
                bb = getattr(mw, "bottom_bar", None)
                if bb is not None and hasattr(bb, "set_active_timeframe"):
                    bb.set_active_timeframe(active_tf)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Intern: Candle-Konvertierung
    # ------------------------------------------------------------------
    def _convert_candles(self, raw: list) -> List[Candle]:
        result: List[Candle] = []
        for item in raw:
            if isinstance(item, Candle):
                result.append(item)
                continue
            if not isinstance(item, dict):
                continue
            try:
                t = item.get("time") or item.get("timestamp") or item.get("date")
                if t is None:
                    continue
                if isinstance(t, _dtc):
                    t = (float(_calendar.timegm(t.utctimetuple()))
                         if t.tzinfo is None else t.timestamp())
                else:
                    t = float(t)
                o = float(item.get("open",   item.get("o", 0)) or 0)
                h = float(item.get("high",   item.get("h", 0)) or 0)
                l = float(item.get("low",    item.get("l", 0)) or 0)
                c = float(item.get("close",  item.get("c", 0)) or 0)
                v = float(item.get("volume", item.get("v", 0)) or 0)
                if t > 0 and c > 0:
                    result.append(Candle(t, o, h, l, c, v))
            except Exception:
                continue
        result.sort(key=lambda candle: candle.timestamp)
        return result

    def _apply_candles(self, candles: list, tf: str,
                        restore_visible_count: int = 0,
                        restore_visible_first: int = -1,
                        anchor_t: Optional[float] = None) -> None:
        """Wendet geladene Kerzen an und positioniert den Sichtbereich.

        anchor_t: wenn gesetzt, wird der Sichtbereich so positioniert dass
                  anchor_t am linken Rand erscheint (Drill-Down-Zoom-Anker).
                  Nur genutzt wenn restore_visible_first == -1.
        """
        import bisect as _bisect
        self.candles     = candles
        self._candles_ts = [c.timestamp for c in candles]
        self.timeframe   = tf
        if restore_visible_count > 0:
            self.visible_count = int(clamp(restore_visible_count, 10, len(candles)))
        else:
            self.visible_count = min(200, max(2, len(candles)))
        if restore_visible_first >= 0:
            # Explizite Index-Vorgabe (z.B. Zoom-Restore)
            self.visible_first_index = int(clamp(
                restore_visible_first, 0,
                max(0, len(candles) - self.visible_count)))
        elif anchor_t is not None:
            # Drill-Down-Zoom: linker Rand auf anchor_t setzen
            ts = self._candles_ts
            i  = _bisect.bisect_left(ts, anchor_t)
            i  = int(clamp(i, 0, max(0, len(candles) - self.visible_count)))
            self.visible_first_index = i
        else:
            # Standard: ans rechte Ende scrollen
            last_candle_idx = len(candles) - 1
            self.visible_first_index = max(
                0, last_candle_idx - self.visible_count + 1)
        # Zoom-TF-Wechsel abgeschlossen
        self._zoom_tf_switch_pending = False
        self._loaded_tf = tf          # RAM-Schnellpfad: merken welcher TF geladen ist
        self._update_view_state()
        # Grid-Cache invalidieren: Datum-Labels hängen vom Timeframe ab
        self.cache.invalidate_all()
        self._indicators_dirty = True
        self.update()

    def _generate_dummy_candles(self, tf: str,
                                 t_start: float, t_end: float) -> None:
        """Erzeugt synthetische Kerzen wenn kein Provider verfügbar ist.

        Respektiert dasselbe Zeitfenster wie die echte Daten-Logik
        (_default_window), sodass MN1/W2 dieselbe Reichweite wie in Produktion
        zeigen und nicht künstlich aufgeblasen werden.
        """
        dt = TIMEFRAME_SECONDS.get(tf, 3600)
        price, noise, wick = get_dummy_price_params(self.symbol)
        rng = random.Random(int(t_start) ^ hash(self.symbol or ""))
        candles: List[Candle] = []
        t = t_start
        while t < t_end:
            # Zufalls-Walk mit übergelagertem Sinus-Trend — realistischer als reiner Sinus
            rand_step = rng.gauss(0, noise)
            trend     = math.sin((t - t_start) / max(dt * 50, 1)) * noise * 0.5
            o = price
            c = price + rand_step + trend
            c = max(c, price * 0.5)   # Preis kann nicht ins Negative fallen
            min_wick = price * 0.0001
            hi = max(o, c) + max(wick, min_wick) * (1 + rng.random() * 0.5)
            lo = min(o, c) - max(wick, min_wick) * (1 + rng.random() * 0.5)
            candles.append(Candle(t, o, hi, lo, c, 0.0))
            price = c
            t    += dt
        self._apply_candles(candles, tf)
        self._emit_status(f"[dummy] {len(candles)} candles generated")

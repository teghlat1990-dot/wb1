"""
core/chart_live_data_mixin.py
------------------------------
Mixin für Live-Data-State und Live-Data-Logik von ChartView.

Kapselt:
  - Timer-State (_live_timer, _wave_repaint_timer, _pulse_timer)
  - Pulse-Animation-State (_pulse_alpha, _pulse_step)
  - Wave-Animation-State (_wave_repaint_timer)
  - Live-Data-Tick-Logik (_on_live_data_tick)
  - Timer-Start/Stop/Cleanup (start_live_data, stop_live_data, stop_all_timers)
  - Wave-Animation-Toggle (toggle_wave_animation, set_wave_*)
  - Bid/Ask-State (_bid, _ask) + set_bid_ask()
  - pulse_alpha Property

Kein __init__ — State wird in _init_live_data_state() gesetzt,
das ChartView.__init__ aufruft.

Vorher: ~100 Zeilen Live/Timer/Wave/Pulse-Logik direkt in ChartView.__init__
        und über die ganze Klasse verstreut.
"""

from __future__ import annotations

import math
import logging
from typing import Optional

from PyQt6.QtCore import QTimer, QRectF
from PyQt6.QtGui import QColor

_log = logging.getLogger(__name__)

try:
    from core.constants import MAX_CANDLE_HISTORY
except ImportError:
    MAX_CANDLE_HISTORY = 5000


class ChartLiveDataMixin:
    """
    Reine Live-Data/Timer/Wave-Methoden und State-Initialisierung.
    Kein eigener __init__ — wird von ChartView.__init__ über
    _init_live_data_state() initialisiert.
    """

    # ------------------------------------------------------------------
    # State-Initialisierung (wird von ChartView.__init__ aufgerufen)
    # ------------------------------------------------------------------
    def _init_live_data_state(self) -> None:
        # Bid / Ask
        self._bid: float = 0.0
        self._ask: float = 0.0
        self._bid_rect = QRectF()
        self._ask_rect = QRectF()

        # Live-Data
        self._live_enabled = False
        self._live_timer   = QTimer(self)
        self._live_timer.setInterval(5000)
        self._live_timer.timeout.connect(self._on_live_data_tick)

        # Puls-Animation (~30 fps, läuft immer)
        self._pulse_alpha: int = 140
        self._pulse_step:  int = 0
        self._pulse_timer  = QTimer(self)
        self._pulse_timer.setInterval(33)
        self._pulse_timer.timeout.connect(self._on_pulse_tick)
        self._pulse_timer.start()

        # Wave-Repaint-Timer
        self._wave_repaint_timer = QTimer(self)
        self._wave_repaint_timer.setInterval(100)
        self._wave_repaint_timer.timeout.connect(self._on_wave_repaint_tick)

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------
    @property
    def pulse_alpha(self) -> int:
        """Aktueller Puls-Alpha-Wert (140–255).
        ChartRenderer liest diesen Wert statt time.time() im paintEvent."""
        return self._pulse_alpha

    # ------------------------------------------------------------------
    # Live Bid/Ask
    # ------------------------------------------------------------------
    def set_bid_ask(self, bid: float, ask: float) -> None:
        self._bid = bid
        self._ask = ask
        self.update()

    # ------------------------------------------------------------------
    # Live-Data API
    # ------------------------------------------------------------------
    def start_live_data(self, interval_ms: int = 5000) -> None:
        self._live_timer.setInterval(interval_ms)
        self._live_timer.start()
        self._live_enabled = True
        self._emit_status(f"📡 Live-Data gestartet ({interval_ms}ms)")

    def stop_live_data(self) -> None:
        self._live_timer.stop()
        self._live_enabled = False
        self._emit_status("📡 Live-Data gestoppt")

    def stop_all_timers(self) -> None:
        """Stoppt alle internen Timer — aufzurufen bevor das Widget zerstört wird."""
        for timer in (self._live_timer, self._wave_repaint_timer, self._pulse_timer):
            try:
                timer.stop()
                timer.disconnect()
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Wave-Animation
    # ------------------------------------------------------------------
    def _on_wave_repaint_tick(self) -> None:
        try:
            if self.wavetools and self.wavetools.wave_animation_enabled:
                self.update()
        except RuntimeError:
            self._wave_repaint_timer.stop()

    def toggle_wave_animation(self, hide: bool) -> None:
        self.objects_hidden = hide
        self.cache.invalidate_objects()
        self.update()

    def set_wave_intensity(self, v: float) -> None:
        if self.wavetools:
            self.wavetools.wave_intensity = v
            self.update()

    def set_wave_speed(self, v: float) -> None:
        if self.wavetools:
            self.wavetools.wave_speed = v
            self.update()

    def set_wave_color(self, c: QColor) -> None:
        if self.wavetools:
            self.wavetools.wave_color = c
            self.update()

    # ------------------------------------------------------------------
    # Puls-Tick
    # ------------------------------------------------------------------
    def _on_pulse_tick(self) -> None:
        """Aktualisiert _pulse_alpha gleichmäßig mit ~30 fps.
        Nur repaint wenn Bid/Ask aktiv — verhindert 30fps-Vollrepaint ohne Broker."""
        try:
            self._pulse_step  = (self._pulse_step + 1) % 100
            self._pulse_alpha = int(140 + 115 * abs(math.sin(self._pulse_step * 0.0628)))
            if self.candles and self.isVisible() and (self._bid or self._ask):
                self.update(self._bid_rect.toRect().adjusted(-2, -2, 2, 2))
        except RuntimeError:
            self._pulse_timer.stop()

    # ------------------------------------------------------------------
    # Live-Data-Tick
    # ------------------------------------------------------------------
    def _on_live_data_tick(self) -> None:
        try:
            if not self.isVisible():
                return
        except RuntimeError:
            self._live_timer.stop()
            return
        if not self._market_data_provider or not self.candles:
            return
        try:
            if not hasattr(self._market_data_provider, "get_last_candle"):
                return
            latest = self._market_data_provider.get_last_candle(
                self.symbol, self.timeframe)
            if not latest:
                return
            last = self.candles[-1]
            if latest.timestamp == last.timestamp:
                last.high  = max(last.high,  latest.high)
                last.low   = min(last.low,   latest.low)
                last.close = latest.close
            elif latest.timestamp > last.timestamp:
                # War der User am rechten Rand? Dann nach dem Append mitscrollend.
                last_visible_idx  = self.visible_first_index + self.visible_count - 1
                was_at_right_edge = last_visible_idx >= len(self.candles) - 1

                self.candles.append(latest)
                self._candles_ts.append(latest.timestamp)
                if len(self.candles) > MAX_CANDLE_HISTORY:
                    # Slice-Zuweisung haelt candles + _candles_ts garantiert synchron
                    del self.candles[:1]
                    del self._candles_ts[:1]
                    self.visible_first_index = max(0, self.visible_first_index - 1)
                    self.visible_count = min(self.visible_count, len(self.candles))

                # Nur mitscrollend wenn vorher am rechten Rand
                if was_at_right_edge:
                    self.visible_first_index = max(
                        0, len(self.candles) - self.visible_count)
            else:
                return

            self._update_view_state()
            self._indicators_dirty = True
            self.cache.invalidate_candles(keep_grid=True)
            self.cache.invalidate_objects()
            self.update()

            current_candle = self.candles[-1]
            if self._candle_cache:
                self._candle_cache.update_live(
                    self.symbol,
                    self._bid or current_candle.close,
                    self._ask or current_candle.close,
                )

            # ── Linien-Alert-Check ────────────────────────────────────────
            # Prüft alle registrierten DrawingObjects auf Kreuzung mit dem
            # aktuellen Close-Preis. Läuft nach dem Cache-Invalidate damit
            # ein ausgelöstes Update sofort den neuen Glocken-Zustand zeigt.
            try:
                from core.alert_engine import get_line_alert_registry
                registry = get_line_alert_registry()
                if registry.registered_ids():
                    triggered_ids = registry.check_objects(
                        self.objects,
                        current_candle.close,
                        current_candle.timestamp,
                    )
                    if triggered_ids:
                        for obj_id in triggered_ids:
                            obj = next(
                                (o for o in self.objects if o.id == obj_id), None)
                            label = (obj.extra.get("label", obj.kind)
                                     if obj else obj_id[:8])
                            self._emit_status(
                                f"🔔 ALARM: Preis kreuzt '{label}' "
                                f"@ {current_candle.close:.5f}"
                            )
                        # Visuell sofort aktualisieren (Icon-Blink wäre optional)
                        self.cache.invalidate_objects()
                        self.update()
            except Exception as _ale:
                # Alarm-Fehler nie den Live-Tick crashen lassen
                import logging as _lg
                _lg.getLogger(__name__).debug("LineAlert check error: %s", _ale)
        except Exception as e:
            self._emit_status(f"[live] tick error: {e}")

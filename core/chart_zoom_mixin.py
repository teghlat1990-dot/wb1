"""
core/chart_zoom_mixin.py
-------------------------
Mixin für Zoom-State und Zoom-Logik von ChartView.

Kapselt:
  - Zoom-Modus-State (_zoom_mode, _zoom_selection_*, _zoom_pre_state, ...)
  - _zoom_to_adjacent_timeframe()
  - zoom_to_lower/higher_timeframe_for_selected_candle()
  - Zoom-Properties (zoom_mode)

Kein __init__ — State wird in _init_zoom_state() gesetzt,
das ChartView.__init__ aufruft.

Vorher: ~60 Zeilen Zoom-State + ~50 Zeilen Zoom-Logik direkt in ChartView.
"""

from __future__ import annotations

from typing import Optional, TYPE_CHECKING

from PyQt6.QtCore import QRectF, QPointF

if TYPE_CHECKING:
    pass

try:
    from core.constants import TIMEFRAME_SEQUENCE, TIMEFRAME_SECONDS
    from utils.geometry import clamp
except ImportError:
    TIMEFRAME_SEQUENCE = []
    TIMEFRAME_SECONDS  = {}
    def clamp(v, lo, hi): return max(lo, min(hi, v))  # type: ignore[misc]


class ChartZoomMixin:
    """
    Reine Zoom-Methoden und Zoom-State-Initialisierung.
    Kein eigener __init__ — wird von ChartView.__init__ über
    _init_zoom_state() initialisiert.
    """

    # ------------------------------------------------------------------
    # State-Initialisierung (wird von ChartView.__init__ aufgerufen)
    # ------------------------------------------------------------------
    def _init_zoom_state(self) -> None:
        self._zoom_mode:               bool              = False
        self._zoom_selection_start:    Optional[QPointF] = None
        self._zoom_selection_rect:     Optional[QRectF]  = None
        self._zoom_pre_state:          Optional[dict]    = None
        self._zoom_tf_switch_pending:  bool              = False
        self._zoom_restore_count:      int               = 0
        self._zoom_restore_first:      int               = -1

    # ------------------------------------------------------------------
    # Property
    # ------------------------------------------------------------------
    @property
    def zoom_mode(self) -> bool:
        """Public read-only access zu zoom mode state."""
        return self._zoom_mode

    # ------------------------------------------------------------------
    # Öffentliche Zoom-API (delegiert an ChartInteraction)
    # ------------------------------------------------------------------
    def toggle_zoom_mode(self) -> None:
        self._interaction._toggle_zoom_mode()

    def zoom_in(self) -> None:
        self._interaction._zoom_in()

    def zoom_out(self) -> None:
        self._interaction._zoom_out()

    def _apply_zoom(self, factor: float, cursor_x: float) -> None:
        self._interaction._apply_zoom(factor, cursor_x)

    def zoom_to_point(self, factor: float, mouse_x: float) -> None:
        """
        Zoomt an einen spezifischen X-Punkt (Mausposition) heran — MotiveWave-Style.

        Der Zeitstempel unter der Maus bleibt nach dem Zoom an derselben
        Pixel-Position (Ankerpunkt-Zoom). Delegiert an _apply_zoom(),
        das diese Invariante bereits korrekt berechnet.

        Args:
            factor:  Zoom-Faktor (<1 = rein, >1 = raus). Wird auf [0.5, 2.0] geclampt.
            mouse_x: X-Koordinate der Maus in Widget-Pixel (Ankerpunkt).
        """
        self._interaction._apply_zoom(factor, mouse_x)

    def zoom_restore(self) -> None:
        """Stellt den Zustand vor dem letzten Zoom+ wieder her."""
        self._interaction._zoom_restore()

    def zoom_to_lower_timeframe_for_selected_candle(self) -> None:
        """Zoom+ — wechselt in niedrigeren Timeframe (mehr Detail)."""
        self._zoom_to_adjacent_timeframe(-1)

    def zoom_to_higher_timeframe_for_selected_candle(self) -> None:
        """Zoom− — wechselt in höheren Timeframe (mehr Übersicht)."""
        self._zoom_to_adjacent_timeframe(+1)

    # ------------------------------------------------------------------
    # Intern
    # ------------------------------------------------------------------
    def _zoom_to_adjacent_timeframe(self, direction: int) -> None:
        """
        Gemeinsame Logik für Timeframe-Zoom.
        direction = -1 → niedrigerer TF (Zoom+, mehr Kerzen)
        direction = +1 → höherer TF    (Zoom−, weniger Kerzen)

        WICHTIG: _zoom_tf_switch_pending wird VOR dem TF-Wechsel gesetzt,
        damit _on_async_candles die Candles nicht verwirft.

        PERFORMANCE: Wir übergeben den aktuell sichtbaren Zeitbereich als
        t_start/t_end an load_candles_for_range. Das hat zwei Vorteile:
          1. Der Cache-Key ist stabil — beim erneuten Wechsel (z.B. H1→M15→H1)
             trifft der Cache sofort, kein Netzwerk-Fetch nötig.
          2. Wir laden nur die Kerzen die der User wirklich sieht, nicht
             den vollen default_window (bis zu 14 Tage zurück).
        """
        import time as _time
        try:
            idx     = TIMEFRAME_SEQUENCE.index(self.timeframe)
            new_idx = idx + direction
            if not (0 <= new_idx < len(TIMEFRAME_SEQUENCE)):
                return
            new_tf   = TIMEFRAME_SEQUENCE[new_idx]
            old_secs = TIMEFRAME_SECONDS.get(self.timeframe, 3600)
            new_secs = TIMEFRAME_SECONDS.get(new_tf, 3600)
            scale    = old_secs / new_secs if new_secs > 0 else 1.0

            # Skaliere visible_count auf neuen TF:
            # z.B. H1→M15 = 4× mehr Kerzen für denselben Zeitraum
            self._zoom_restore_count = int(
                clamp(self.visible_count * scale, 20, 2000))
            self._zoom_restore_first = -1  # am aktuellen Ende positionieren

            # Aktuell sichtbaren Zeitbereich bestimmen — als t_start/t_end übergeben.
            # Puffer: ± 20 % des sichtbaren Bereichs damit beim Scrollen keine
            # Lücken entstehen, aber kein unnötig großer Fetch stattfindet.
            now = _time.time()
            if self.candles:
                last_idx  = min(
                    len(self.candles) - 1,
                    self.visible_first_index + self.visible_count - 1)
                vis_t_start = self.candles[self.visible_first_index].timestamp
                vis_t_end   = self.candles[last_idx].timestamp
                span        = max(vis_t_end - vis_t_start, old_secs * 10)
                buf         = span * 0.05   # 5% Puffer — weniger unnötige Seiten beim Zoom
                t_start_req = vis_t_start - buf
                t_end_req   = min(vis_t_end + buf, now)
            else:
                # Keine Candles vorhanden → Standard-Fenster
                t_start_req = now - new_secs * 500
                t_end_req   = now

            self._zoom_tf_switch_pending = True
            self.timeframe = new_tf
            label  = "Zoom+" if direction == -1 else "Zoom−"
            reason = "zoom tf down" if direction == -1 else "zoom tf up"
            self._emit_status(f"🔍 {label} → {new_tf}")
            self.load_candles_for_range(
                new_tf,
                t_start=t_start_req,
                t_end=t_end_req,
                reason=reason,
            )
        except ValueError:
            pass

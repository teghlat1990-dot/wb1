"""
core/chart_renderer.py
----------------------
Alle Zeichen-Operationen für ChartView.
Kein eigener State — liest ausschließlich vom chart-Objekt.

Vorher: ~550 Zeilen _draw_*-Methoden direkt in ChartView
Jetzt:  Eigene Klasse, ChartView ruft self._renderer.paint(painter, rect) auf.

Architektur-Prinzip:
    ChartRenderer darf NUR lesen. Er schreibt niemals auf chart.*
    Ausnahme: chart._bid_rect / chart._ask_rect werden hier gesetzt,
    da sie Screen-Koordinaten sind die im paintEvent berechnet werden.
"""

from __future__ import annotations

import bisect
import math
import random
import traceback
import datetime as _dt
from typing import TYPE_CHECKING

from PyQt6.QtCore import Qt, QRectF, QPointF
from PyQt6.QtGui import (
    QPainter, QPen, QColor, QFont, QBrush, QPainterPath, QPixmap,
)

if TYPE_CHECKING:
    from core.chart_view import ChartView

# Konstanten direkt aus core.constants — kein zirkulärer Import mehr.
try:
    from core.constants import TIMEFRAME_SECONDS
except ImportError:
    TIMEFRAME_SECONDS = {}

try:
    from core.theme import get_theme
except ImportError:
    def get_theme():
        class _C: background="#141414"; grid="#333"; candle_up="#26a69a"; candle_down="#ef5350"
        class _T: chart = _C()
        return _T()


class ChartRenderer:
    """Verantwortlich für das komplette Rendering von ChartView."""

    def __init__(self, chart: "ChartView") -> None:
        self._chart = chart
        self._final_pixmap: "QPixmap | None" = None
        self._egg_dots: list = []
        self._egg_dots_key: tuple = ()

    def invalidate_objects_cache(self) -> None:
        self._chart.cache.invalidate_objects()

    def invalidate_indicators_cache(self) -> None:
        self._chart.cache.invalidate_indicators()

    def invalidate_all_caches(self) -> None:
        self._chart.cache.invalidate_all()
        self._final_pixmap = None

    # ------------------------------------------------------------------
    # Haupt-Paint-Entry-Point
    # ------------------------------------------------------------------

    def paint(self, device_painter: QPainter) -> None:
        """
        Wird von ChartView.paintEvent() aufgerufen.
        Baut alle Layer auf einer finalen QPixmap auf und blitten diese.
        """
        chart = self._chart
        w, h  = chart.width(), chart.height()
        rect  = QRectF(0, 0, w, h)

        # QPixmap wiederverwenden wenn Größe gleich — spart Allokation bei jedem Frame
        if self._final_pixmap is None or self._final_pixmap.size() != chart.size():
            self._final_pixmap = QPixmap(chart.size())
        final = self._final_pixmap
        bg_color = QColor(get_theme().chart.background)
        final.fill(bg_color)
        p = QPainter(final)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        try:
            if not chart.candles:
                p.setPen(QPen(QColor(150, 150, 150)))
                p.setFont(QFont("Arial", 12))
                p.drawText(rect, Qt.AlignmentFlag.AlignCenter,
                           "Keine Daten vorhanden\nLade Daten oder wähle Symbol…")
                return

            # Layer 1: Grid (gecacht)
            # FIX #1b: Größenprüfung ergänzt — bei Fensterresize wird Grid-Cache
            # jetzt wie alle anderen Layer korrekt invalidiert.
            if chart.cache._grid is None or chart.cache._grid.size() != chart.size():
                px = QPixmap(w, h)
                px.fill(Qt.GlobalColor.transparent)
                lp = QPainter(px)
                try:
                    self._draw_grid(lp, rect)
                finally:
                    lp.end()
                chart.cache._grid = px
            p.drawPixmap(0, 0, chart.cache._grid)

            # Layer 2: Candles (gecacht)
            if chart.cache._candles is None:
                px = QPixmap(w, h)
                px.fill(Qt.GlobalColor.transparent)
                lp = QPainter(px)
                lp.setRenderHint(QPainter.RenderHint.Antialiasing)
                try:
                    self._draw_candles(lp, rect)
                finally:
                    lp.end()
                chart.cache._candles = px
            p.drawPixmap(0, 0, chart.cache._candles)

            # Layer 3: Indikatoren (gecacht)
            if chart.cache._indicators is None or chart.cache._indicators.size() != chart.size():
                px = QPixmap(w, h)
                px.fill(Qt.GlobalColor.transparent)
                lp = QPainter(px)
                lp.setRenderHint(QPainter.RenderHint.Antialiasing)
                try:
                    self._draw_indicators(lp, rect)
                finally:
                    lp.end()
                chart.cache._indicators = px
            p.drawPixmap(0, 0, chart.cache._indicators)

            # Layer 4: Drawing Objects (gecacht)
            if chart.cache._objects is None or chart.cache._objects.size() != chart.size():
                px = QPixmap(w, h)
                px.fill(Qt.GlobalColor.transparent)
                lp = QPainter(px)
                lp.setRenderHint(QPainter.RenderHint.Antialiasing)
                try:
                    self._draw_objects(lp, rect)
                finally:
                    lp.end()
                chart.cache._objects = px
            p.drawPixmap(0, 0, chart.cache._objects)

            # Layer 5: Handles + Validierungs-Overlay + Tool-Vorschau
            if not chart.objects_hidden:
                if chart.current_tool == "select" and chart.selected_object_id:
                    sel = next(
                        (o for o in chart.objects
                         if o.id == chart.selected_object_id and not o.locked),
                        None,
                    )
                    if sel:
                        self._draw_handles(p, sel)
                        if chart.validation_enabled and sel.kind.startswith("ew_"):
                            self._draw_validation_overlay(p, sel)
            self._draw_active_tool_preview(p, rect)

            # Layer 6: WaveTools
            if not chart.objects_hidden:
                if chart.wavetools and chart.wavetools.wave_animation_enabled:
                    chart.wavetools.draw_wave_background(p, rect)
                if chart.wavetools and chart.wavetools.glow_enabled:
                    chart.wavetools.draw_wave_overlays(p, chart)
            if chart._next_subwaves_overlay:
                self._draw_subwaves_overlay(p, rect)

            # Layer 7: UI-Overlays
            self._draw_pip_messer(p, rect)
            self._draw_zoom_selection(p, rect)
            self._draw_easter_egg_effects(p, rect)

            # Layer 8: Crosshair
            self._draw_crosshair(p, rect)

            # Layer 8a: EW Snap-Ziele (alle EW-Punkte hervorheben wenn Tool aktiv)
            self._draw_ew_snap_targets(p, rect)

            # Layer 8b: Snap-Preview (Magnet-Indikator)
            self._draw_snap_preview(p, rect)

            # Layer 9: Bid/Ask Rechtecke
            self._draw_bid_ask(p, rect)

            # Layer 9b: SL/TP Linien (Trading Panel)
            self._draw_sl_tp_lines(p, rect)

            # Layer 9c: Offene Positionen
            self._draw_open_positions(p, rect)

            # Layer 10: Aktueller Preis — Linie + Label auf Y-Achse
            self._draw_current_price_label(p, rect)

            # Layer 11: Magnifier Overlay (Lupe)
            if chart._magnifier_active:
                self._draw_magnifier_overlay(p, rect)
            elif getattr(chart, '_magnifier_drag_rect', None):
                # Temporäres Ziehechteck während Lupe gezeichnet wird
                self._draw_magnifier_drag_preview(p)

        finally:
            # FIX #1a: p.end() wird garantiert aufgerufen — auch wenn eine
            # _draw_*-Methode eine Exception wirft. Ohne finally würde Qt warnen
            # "QPainter: not safe to delete a paint device that is being painted"
            # und nachfolgende paint-Zyklen könnten inkonsistent sein.
            p.end()

        device_painter.drawPixmap(0, 0, final)

    # ------------------------------------------------------------------
    # Preis-Formatierung (Hilfsmethode)
    # ------------------------------------------------------------------

    def format_price(self, price: float) -> str:
        """
        Einheitliche Preisformatierung für alle Draw-Methoden.
          JPY-Paare     → 3 Stellen  (z.B. 151.234)
          Preis >= 100  → 2 Stellen  (z.B. 18432.50)
          Preis >= 10   → 3 Stellen  (z.B. 27.432)
          sonst (Forex) → 5 Stellen  (z.B. 1.08432)
        """
        sym = (self._chart.symbol or "").upper()
        if "JPY" in sym:
            return f"{price:.3f}"
        if price >= 100:
            return f"{price:.2f}"
        if price >= 10:
            return f"{price:.3f}"
        return f"{price:.5f}"

    # ------------------------------------------------------------------
    # Sub-Panel-Geometrie
    # ------------------------------------------------------------------

    _VOL_PANEL_H = 0.12
    _RSI_PANEL_H = 0.18

    def _sub_panel_rects(self, rect: QRectF):
        """Gibt (chart_rect, rsi_rect, vol_rect) zurück."""
        chart = self._chart
        h = rect.height()
        rsi_active = chart.indicator_manager.is_active("RSI")
        vol_active = chart.indicator_manager.is_active("Volume")
        rsi_h   = h * self._RSI_PANEL_H if rsi_active else 0.0
        vol_h   = h * self._VOL_PANEL_H if vol_active else 0.0
        chart_h = h - rsi_h - vol_h
        chart_r = QRectF(rect.left(), rect.top(), rect.width(), chart_h)
        rsi_r   = QRectF(rect.left(), rect.top() + chart_h, rect.width(), rsi_h)
        vol_r   = QRectF(rect.left(), rect.top() + chart_h + rsi_h, rect.width(), vol_h)
        return chart_r, rsi_r, vol_r

    # ------------------------------------------------------------------
    # Layer 1 – Grid
    # ------------------------------------------------------------------

    def _draw_grid(self, p: QPainter, rect: QRectF) -> None:
        chart      = self._chart
        t          = get_theme().chart
        chart_rect = chart._get_chart_rect()
        full_rect  = QRectF(0, 0, chart.width(), chart.height())

        p.fillRect(full_rect.toRect(), QColor(t.background))

        # Watermark: Symbol + Timeframe
        wm_font = QFont("Arial", 36, QFont.Weight.Bold)
        wm_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 3)
        p.setFont(wm_font)
        p.setPen(QPen(QColor(255, 255, 255, 14)))
        wm_text = f"{chart.symbol or ''}  {chart.timeframe or ''}".strip()
        p.drawText(chart_rect, Qt.AlignmentFlag.AlignCenter, wm_text)

        font = QFont("Menlo", 8)
        p.setFont(font)
        fm = p.fontMetrics()

        # Grid-Farbe: gedämpft (~20% Opacity)
        grid_color = QColor(t.grid)
        grid_color.setAlpha(45)
        grid_pen = QPen(grid_color, 1)

        # Wiederverwendbare Farb-Objekte — einmal erstellen, nicht in jeder Iteration
        label_bg    = QColor(28, 28, 38, 220)
        label_fg    = QPen(QColor(170, 170, 180))

        # Horizontale Linien + Preis-Labels rechts
        n_price = 6
        for i in range(n_price + 1):
            y = chart_rect.top() + chart_rect.height() * i / n_price
            p.setPen(grid_pen)
            p.drawLine(int(chart_rect.left()), int(y), int(chart_rect.right()), int(y))
            if chart._vis_span > 0:
                price = chart._vis_high - chart._vis_span * i / n_price
                label = self.format_price(price)
                lw    = fm.horizontalAdvance(label) + 8
                lh    = fm.height() + 4
                lx    = chart_rect.right() + 2
                ly    = y - lh / 2
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(label_bg)
                p.drawRoundedRect(QRectF(lx, ly, lw, lh), 3, 3)
                p.setPen(label_fg)
                p.drawText(QRectF(lx, ly, lw, lh), Qt.AlignmentFlag.AlignCenter, label)

        # Vertikale Linien + Datum-Labels unten
        n_time = 8
        for i in range(n_time + 1):
            x = chart_rect.left() + chart_rect.width() * i / n_time
            p.setPen(grid_pen)
            p.drawLine(int(x), int(chart_rect.top()), int(x), int(chart_rect.bottom()))
            if (chart._vis_first_t and chart._vis_last_t
                    and chart._vis_last_t > chart._vis_first_t):
                t_val = chart._vis_first_t + (
                    (chart._vis_last_t - chart._vis_first_t) * i / n_time)
                try:
                    dt = _dt.datetime.utcfromtimestamp(t_val)
                    tf = chart.timeframe
                    if tf in ("M1", "M5", "M15", "M30", "H1", "H4"):
                        label = dt.strftime("%m-%d %H:%M")
                    elif tf in ("H8", "H12", "D1", "D2", "D3"):
                        label = dt.strftime("%Y-%m-%d")
                    else:
                        label = dt.strftime("%Y-%m")
                except Exception:
                    label = ""
                if label:
                    lw = fm.horizontalAdvance(label) + 8
                    lh = 20
                    lx = x - lw / 2
                    lx = max(0, min(lx, chart.width() - lw))
                    ly = chart_rect.bottom() + 2
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(label_bg)
                    p.drawRoundedRect(QRectF(lx, ly, lw, lh), 3, 3)
                    p.setPen(label_fg)
                    p.drawText(QRectF(lx, ly, lw, lh), Qt.AlignmentFlag.AlignCenter, label)

    # ------------------------------------------------------------------
    # Layer 2 – Candles
    # ------------------------------------------------------------------

    def _draw_candles(self, p: QPainter, rect: QRectF) -> None:
        """
        x-Position via _time_to_x(c.timestamp) statt linearem Index.
        Zeitlücken (Wochenenden, Gaps) werden korrekt abgebildet.
        Kerzenbreite wird aus nominalem Timeframe-Abstand abgeleitet.
        """
        chart = self._chart
        if not chart.candles or chart._vis_span == 0:
            return

        start = max(0, int(chart.visible_first_index))
        end   = min(len(chart.candles), start + int(chart.visible_count))

        chart_rect, _, _ = self._sub_panel_rects(rect)
        tf_secs = TIMEFRAME_SECONDS.get(chart.timeframe, 3600)
        t_range = chart._vis_last_t - chart._vis_first_t
        if t_range > 0 and chart_rect.width() > 0:
            pix_per_sec = chart_rect.width() / t_range
        else:
            pix_per_sec = 1.0
        # slot_w aus visible_count — passt zur _vis_first/last_t die nur
        # einen halben Slot Puffer haben, Kerzen füllen den Chart komplett aus.
        if chart.visible_count > 1 and chart_rect.width() > 0:
            slot_w = chart_rect.width() / chart.visible_count
        else:
            slot_w = tf_secs * pix_per_sec
        cw = max(1.0, slot_w * 0.8)  # 80% des Slots, Rest als Abstand zwischen Kerzen

        tc = get_theme().chart
        color_up   = QColor(tc.candle_up)
        color_down = QColor(tc.candle_down)
        for i in range(start, end):
            c      = chart.candles[i]
            x      = chart._time_to_x(c.timestamp) - cw / 2
            high_y = chart_rect.top() + (chart._vis_high - c.high)  / chart._vis_span * chart_rect.height()
            low_y  = chart_rect.top() + (chart._vis_high - c.low)   / chart._vis_span * chart_rect.height()
            open_y = chart_rect.top() + (chart._vis_high - c.open)  / chart._vis_span * chart_rect.height()
            cls_y  = chart_rect.top() + (chart._vis_high - c.close) / chart._vis_span * chart_rect.height()
            color  = color_up if c.close >= c.open else color_down
            p.setPen(QPen(color, 1))
            p.drawLine(int(x + cw / 2), int(high_y), int(x + cw / 2), int(low_y))
            if cw > 2:
                p.fillRect(
                    int(x), int(min(open_y, cls_y)),
                    int(cw), max(1, int(abs(cls_y - open_y))),
                    color,
                )

    # ------------------------------------------------------------------
    # Layer 3 – Indikatoren
    # ------------------------------------------------------------------

    def _draw_indicators(self, p: QPainter, rect: QRectF) -> None:
        chart = self._chart
        if not chart.candles:
            return
        if getattr(chart, "_indicators_dirty", True):
            chart.indicator_manager.calculate_all(chart.candles)
            chart._indicators_dirty = False

        def _get(n):
            return chart.indicator_manager.get_indicator_data(n)

        _, rsi_r, vol_r = self._sub_panel_rects(rect)

        vol = _get("Volume")
        if vol and getattr(vol, "values", None):
            self._draw_volume(p, vol_r, vol)

        rsi = _get("RSI")
        if rsi and getattr(rsi, "values", None):
            self._draw_rsi(p, rsi_r, rsi)

        for name in ("SMA20", "EMA20"):
            d = _get(name)
            if d and getattr(d, "values", None):
                self._draw_line_indicator(p, rect, d)

        bb = _get("BB")
        if bb and getattr(bb, "upper", None) and getattr(bb, "middle", None) and getattr(bb, "lower", None):
            self._draw_bollinger_bands(p, rect, bb.upper, bb.middle, bb.lower)

    def _draw_rsi(self, p: QPainter, rsi_r: QRectF, data) -> None:
        if rsi_r.height() < 5:
            return
        # Panel-Hintergrund — deutlich abgesetzt vom Chart
        p.fillRect(rsi_r, QColor(14, 14, 26, 240))
        # Obere Trennlinie
        p.setPen(QPen(QColor(60, 60, 90, 220), 1))
        p.drawLine(int(rsi_r.left()), int(rsi_r.top()), int(rsi_r.right()), int(rsi_r.top()))
        # 30/70 Referenzlinien
        _level_styles = (
            (30, QColor(255, 100, 100, 200), QPen(QColor(255, 100, 100, 200), 1, Qt.PenStyle.DashLine)),
            (70, QColor(100, 220, 100, 200), QPen(QColor(100, 220, 100, 200), 1, Qt.PenStyle.DashLine)),
        )
        label_pen = QPen(QColor(200, 200, 200, 180))
        label_font = QFont("Arial", 7)
        for level, label_color, dash_pen in _level_styles:
            y = int(rsi_r.top() + rsi_r.height() * (1 - level / 100))
            p.setPen(dash_pen)
            p.drawLine(int(rsi_r.left()), y, int(rsi_r.right()), y)
            p.setPen(label_pen)
            p.setFont(label_font)
            p.drawText(int(rsi_r.right()) - 26, y - 2, str(level))
        # RSI-Linie — zip() schneidet automatisch auf die kürzere Liste ab
        path = QPainterPath()
        p.setPen(QPen(QColor(255, 140, 0), 1.5))
        started = False
        chart = self._chart
        if not getattr(data, "timestamps", None) or not getattr(data, "values", None):
            return
        for val, ts in zip(data.values, data.timestamps):
            x = chart._time_to_x(ts)
            if x < rsi_r.left() or x > rsi_r.right():
                continue
            y = rsi_r.top() + rsi_r.height() * (1 - val / 100)
            if not started:
                path.moveTo(x, y); started = True
            else:
                path.lineTo(x, y)
        p.drawPath(path)
        # Label oben links
        last_val = data.values[-1] if data.values else 0.0
        # Farbe je nach Überkauft/Überverkauft
        if last_val >= 70:
            val_color = QColor(100, 220, 100)
        elif last_val <= 30:
            val_color = QColor(255, 100, 100)
        else:
            val_color = QColor(255, 200, 100)
        p.setPen(QPen(val_color))
        p.setFont(QFont("Arial", 8))
        p.drawText(int(rsi_r.left()) + 4, int(rsi_r.top()) + 12,
                   f"RSI(14)  {last_val:.1f}")

    def _draw_volume(self, p: QPainter, vol_r: QRectF, data) -> None:
        if vol_r.height() < 5:
            return
        # Panel-Hintergrund
        p.fillRect(vol_r, QColor(14, 14, 26, 240))
        # Obere Trennlinie
        p.setPen(QPen(QColor(60, 60, 90, 220), 1))
        p.drawLine(int(vol_r.left()), int(vol_r.top()), int(vol_r.right()), int(vol_r.top()))

        chart = self._chart

        # Wenn alle Volumes 0 (Provider liefert kein Volumen) →
        # Candle-Range (High-Low) als Proxy verwenden, damit das Panel nie leer ist
        values     = list(getattr(data, "values",     []) or [])
        timestamps = list(getattr(data, "timestamps", []) or [])

        use_proxy = not values or max(values) < 1e-10
        if use_proxy and chart.candles:
            # sichtbare Candles als Basis
            start = max(0, chart.visible_first_index)
            end   = min(len(chart.candles), start + chart.visible_count)
            values     = [c.high - c.low for c in chart.candles[start:end]]
            timestamps = [c.timestamp    for c in chart.candles[start:end]]

        if not values or not timestamps:
            p.setPen(QPen(QColor(120, 120, 140)))
            p.setFont(QFont("Arial", 8))
            p.drawText(int(vol_r.left()) + 4, int(vol_r.top()) + 12, "Volume  (keine Daten)")
            return

        max_vol  = max(values) or 1
        candle_w = max(1.0, (vol_r.width() / max(len(values), 1)) * 0.7)

        for val, ts in zip(values, timestamps):
            x = chart._time_to_x(ts)
            if x < vol_r.left() or x > vol_r.right():
                continue
            bar_h = max(1.0, (val / max_vol) * vol_r.height())
            bar_y = vol_r.bottom() - bar_h
            intensity = int(120 + 135 * (val / max_vol))
            p.fillRect(QRectF(x - candle_w / 2, bar_y, candle_w, bar_h),
                       QColor(30, intensity, 180, 210))

        # Label
        p.setPen(QPen(QColor(180, 210, 255)))
        p.setFont(QFont("Arial", 8))
        label = "Volume (Range)" if use_proxy else f"Volume  max:{max_vol:,.0f}"
        p.drawText(int(vol_r.left()) + 4, int(vol_r.top()) + 12, label)

    def _build_indicator_path(self, data, chart) -> "QPainterPath | None":
        """Hilfsmethode: baut einen QPainterPath aus (timestamp, value)-Paaren."""
        if not getattr(data, "timestamps", None) or not getattr(data, "values", None):
            return None
        path = QPainterPath()
        for i, (val, ts) in enumerate(zip(data.values, data.timestamps)):
            x = chart._time_to_x(ts)
            y = chart._price_to_y(val)
            if i == 0:
                path.moveTo(x, y)
            else:
                path.lineTo(x, y)
        return path

    def _draw_line_indicator(self, p: QPainter, rect: QRectF, data) -> None:
        chart = self._chart
        path  = self._build_indicator_path(data, chart)
        if path is None:
            return
        p.setPen(QPen(QColor(getattr(data, "color", "#FFAA00")), 1))
        p.drawPath(path)

    def _draw_bollinger_bands(self, p: QPainter, rect: QRectF,
                               upper, mid, lower) -> None:
        chart = self._chart
        for d, style in (
            (upper, Qt.PenStyle.DashLine),
            (mid,   Qt.PenStyle.SolidLine),
            (lower, Qt.PenStyle.DashLine),
        ):
            path = self._build_indicator_path(d, chart)
            if path is None:
                continue
            p.setPen(QPen(QColor(getattr(d, "color", "#808080")), 1, style))
            p.drawPath(path)

    # ------------------------------------------------------------------
    # Layer 4 – Drawing Objects
    # ------------------------------------------------------------------

    def _draw_objects(self, p: QPainter, rect: QRectF) -> None:
        """Alle Objekte werden ausschließlich über wavebasis.draw_object() gerendert.
        Clipping auf chart_rect verhindert dass Objekte in Indikator-Panels ragen.
        """
        chart = self._chart
        if chart.objects_hidden:
            return

        # Linien-Alert-Registry (lazy, kein harter Import)
        try:
            from core.alert_engine import get_line_alert_registry
            registry = get_line_alert_registry()
        except ImportError:
            registry = None

        # Clipping: Objekte dürfen nur im chart_rect gezeichnet werden
        chart_rect, _, _ = self._sub_panel_rects(rect)
        p.save()
        p.setClipRect(chart_rect)

        for obj in chart.objects:
            if not obj.visible:
                continue
            try:
                if obj.kind == "channel":
                    self._draw_channel_object(p, obj)
                else:
                    chart.wavebasis.draw_object(chart, p, obj)
                # Glocken-Icon für aktive Linien-Alerts
                if registry is not None and registry.is_registered(obj.id):
                    self._draw_alert_bell(p, obj, chart_rect)
            except Exception as e:
                traceback.print_exc()
                if chart.debug_enabled:
                    print(f"[DRAW_ERR] {obj.kind}: {e}", flush=True)

        p.restore()

    def _draw_channel_object(self, p: QPainter, obj) -> None:
        """Rendert ein fertiges Channel-Objekt (2 parallele Linien + Füllung)."""
        chart = self._chart
        if len(obj.points) < 2:
            return
        t0, p0 = obj.points[0]
        t1, p1 = obj.points[1]
        offset = float(obj.extra.get("channel_offset_price", 0.0))

        x0 = chart._time_to_x(t0);  y0 = chart._price_to_y(p0)
        x1 = chart._time_to_x(t1);  y1 = chart._price_to_y(p1)
        x2 = chart._time_to_x(t0);  y2 = chart._price_to_y(p0 + offset)
        x3 = chart._time_to_x(t1);  y3 = chart._price_to_y(p1 + offset)

        color = QColor(obj.color if obj.color else "#FFFFFF")
        color.setAlpha(obj.alpha if obj.alpha else 200)

        # Füllfläche
        fill_color = QColor(color)
        fill_color.setAlpha(30)
        path = QPainterPath()
        path.moveTo(x0, y0); path.lineTo(x1, y1)
        path.lineTo(x3, y3); path.lineTo(x2, y2)
        path.closeSubpath()
        p.setBrush(QBrush(fill_color))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPath(path)

        # Linie 1
        p.setPen(QPen(color, obj.width if obj.width else 1.5))
        p.drawLine(QPointF(x0, y0), QPointF(x1, y1))
        # Linie 2
        p.setPen(QPen(color, obj.width if obj.width else 1.5))
        p.drawLine(QPointF(x2, y2), QPointF(x3, y3))

    # ------------------------------------------------------------------
    # Alert-Glocken-Icon
    # ------------------------------------------------------------------

    def _draw_alert_bell(self, p: QPainter, obj, chart_rect: QRectF) -> None:
        """
        Zeichnet ein kleines Glocken-Icon an den Anfangspunkt des Objekts.
        Farbe: Gold (#f0b90b), gefüllt.
        Sichtbar nur wenn der Startpunkt im chart_rect liegt.
        """
        chart = self._chart
        if not obj.points:
            return

        # Ankerpunkt: erster Punkteintrag des Objekts
        t0, pr0 = obj.points[0]
        x = chart._time_to_x(t0)
        y = chart._price_to_y(pr0)

        # Nur zeichnen wenn der Punkt im sichtbaren Bereich liegt
        if not chart_rect.contains(QPointF(x, y)):
            # Fallback: versuche mittleren Punkt (für lange EW-Wellen)
            if len(obj.points) >= 3:
                tm, prm = obj.points[len(obj.points) // 2]
                x = chart._time_to_x(tm)
                y = chart._price_to_y(prm)
                if not chart_rect.contains(QPointF(x, y)):
                    return
            else:
                return

        # Leicht versetzt damit das Icon nicht die Linie überlappt
        bx = x + 4.0
        by = y - 18.0

        gold   = QColor("#f0b90b")
        shadow = QColor(0, 0, 0, 120)

        r = 7.0  # Radius der Glocke (Grundkreis)

        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # Schatten
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(shadow))
        self._bell_path(p, bx + 1, by + 1, r)

        # Glocke (gefüllt, gold)
        p.setPen(QPen(gold.darker(130), 1.0))
        p.setBrush(QBrush(gold))
        self._bell_path(p, bx, by, r)

        p.restore()

    @staticmethod
    def _bell_path(p: QPainter, cx: float, cy: float, r: float) -> None:
        """
        Zeichnet eine stilisierte Glocken-Form:
          - Halbkreis-Kappe oben
          - Trapez-Körper
          - Kleines Rechteck als Klöppel
        """
        from PyQt6.QtCore import QRectF as _QRectF

        # Körper (Trapez via Path)
        path = QPainterPath()
        path.moveTo(cx - r * 0.35, cy - r * 0.10)   # oben links
        path.lineTo(cx + r * 0.35, cy - r * 0.10)   # oben rechts
        path.lineTo(cx + r * 0.55, cy + r * 0.75)   # unten rechts
        path.lineTo(cx - r * 0.55, cy + r * 0.75)   # unten links
        path.closeSubpath()
        p.drawPath(path)

        # Kappe (Halbkreis)
        p.drawChord(
            _QRectF(cx - r * 0.38, cy - r * 0.55, r * 0.76, r * 0.55),
            0, 180 * 16,
        )

        # Klöppel
        p.drawEllipse(QPointF(cx, cy + r * 0.85), r * 0.15, r * 0.15)

    def _draw_handles(self, p: QPainter, obj) -> None:
        """
        Visuelle Sprache:
        - Weißes Quadrat  = normaler Endpunkt / Längen-Handle
        - Cyan Kreis      = Hover-Endpunkt
        - Gelbe Raute     = Breiten-Handle (Mitte, nur bei Channel)
        - Gestrichelte Hilfslinie zwischen Punkten
        """
        chart     = self._chart
        hover_pos = chart._hover_pos
        r  = chart._handle_hit_radius
        hs = 5

        # ── Channel: eigene Handle-Darstellung ───────────────────────────
        if obj.kind == "channel" and len(obj.points) >= 2:
            t0, p0 = obj.points[0]
            t1, p1 = obj.points[1]
            offset = float(obj.extra.get("channel_offset_price", 0.0))
            x0, y0 = chart._time_to_x(t0), chart._price_to_y(p0)
            x1, y1 = chart._time_to_x(t1), chart._price_to_y(p1)
            x2, y2 = chart._time_to_x(t0), chart._price_to_y(p0 + offset)
            x3, y3 = chart._time_to_x(t1), chart._price_to_y(p1 + offset)
            xm1, ym1 = (x0 + x1) / 2, (y0 + y1) / 2
            xm2, ym2 = (x2 + x3) / 2, (y2 + y3) / 2

            # Füllfläche zwischen den Linien
            path = QPainterPath()
            path.moveTo(x0, y0); path.lineTo(x1, y1)
            path.lineTo(x3, y3); path.lineTo(x2, y2)
            path.closeSubpath()
            p.setBrush(QBrush(QColor(255, 200, 0, 15)))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawPath(path)

            # Linie 1 (fest)
            p.setPen(QPen(QColor(255, 200, 0, 220), 1.5))
            p.drawLine(QPointF(x0, y0), QPointF(x1, y1))
            # Linie 2 (versetzt, etwas heller)
            p.setPen(QPen(QColor(255, 200, 0, 160), 1.5))
            p.drawLine(QPointF(x2, y2), QPointF(x3, y3))

            def _is_hov(hx, hy):
                return (hover_pos is not None and
                        (hx - hover_pos.x())**2 + (hy - hover_pos.y())**2 <= r**2)

            def _endpoint(hx, hy):
                if _is_hov(hx, hy):
                    p.setPen(QPen(QColor(0, 220, 220), 2))
                    p.setBrush(QBrush(QColor(0, 220, 220, 200)))
                    p.drawEllipse(QPointF(hx, hy), r, r)
                else:
                    p.setPen(QPen(QColor(60, 60, 60), 1))
                    p.setBrush(QBrush(QColor(255, 255, 255, 230)))
                    p.drawRect(int(hx - hs), int(hy - hs), hs * 2, hs * 2)

            def _mid_handle(hx, hy):
                """Breiten-Handle als gelbe Raute."""
                if _is_hov(hx, hy):
                    p.setPen(QPen(QColor(0, 220, 220), 2))
                    p.setBrush(QBrush(QColor(0, 220, 220, 200)))
                else:
                    p.setPen(QPen(QColor(60, 60, 60), 1))
                    p.setBrush(QBrush(QColor(255, 180, 0, 230)))
                s = hs + 1
                diamond = QPainterPath()
                diamond.moveTo(hx,     hy - s)
                diamond.lineTo(hx + s, hy)
                diamond.lineTo(hx,     hy + s)
                diamond.lineTo(hx - s, hy)
                diamond.closeSubpath()
                p.drawPath(diamond)

            # Endpunkte Linie 1 (Länge ändern)
            _endpoint(x0, y0)
            _endpoint(x1, y1)
            # Mitte Linie 1 (Breite ändern)
            _mid_handle(xm1, ym1)
            # Endpunkte Linie 2
            _endpoint(x2, y2)
            _endpoint(x3, y3)
            # Mitte Linie 2 (Breite ändern)
            _mid_handle(xm2, ym2)
            return

        # ── Standard-Handles (alle anderen Tools) ────────────────────────
        for handle, hpos in chart._iter_object_handles(obj):
            hx, hy   = hpos.x(), hpos.y()
            is_hover = (hover_pos is not None and
                        (hpos.x() - hover_pos.x()) ** 2 + (hpos.y() - hover_pos.y()) ** 2
                        <= r ** 2)

            # fibo_extension / fibo_price / fibo_time: vertikaler Balken-Handle für t_end
            if handle.role == "fibo_end_time" and obj.kind in ("fibo_extension", "fibo_price", "fibo_time"):
                cr = chart._get_chart_rect()
                mid_y = cr.top() + cr.height() / 2
                if is_hover:
                    p.setPen(QPen(QColor(0, 220, 220), 2))
                    p.setBrush(QBrush(QColor(0, 220, 220, 200)))
                else:
                    p.setPen(QPen(QColor(255, 200, 0, 180), 1))
                    p.setBrush(QBrush(QColor(255, 200, 0, 160)))
                # Kleiner Griff-Kasten in der Mitte der vertikalen Linie
                p.drawRect(int(hx - hs), int(mid_y - hs), hs * 2, hs * 2)
                continue

            if is_hover:
                p.setPen(QPen(QColor(0, 220, 220), 2))
                p.setBrush(QBrush(QColor(0, 220, 220, 200)))
                p.drawEllipse(QPointF(hx, hy), r, r)
            else:
                p.setPen(QPen(QColor(60, 60, 60), 1))
                p.setBrush(QBrush(QColor(255, 255, 255, 230)))
                p.drawRect(int(hx - hs), int(hy - hs), hs * 2, hs * 2)

        if len(obj.points) >= 2:
            p.setPen(QPen(QColor(255, 255, 255, 60), 1, Qt.PenStyle.DashLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            # fibo_extension: Verbindungslinien nur für Punkte 0-1-2, nicht Punkt 4
            pts_to_connect = obj.points[:3] if obj.kind == "fibo_extension" else obj.points
            pts = [QPointF(chart._time_to_x(t), chart._price_to_y(pr))
                   for t, pr in pts_to_connect]
            for i in range(1, len(pts)):
                p.drawLine(pts[i - 1], pts[i])

    def _draw_validation_overlay(self, p: QPainter, obj) -> None:
        """Rote/orange Umrandung + Badges bei Elliott-Wellen-Regelverstößen."""
        chart      = self._chart
        val        = obj.extra.get("validation")
        if not val or not val.get("violations"):
            return
        violations   = val["violations"]
        has_errors   = any(v["severity"] == "error"   for v in violations)
        has_warnings = any(v["severity"] == "warning" for v in violations)
        if not has_errors and not has_warnings:
            return

        outline_color = (QColor(220, 50, 50, 180) if has_errors
                         else QColor(220, 150, 0, 180))

        if len(obj.points) >= 2:
            p.setPen(QPen(outline_color, 2, Qt.PenStyle.DashLine))
            pts_screen = [
                QPointF(chart._time_to_x(t), chart._price_to_y(pr))
                for t, pr in obj.points
            ]
            for i in range(1, len(pts_screen)):
                p.drawLine(pts_screen[i - 1], pts_screen[i])

        p.setFont(QFont("Arial", 8, QFont.Weight.Bold))
        for v in violations:
            wi = v.get("wave_index")
            if wi is not None and 0 <= wi < len(obj.points):
                pt = QPointF(chart._time_to_x(obj.points[wi][0]),
                             chart._price_to_y(obj.points[wi][1]))
                badge_color = (QColor(220, 50, 50) if v["severity"] == "error"
                               else QColor(220, 150, 0))
                p.setBrush(QBrush(badge_color))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawEllipse(pt, 8, 8)
                p.setPen(QPen(QColor(255, 255, 255)))
                p.drawText(int(pt.x()) - 4, int(pt.y()) + 4, "!")

    def _draw_active_tool_preview(self, p: QPainter, rect: QRectF) -> None:
        """Gestrichelte Vorschau während Tool-Platzierung."""
        chart  = self._chart
        tool   = chart.current_tool
        clicks = chart._tool_click_state.get(tool, [])

        # ── Channel-Vorschau (2 Phasen) ──────────────────────────────────
        if tool == "channel":
            hover = chart._hover_pos
            if len(clicks) == 0:
                return
            if len(clicks) == 1:
                # Phase 1: Linie 1 von A zur Maus
                x0 = chart._time_to_x(clicks[0][0])
                y0 = chart._price_to_y(clicks[0][1])
                p.setPen(QPen(QColor(255, 200, 0, 200), 1.5, Qt.PenStyle.DashLine))
                if hover:
                    p.drawLine(QPointF(x0, y0), hover)
                p.setBrush(QBrush(QColor(255, 200, 0)))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawEllipse(QPointF(x0, y0), 4, 4)
            elif len(clicks) == 2:
                # Phase 2: Linie 1 fest, Linie 2 parallel — nur vertikaler Versatz
                x0 = chart._time_to_x(clicks[0][0])
                y0 = chart._price_to_y(clicks[0][1])
                x1 = chart._time_to_x(clicks[1][0])
                y1 = chart._price_to_y(clicks[1][1])
                # Linie 1 (fest, durchgezogen)
                p.setPen(QPen(QColor(255, 200, 0, 220), 1.5))
                p.drawLine(QPointF(x0, y0), QPointF(x1, y1))
                # Linie 2: parallel — nur y-Versatz von Maus zu Linie 1
                if hover:
                    # Versatz = nur vertikale Differenz zwischen Maus und nächstem Punkt auf L1
                    # Vereinfacht: Offset = hover.y() - interpoliertes y auf Linie 1 bei hover.x()
                    if abs(x1 - x0) > 0:
                        t_ratio = (hover.x() - x0) / (x1 - x0)
                        y_on_l1 = y0 + t_ratio * (y1 - y0)
                    else:
                        y_on_l1 = (y0 + y1) / 2
                    offset_y = hover.y() - y_on_l1
                    x2, y2 = x0, y0 + offset_y
                    x3, y3 = x1, y1 + offset_y
                    p.setPen(QPen(QColor(255, 200, 0, 160), 1.5, Qt.PenStyle.DashLine))
                    p.drawLine(QPointF(x2, y2), QPointF(x3, y3))
                    # Füllung zwischen den Linien
                    path = QPainterPath()
                    path.moveTo(x0, y0)
                    path.lineTo(x1, y1)
                    path.lineTo(x3, y3)
                    path.lineTo(x2, y2)
                    path.closeSubpath()
                    p.setBrush(QBrush(QColor(255, 200, 0, 20)))
                    p.setPen(Qt.PenStyle.NoPen)
                    p.drawPath(path)
                # Punkte auf Linie 1
                p.setBrush(QBrush(QColor(255, 200, 0)))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawEllipse(QPointF(x0, y0), 4, 4)
                p.drawEllipse(QPointF(x1, y1), 4, 4)
            return

        # ── Standard-Vorschau (alle anderen Tools) ────────────────────────
        if not clicks:
            return
        p.setPen(QPen(QColor(255, 200, 0, 180), 1, Qt.PenStyle.DashLine))
        pts = [QPointF(chart._time_to_x(t), chart._price_to_y(pr)) for t, pr in clicks]
        for i in range(1, len(pts)):
            p.drawLine(pts[i - 1], pts[i])
        if chart._hover_pos:
            p.drawLine(pts[-1], chart._hover_pos)
        p.setBrush(QBrush(QColor(255, 200, 0)))
        p.setPen(Qt.PenStyle.NoPen)
        for pt in pts:
            p.drawEllipse(pt, 4, 4)

    # ------------------------------------------------------------------
    # Layer 6 – Subwaves Overlay (TODO)
    # ------------------------------------------------------------------

    def _draw_subwaves_overlay(self, p: QPainter, rect: QRectF) -> None:
        """
        Subwaves-Overlay — zeichnet Vorschau-Punkte wenn Payload vorhanden.

        Payload-Format (chart._next_subwaves_overlay):
            {
                "kind":   str,               # z.B. "ew_impulse"
                "points": [(t, price), ...],
                "labels": ["0","1","2",...],
                "color":  "#RRGGBB",
                "locked": bool,
            }
        """
        chart   = self._chart
        payload = chart._next_subwaves_overlay
        if not payload:
            return
        points = payload.get("points", [])
        labels = payload.get("labels", [])
        color  = QColor(payload.get("color", "#00BFFF"))
        color.setAlpha(180)

        if len(points) < 2:
            return

        # Verbindungslinien gestrichelt
        pen = QPen(color, 1, Qt.PenStyle.DashLine)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        pts_screen = [
            QPointF(chart._time_to_x(t), chart._price_to_y(pr))
            for t, pr in points
        ]
        for i in range(1, len(pts_screen)):
            p.drawLine(pts_screen[i - 1], pts_screen[i])

        # Punkte + Labels
        p.setFont(QFont("Arial", 8, QFont.Weight.Bold))
        for i, (pt, sc) in enumerate(zip(points, pts_screen)):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(color))
            p.drawEllipse(sc, 5, 5)
            if i < len(labels):
                p.setPen(QPen(QColor(255, 255, 255, 210)))
                p.drawText(int(sc.x()) + 7, int(sc.y()) - 4, labels[i])

    # ------------------------------------------------------------------
    # Layer 7 – UI-Overlays
    # ------------------------------------------------------------------

    def _draw_pip_messer(self, p: QPainter, rect: QRectF) -> None:
        chart = self._chart
        if not chart._pip_messer_mode or not chart._pip_start_pos or not chart._hover_pos:
            return
        p.setPen(QPen(QColor(255, 255, 0), 2))
        p.drawLine(chart._pip_start_pos, chart._hover_pos)
        pip   = 0.01 if "JPY" in chart.symbol else 0.0001
        p1    = chart._y_to_price(chart._pip_start_pos.y())
        p2    = chart._y_to_price(chart._hover_pos.y())
        pips  = abs(p2 - p1) / pip
        label = f"{pips:.1f} pips"
        mid   = QPointF(
            (chart._pip_start_pos.x() + chart._hover_pos.x()) / 2,
            (chart._pip_start_pos.y() + chart._hover_pos.y()) / 2,
        )
        p.setFont(QFont("Arial", 11, QFont.Weight.Bold))
        p.fillRect(int(mid.x()) - 30, int(mid.y()) - 14, 80, 20, QColor(0, 0, 0, 180))
        p.setPen(QPen(QColor(255, 255, 0)))
        p.drawText(mid, label)

    def _draw_zoom_selection(self, p: QPainter, rect: QRectF) -> None:
        chart = self._chart
        if not chart._zoom_selection_rect:
            return
        p.setPen(QPen(QColor(255, 255, 0, 180), 2, Qt.PenStyle.DashLine))
        p.setBrush(QBrush(QColor(255, 255, 0, 25)))
        p.drawRect(chart._zoom_selection_rect)

    def _draw_easter_egg_effects(self, p: QPainter, rect: QRectF) -> None:
        chart = self._chart
        if not chart._easter_egg_mode:
            return
        p.setPen(QPen(QColor(255, 0, 255, 50), 2))
        for i in range(5):
            y = rect.top() + (i + 1) * rect.height() / 6
            p.drawLine(int(rect.left()), int(y), int(rect.right()), int(y))
        # Zufallspixel: nur neu generieren wenn sich Größe oder Generation geändert hat.
        # _easter_egg_generation wird in ChartView.__init__ auf 0 gesetzt und bei
        # jeder Aktivierung in ChartInteraction._activate_easter_egg inkrementiert.
        cache_key = (int(rect.width()), int(rect.height()), chart._easter_egg_generation)
        if not self._egg_dots or self._egg_dots_key != cache_key:
            self._egg_dots_key = cache_key
            self._egg_dots = [
                (random.randint(int(rect.left()), max(int(rect.left()), int(rect.right()) - 1)),
                 random.randint(int(rect.top()),  max(int(rect.top()),  int(rect.bottom()) - 1)),
                 random.randint(2, 7),
                 random.randint(100, 255), random.randint(100, 255),
                 random.randint(100, 255), random.randint(60, 200))
                for _ in range(15)
            ]
        for x, y, s, r, g, b, a in self._egg_dots:
            p.fillRect(x, y, s, s, QColor(r, g, b, a))

    # ------------------------------------------------------------------
    # EW Snap-Ziele (MotiveWave-Style: alle Punkte leuchten beim Tool-Einsatz)
    # ------------------------------------------------------------------

    def _draw_ew_snap_targets(self, p: QPainter, rect: QRectF) -> None:
        """
        Zeigt alle EW-Wellenpunkte als potenzielle Snap-Ziele wenn ein
        Zeichenwerkzeug aktiv ist — wie MotiveWave.

        Drei Zustaende pro Punkt:
          normal   : kleiner offener Kreis (immer sichtbar wenn Tool aktiv)
          hover    : groesserer Kreis, heller (Cursor in Naehe)
          snapped  : solid + Kreuz (= _draw_snap_preview uebernimmt das)
        """
        chart = self._chart
        if chart.current_tool not in chart.TOOL_CLICKS:
            return
        if not chart.objects:
            return

        snap_pos   = getattr(chart, '_snap_preview_screen', None)
        hover_pos  = getattr(chart, '_hover_pos', None)
        chart_rect = chart._get_chart_rect()

        for obj in chart.objects:
            if not obj.kind.startswith("ew_") or not obj.visible:
                continue
            for pt in obj.points:
                sx = chart._time_to_x(pt[0])
                sy = chart._price_to_y(pt[1])

                # Ausserhalb des sichtbaren Bereichs ueberspringen
                if not chart_rect.contains(QPointF(sx, sy)):
                    continue

                # Ist dieser Punkt gerade eingerastet? Dann ueberspringen —
                # _draw_snap_preview zeichnet ihn bereits prominent.
                if snap_pos is not None:
                    dx = abs(snap_pos.x() - sx)
                    dy = abs(snap_pos.y() - sy)
                    if dx < 2 and dy < 2:
                        continue

                # Hover-Zustand: Cursor in Naehe (< 30px)
                is_hover = False
                if hover_pos is not None:
                    hd2 = (hover_pos.x() - sx) ** 2 + (hover_pos.y() - sy) ** 2
                    is_hover = hd2 < 30 ** 2

                if is_hover:
                    # Hover: groesserer Kreis, hell gold, leicht gefuellt
                    r = 8.0
                    color_ring = QColor(255, 210, 60, 230)
                    color_fill = QColor(255, 210, 60, 50)
                    color_dot  = QColor(255, 230, 120, 255)
                    dot_r      = 3.0
                else:
                    # Normal: kleiner Ring, gedaempft gold
                    r = 5.5
                    color_ring = QColor(255, 190, 40, 130)
                    color_fill = QColor(255, 190, 40, 20)
                    color_dot  = QColor(255, 210, 80, 180)
                    dot_r      = 2.0

                p.setPen(QPen(color_ring, 1.2))
                p.setBrush(QBrush(color_fill))
                p.drawEllipse(QPointF(sx, sy), r, r)

                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(color_dot)
                p.drawEllipse(QPointF(sx, sy), dot_r, dot_r)

        p.setPen(QPen(QColor(150, 150, 150)))
        p.setBrush(Qt.BrushStyle.NoBrush)

    # ------------------------------------------------------------------
    # Snap-Preview (Magnet-Indikator wie MotiveWave)
    # ------------------------------------------------------------------

    def _draw_snap_preview(self, p: QPainter, rect: QRectF) -> None:
        """
        Zeigt visuelles Einrast-Feedback wenn der Cursor in Snap-Reichweite
        eines EW-Punktes oder Kerzen-OHLC-Preises ist.

        EW-Snap:     goldener Kreis mit Kreuz (hohe Prioritaet)
        Candle-Snap: cyan-blauer Kreis
        """
        chart = self._chart
        snap_pos  = getattr(chart, '_snap_preview_screen', None)
        snap_kind = getattr(chart, '_snap_preview_kind',   None)
        if snap_pos is None or snap_kind is None:
            return
        # Nur waehrend aktives Zeichenwerkzeug
        if chart.current_tool not in chart.TOOL_CLICKS:
            return

        sx, sy = snap_pos.x(), snap_pos.y()

        if snap_kind == "ew":
            # Gold: EW-Wellenpunkt hat hoechste Prioritaet
            outer_color = QColor(255, 200,  40, 220)
            inner_color = QColor(255, 220, 100, 255)
            cross_color = QColor(255, 255, 255, 200)
            outer_r, inner_r = 10.0, 4.0
        else:
            # Cyan: Kerzen OHLC
            outer_color = QColor( 40, 200, 255, 200)
            inner_color = QColor(120, 230, 255, 255)
            cross_color = QColor(255, 255, 255, 180)
            outer_r, inner_r = 9.0, 3.5

        # Aeusserer Ring
        p.setPen(QPen(outer_color, 1.8))
        p.setBrush(QBrush(QColor(outer_color.red(), outer_color.green(),
                                  outer_color.blue(), 40)))
        p.drawEllipse(QPointF(sx, sy), outer_r, outer_r)

        # Innerer Punkt
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(inner_color)
        p.drawEllipse(QPointF(sx, sy), inner_r, inner_r)

        # Kreuz
        arm = outer_r + 4.0
        p.setPen(QPen(cross_color, 1.2))
        p.drawLine(QPointF(sx - arm, sy), QPointF(sx - outer_r - 1, sy))
        p.drawLine(QPointF(sx + outer_r + 1, sy), QPointF(sx + arm, sy))
        p.drawLine(QPointF(sx, sy - arm), QPointF(sx, sy - outer_r - 1))
        p.drawLine(QPointF(sx, sy + outer_r + 1), QPointF(sx, sy + arm))

        p.setPen(QPen(QColor(150, 150, 150)))
        p.setBrush(Qt.BrushStyle.NoBrush)

    # ------------------------------------------------------------------
    # Layer 8 – Crosshair
    # ------------------------------------------------------------------

    def _draw_crosshair(self, p: QPainter, rect: QRectF) -> None:
        chart = self._chart
        if not chart._hover_pos or not chart.candles:
            return
        pos        = chart._hover_pos
        x, y       = pos.x(), pos.y()
        chart_rect = chart._get_chart_rect()
        if x < 0 or y < 0 or x > chart.width() or y > chart.height():
            return

        p.setPen(QPen(QColor(200, 200, 200, 90), 1, Qt.PenStyle.DashLine))
        p.drawLine(QPointF(chart_rect.left(), y), QPointF(chart_rect.right(), y))
        p.drawLine(QPointF(x, chart_rect.top()), QPointF(x, chart_rect.bottom()))

        price = chart._y_to_price(y)
        t     = chart._x_to_time(x)

        candle_info = ""
        idx = bisect.bisect_left(chart._candles_ts, t)
        idx = max(0, min(idx, len(chart.candles) - 1))
        c   = chart.candles[idx]
        candle_info = (
            f"O:{self.format_price(c.open)}  H:{self.format_price(c.high)}"
            f"  L:{self.format_price(c.low)}  C:{self.format_price(c.close)}"
        )

        # Preis-Label rechts (abgerundet)
        price_str = self.format_price(price)
        font = QFont("Menlo", 9)
        font.setBold(True)
        p.setFont(font)
        fm   = p.fontMetrics()
        pw   = fm.horizontalAdvance(price_str) + 14
        ph   = fm.height() + 6
        px_l = chart_rect.right() + 1
        py_l = y - ph / 2
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(40, 100, 200, 240))
        p.drawRoundedRect(QRectF(px_l, py_l, pw, ph), 4, 4)
        p.setPen(QPen(QColor(255, 255, 255)))
        p.drawText(QRectF(px_l, py_l, pw, ph), Qt.AlignmentFlag.AlignCenter, price_str)

        # Datum-Label unten (abgerundet)
        dt_cursor = _dt.datetime.utcfromtimestamp(t).strftime("%Y-%m-%d %H:%M")
        dw    = fm.horizontalAdvance(dt_cursor) + 14
        dh    = fm.height() + 6
        dx_l  = max(0, min(x - dw / 2, chart.width() - dw))
        dy_l  = chart_rect.bottom() + 2
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(40, 100, 200, 240))
        p.drawRoundedRect(QRectF(dx_l, dy_l, dw, dh), 4, 4)
        p.setPen(QPen(QColor(255, 255, 255)))
        p.drawText(QRectF(dx_l, dy_l, dw, dh), Qt.AlignmentFlag.AlignCenter, dt_cursor)

        # OHLC-Info oben links (abgerundet)
        if candle_info:
            iw = fm.horizontalAdvance(candle_info) + 16
            ih = ph
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(20, 20, 32, 210))
            p.drawRoundedRect(QRectF(chart_rect.left(), chart_rect.top(), iw, ih), 4, 4)
            p.setPen(QPen(QColor(210, 210, 215)))
            p.drawText(QRectF(chart_rect.left() + 8, chart_rect.top(), iw, ih),
                       Qt.AlignmentFlag.AlignVCenter, candle_info)

    # ------------------------------------------------------------------
    # Layer 9 – Bid/Ask Rechtecke
    # ------------------------------------------------------------------

    def _draw_open_positions(self, p: QPainter, rect: QRectF) -> None:
        """
        Zeichnet offene Positionen als horizontale Linien:
          - Einstiegspreis: weiß/grau (gestrichelt) mit Label "Long 0.10 / Short 0.10"
          - SL der Position: rot (durchgezogen, dünner)
          - TP der Position: grün (durchgezogen, dünner)
          - P&L Label rechts
        """
        chart     = self._chart
        positions = getattr(chart, "_open_positions", [])
        if not positions:
            return

        font = QFont("Arial", 10)
        font.setBold(True)
        p.setFont(font)
        fm = p.fontMetrics()

        for pos in positions:
            side         = (pos.get("side") or "").upper()
            size         = pos.get("size",        0.0)
            entry        = pos.get("entry_price", 0.0)
            sl_p         = pos.get("sl",          None)
            tp_p         = pos.get("tp",          None)
            pnl          = pos.get("pnl",         0.0)
            is_long      = side in ("BUY", "LONG")
            pos_color    = QColor(38, 166, 154) if is_long else QColor(239, 83, 80)
            pnl_color    = QColor(38, 166, 154) if pnl >= 0 else QColor(239, 83, 80)

            if entry <= 0:
                continue

            entry_y = chart._price_to_y(entry)

            # ── Einstiegspreis-Linie ───────────────────────────────────
            if rect.top() <= entry_y <= rect.bottom():
                pen = QPen(pos_color, 1, Qt.PenStyle.DashLine)
                p.setPen(pen)
                p.drawLine(QPointF(rect.left(), entry_y),
                           QPointF(rect.right() - 160, entry_y))

                direction  = "▲ Long" if is_long else "▼ Short"
                entry_text = f"{direction}  {size:.2f}  @{self.format_price(entry)}"
                pnl_text   = f"{'+'if pnl>=0 else ''}{pnl:.2f}$"
                full_text  = f"{entry_text}   {pnl_text}"

                lbl_w = fm.horizontalAdvance(full_text) + 14
                lbl_h = fm.height() + 6
                lbl_x = rect.right() - lbl_w - 4
                lbl_y = entry_y - lbl_h / 2

                # Hintergrund
                p.setPen(Qt.PenStyle.NoPen)
                bg = QColor(pos_color)
                bg.setAlpha(180)
                p.setBrush(bg)
                p.drawRoundedRect(QRectF(lbl_x, lbl_y, lbl_w, lbl_h), 3, 3)

                # P&L farbig
                p.setPen(QPen(QColor(255, 255, 255)))
                p.drawText(QRectF(lbl_x, lbl_y, lbl_w - 60, lbl_h),
                           Qt.AlignmentFlag.AlignCenter, entry_text)
                p.setPen(QPen(pnl_color))
                p.drawText(QRectF(lbl_x + lbl_w - 58, lbl_y, 56, lbl_h),
                           Qt.AlignmentFlag.AlignCenter, pnl_text)

            # ── SL der Position ────────────────────────────────────────
            if sl_p and sl_p > 0:
                sl_y = chart._price_to_y(float(sl_p))
                if rect.top() <= sl_y <= rect.bottom():
                    p.setPen(QPen(QColor(239, 83, 80), 1, Qt.PenStyle.SolidLine))
                    p.drawLine(QPointF(rect.left(), sl_y),
                               QPointF(rect.right() - 50, sl_y))
                    sl_lbl = f"SL {self.format_price(float(sl_p))}"
                    lw = fm.horizontalAdvance(sl_lbl) + 10
                    lh = fm.height() + 4
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QColor(239, 83, 80, 180))
                    p.drawRoundedRect(QRectF(rect.right()-lw-4, sl_y-lh/2, lw, lh), 2, 2)
                    p.setPen(QPen(QColor(255, 255, 255)))
                    p.drawText(QRectF(rect.right()-lw-4, sl_y-lh/2, lw, lh),
                               Qt.AlignmentFlag.AlignCenter, sl_lbl)

            # ── TP der Position ────────────────────────────────────────
            if tp_p and tp_p > 0:
                tp_y = chart._price_to_y(float(tp_p))
                if rect.top() <= tp_y <= rect.bottom():
                    p.setPen(QPen(QColor(38, 166, 154), 1, Qt.PenStyle.SolidLine))
                    p.drawLine(QPointF(rect.left(), tp_y),
                               QPointF(rect.right() - 50, tp_y))
                    tp_lbl = f"TP {self.format_price(float(tp_p))}"
                    lw = fm.horizontalAdvance(tp_lbl) + 10
                    lh = fm.height() + 4
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QColor(38, 166, 154, 180))
                    p.drawRoundedRect(QRectF(rect.right()-lw-4, tp_y-lh/2, lw, lh), 2, 2)
                    p.setPen(QPen(QColor(255, 255, 255)))
                    p.drawText(QRectF(rect.right()-lw-4, tp_y-lh/2, lw, lh),
                               Qt.AlignmentFlag.AlignCenter, tp_lbl)

    def _draw_sl_tp_lines(self, p: QPainter, rect: QRectF) -> None:
        """Zeichnet SL (rot) und TP (grün) als horizontale Linien mit Label."""
        chart = self._chart
        lines = []
        if chart._sl_price > 0:
            lines.append((chart._sl_price, QColor(239, 83, 80),  "SL"))
        if chart._tp_price > 0:
            lines.append((chart._tp_price, QColor(38, 166, 154), "TP"))
        if not lines:
            return

        font = QFont("Arial", 10)
        font.setBold(True)
        p.setFont(font)
        fm = p.fontMetrics()

        for price, color, label in lines:
            y = chart._price_to_y(price)
            if y < rect.top() or y > rect.bottom():
                continue

            # Gestrichelte Linie
            pen = QPen(color, 1, Qt.PenStyle.DashLine)
            p.setPen(pen)
            p.drawLine(QPointF(rect.left(), y), QPointF(rect.right() - 80, y))

            # Preis-Label rechts
            price_str = self.format_price(price)
            lbl_text  = f"{label}  {price_str}"
            lbl_w     = fm.horizontalAdvance(lbl_text) + 12
            lbl_h     = fm.height() + 6
            lbl_x     = rect.right() - lbl_w - 4
            lbl_y     = y - lbl_h / 2

            # Hintergrund
            p.setPen(Qt.PenStyle.NoPen)
            bg = QColor(color)
            bg.setAlpha(200)
            p.setBrush(bg)
            p.drawRoundedRect(QRectF(lbl_x, lbl_y, lbl_w, lbl_h), 3, 3)

            # Text
            p.setPen(QPen(QColor(255, 255, 255)))
            p.drawText(
                QRectF(lbl_x, lbl_y, lbl_w, lbl_h),
                Qt.AlignmentFlag.AlignCenter,
                lbl_text,
            )

        # Drag-Cursor wenn Maus über Linie
        hit = chart.sl_tp_hit_test(
            getattr(chart, "_hover_pos", None) and chart._hover_pos.y() or -999
        )
        if hit:
            chart.setCursor(Qt.CursorShape.SizeVerCursor)

    def _draw_bid_ask(self, p: QPainter, rect: QRectF) -> None:
        chart       = self._chart
        display_bid = chart._bid
        display_ask = chart._ask
        if display_bid <= 0 and display_ask <= 0:
            if not chart.candles:
                # Rects leeren damit Klick-Tests ins Leere gehen
                chart._bid_rect = QRectF()
                chart._ask_rect = QRectF()
                return
            price       = chart.candles[-1].close
            display_bid = price
            display_ask = price

        margin_x = 10
        margin_y = 10
        box_w    = 110
        box_h    = 36
        gap      = 8

        font = QFont("Arial", 13)
        font.setBold(True)
        p.setFont(font)

        # Bid (rot)
        bid_x = margin_x
        bid_y = margin_y
        chart._bid_rect = QRectF(bid_x, bid_y, box_w, box_h)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(180, 30, 30, 220))
        p.drawRoundedRect(chart._bid_rect, 6, 6)
        p.setPen(QPen(QColor(255, 255, 255)))
        p.drawText(chart._bid_rect, Qt.AlignmentFlag.AlignCenter,
                   self.format_price(display_bid))

        # Ask (blau)
        ask_x = margin_x + box_w + gap
        ask_y = margin_y
        chart._ask_rect = QRectF(ask_x, ask_y, box_w, box_h)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(30, 100, 200, 220))
        p.drawRoundedRect(chart._ask_rect, 6, 6)
        p.setPen(QPen(QColor(255, 255, 255)))
        p.drawText(chart._ask_rect, Qt.AlignmentFlag.AlignCenter,
                   self.format_price(display_ask))

        p.setPen(QPen(QColor(150, 150, 150)))
        p.setBrush(Qt.BrushStyle.NoBrush)

    # ------------------------------------------------------------------
    # Layer 10 – Aktueller Preis
    # ------------------------------------------------------------------

    def _draw_current_price_label(self, p: QPainter, rect: QRectF) -> None:
        """Gestrichelte Linie + blaues Label auf Y-Achse für aktuellen Preis."""
        chart = self._chart
        if not chart.candles or chart._vis_span == 0:
            return

        price = chart._bid if chart._bid > 0 else chart.candles[-1].close
        if price < chart._vis_low or price > chart._vis_high:
            return

        y          = chart._price_to_y(price)
        chart_rect = chart._get_chart_rect()
        label      = self.format_price(price)

        pen = QPen(QColor(41, 98, 255, 160))
        pen.setStyle(Qt.PenStyle.DashLine)
        pen.setWidth(1)
        p.setPen(pen)
        p.drawLine(int(chart_rect.left()), int(y), int(chart_rect.right()), int(y))

        # Puls-Punkt rechts an der Linie — liest den vom Timer vorberechneten Wert
        pulse_alpha = chart.pulse_alpha
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(41, 98, 255, pulse_alpha // 3))
        p.drawEllipse(QPointF(chart_rect.right() - 1, y), 7, 7)
        p.setBrush(QColor(41, 98, 255, pulse_alpha))
        p.drawEllipse(QPointF(chart_rect.right() - 1, y), 3, 3)

        font = QFont("Menlo", 9)
        font.setBold(True)
        p.setFont(font)
        fm    = p.fontMetrics()
        pad_x = 7
        pad_y = 4
        lw    = fm.horizontalAdvance(label) + pad_x * 2
        lh    = fm.height() + pad_y * 2
        lx    = chart_rect.right() + 2
        ly    = y - lh / 2

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(41, 98, 255))
        p.drawRoundedRect(QRectF(lx, ly, lw, lh), 4, 4)
        p.setPen(QPen(QColor(255, 255, 255)))
        p.drawText(QRectF(lx, ly, lw, lh), Qt.AlignmentFlag.AlignCenter, label)
        p.setPen(QPen(QColor(150, 150, 150)))
        p.setBrush(Qt.BrushStyle.NoBrush)

    # ------------------------------------------------------------------
    # Layer 11 – Magnifier (Lupe)
    # ------------------------------------------------------------------

    def _draw_magnifier_drag_preview(self, p: QPainter) -> None:
        """Zeigt das temporäre Rechteck während der Nutzer die Lupe aufzieht."""
        chart = self._chart
        drag_rect = getattr(chart, '_magnifier_drag_rect', None)
        if not drag_rect:
            return
        p.setPen(QPen(QColor(240, 185, 11, 200), 2, Qt.PenStyle.DashLine))
        p.setBrush(QBrush(QColor(240, 185, 11, 18)))
        p.drawRoundedRect(drag_rect, 4, 4)
        p.setFont(QFont("Arial", 9))
        p.setPen(QPen(QColor(240, 185, 11, 200)))
        p.drawText(
            QRectF(drag_rect.left() + 6, drag_rect.top() + 4,
                   drag_rect.width() - 12, 18),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            "🔍 Lupe"
        )

    def _draw_magnifier_overlay(self, p: QPainter, rect: QRectF) -> None:
        """
        Zeichnet die persistente Magnifier-Box (MotiveWave-Style).
        Rendert Candles für den gewählten Zeitbereich in das Overlay-Rect,
        ohne den Haupt-Chart zu beeinflussen.
        """
        import bisect as _bisect
        chart = self._chart

        mag_rect = chart._magnifier_rect
        t_start  = chart._magnifier_t_start
        t_end    = chart._magnifier_t_end

        if not chart.candles or t_end <= t_start or mag_rect.width() < 20:
            return

        # ── Hintergrund & Rahmen ─────────────────────────────────────────
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(11, 14, 17, 245))
        p.drawRoundedRect(mag_rect, 6, 6)

        p.setPen(QPen(QColor(240, 185, 11), 2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(mag_rect, 6, 6)

        # ── Candles filtern ──────────────────────────────────────────────
        ts_list = chart._candles_ts
        i_start = max(0, _bisect.bisect_left(ts_list, t_start) - 1)
        i_end   = min(len(chart.candles),
                      _bisect.bisect_right(ts_list, t_end) + 1)
        sub_candles = chart.candles[i_start:i_end]

        if not sub_candles:
            p.setPen(QPen(QColor(150, 150, 150)))
            p.setFont(QFont("Arial", 9))
            p.drawText(mag_rect, Qt.AlignmentFlag.AlignCenter, "Keine Daten")
            self._draw_magnifier_ui(p, mag_rect)
            return

        # ── Preisspanne ──────────────────────────────────────────────────
        title_h = 20
        low  = min(c.low  for c in sub_candles)
        high = max(c.high for c in sub_candles)
        span = high - low or 1.0
        low  -= span * 0.06
        high += span * 0.06
        span  = high - low

        inner = QRectF(
            mag_rect.left()   + 2,
            mag_rect.top()    + 2 + title_h,
            mag_rect.width()  - 4,
            mag_rect.height() - 4 - title_h,
        )
        if inner.height() < 20 or inner.width() < 20:
            self._draw_magnifier_ui(p, mag_rect)
            return

        # ── Lokale Koordinaten-Helfer ────────────────────────────────────
        t_range = t_end - t_start or 1.0

        def mag_t_to_x(t: float) -> float:
            return inner.left() + (t - t_start) / t_range * inner.width()

        def mag_p_to_y(price: float) -> float:
            return inner.top() + (high - price) / span * inner.height()

        # ── Clipping ────────────────────────────────────────────────────
        p.save()
        p.setClipRect(inner)

        # Grid (3 horizontale Linien)
        p.setPen(QPen(QColor(255, 255, 255, 18), 1))
        for i in range(1, 4):
            gy = inner.top() + inner.height() * i / 4
            p.drawLine(QPointF(inner.left(), gy), QPointF(inner.right(), gy))

        # ── Kerzen ───────────────────────────────────────────────────────
        n_visible = max(1, i_end - i_start)
        slot_w    = inner.width() / max(n_visible, 1)
        cw        = max(1.5, slot_w * 0.75)

        tc         = get_theme().chart
        color_up   = QColor(tc.candle_up)
        color_down = QColor(tc.candle_down)

        for c in sub_candles:
            cx     = mag_t_to_x(c.timestamp)
            high_y = mag_p_to_y(c.high)
            low_y  = mag_p_to_y(c.low)
            open_y = mag_p_to_y(c.open)
            cls_y  = mag_p_to_y(c.close)
            color  = color_up if c.close >= c.open else color_down

            p.setPen(QPen(color, 1))
            p.drawLine(QPointF(cx, high_y), QPointF(cx, low_y))
            if cw > 2:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(color)
                p.drawRect(QRectF(
                    cx - cw / 2, min(open_y, cls_y),
                    cw, max(1.0, abs(cls_y - open_y))
                ))

        p.restore()

        # ── Preis-Labels rechts ──────────────────────────────────────────
        p.setFont(QFont("Menlo", 7))
        fm   = p.fontMetrics()
        for i in range(4):
            price = low + (high - low) * i / 3
            y     = mag_p_to_y(price)
            if y < inner.top() or y > inner.bottom():
                continue
            lbl = self.format_price(price)
            lw  = fm.horizontalAdvance(lbl) + 6
            lh  = fm.height() + 2
            lx  = mag_rect.right() - lw - 1
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(20, 22, 30, 200))
            p.drawRoundedRect(QRectF(lx, y - lh / 2, lw, lh), 2, 2)
            p.setPen(QPen(QColor(180, 180, 190)))
            p.drawText(QRectF(lx, y - lh / 2, lw, lh),
                       Qt.AlignmentFlag.AlignCenter, lbl)

        self._draw_magnifier_ui(p, mag_rect)

    def _draw_magnifier_ui(self, p: QPainter, mag_rect: QRectF) -> None:
        """Titelleiste und Close-Button der Lupe."""
        import datetime as _dt2
        chart = self._chart

        try:
            fmt   = lambda ts: _dt2.datetime.utcfromtimestamp(ts).strftime("%m-%d %H:%M")
            title = f"  {fmt(chart._magnifier_t_start)} – {fmt(chart._magnifier_t_end)}"
        except Exception:
            title = "  Lupe"

        p.setFont(QFont("Menlo", 8))
        p.setPen(QPen(QColor(200, 175, 80)))
        p.drawText(
            QRectF(mag_rect.left(), mag_rect.top() + 2,
                   mag_rect.width() - 22, 18),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            title
        )

        # Close-Button (×) oben rechts
        close_s = 16
        close_x = mag_rect.right()  - close_s - 3
        close_y = mag_rect.top()    + 3
        close_r = QRectF(close_x, close_y, close_s, close_s)
        chart._magnifier_close_rect = close_r   # für Hit-Test in Interaction

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(60, 30, 30, 210))
        p.drawRoundedRect(close_r, 3, 3)

        p.setPen(QPen(QColor(220, 80, 80), 1.8))
        m = 4
        p.drawLine(
            QPointF(close_x + m,           close_y + m),
            QPointF(close_x + close_s - m, close_y + close_s - m)
        )
        p.drawLine(
            QPointF(close_x + close_s - m, close_y + m),
            QPointF(close_x + m,           close_y + close_s - m)
        )
        p.setPen(QPen(QColor(150, 150, 150)))
        p.setBrush(Qt.BrushStyle.NoBrush)

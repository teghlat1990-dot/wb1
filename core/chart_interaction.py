"""
core/chart_interaction.py
-------------------------
Alle Event-Handler, Tool-Logik, Hit-Tests und Zoom-Operationen für ChartView.

Vorher: ~400 Zeilen direkt in ChartView
Jetzt:  Eigene Klasse, ChartView delegiert alle Qt-Events hierher.

Verwendung in ChartView:
    def mousePressEvent(self, event):
        self._interaction.mouse_press(event)

    def keyPressEvent(self, event):
        self._interaction.key_press(event)
"""

from __future__ import annotations

import bisect
import time as _time
import datetime as _dt
from typing import TYPE_CHECKING, Tuple

from PyQt6.QtCore import Qt, QRectF, QPointF
from PyQt6.QtGui import QMouseEvent, QWheelEvent, QKeyEvent
from PyQt6.QtWidgets import QDialog, QMenu

if TYPE_CHECKING:
    from core.chart_view import ChartView, DrawingObject

from utils.geometry import clamp, point_segment_distance_squared

# HitResult und DragContext leben in core.chart_types — kein Zirkel mehr.
from core.chart_types import HitResult, DragContext  # noqa: E402

# InteractionState kommt aus core.objects.base (kein Zirkel zu chart_view).
try:
    from core.objects.base import InteractionState
except ImportError:
    from core.fallbacks import InteractionState  # type: ignore[no-redef]


class ChartInteraction:
    """Verantwortlich für alle Benutzer-Interaktionen von ChartView."""

    def __init__(self, chart: "ChartView") -> None:
        self._chart = chart

    # ------------------------------------------------------------------
    # Mouse Events
    # ------------------------------------------------------------------

    def mouse_press(self, event: QMouseEvent) -> None:
        chart = self._chart
        pos   = event.position()

        # Bid/Ask Klick (vor chart_rect check!)
        if event.button() == Qt.MouseButton.LeftButton:
            if chart._bid_rect.contains(pos):
                chart.bid_clicked.emit(chart.symbol, chart._bid)
                return
            if chart._ask_rect.contains(pos):
                chart.ask_clicked.emit(chart.symbol, chart._ask)
                return

        # Zoom-Modus: Startpunkt vor chart_rect-Guard setzen
        if chart._zoom_mode and event.button() == Qt.MouseButton.LeftButton:
            if not chart._zoom_selection_start:
                chart._zoom_selection_start = pos
                chart._emit_status("🔍 Zoom: Bereich ziehen")
            return

        # Viewport-Zoom-Modus (Doppelklick): Startpunkt setzen
        if chart._viewport_zoom_mode and event.button() == Qt.MouseButton.LeftButton:
            chart._viewport_zoom_start = pos
            chart._viewport_zoom_rect  = None
            chart.update()
            return

        # Magnifier-Modus: Lupe zeichnen
        if chart._magnifier_mode and event.button() == Qt.MouseButton.LeftButton:
            chart._magnifier_drag_start = pos
            chart._magnifier_drag_rect  = None
            chart.update()
            return

        # Magnifier aktiv: Close-Button prüfen
        if (chart._magnifier_active
                and event.button() == Qt.MouseButton.LeftButton
                and chart._magnifier_close_rect.contains(pos)):
            chart.deactivate_magnifier()
            return

        # SL/TP Drag starten
        if event.button() == Qt.MouseButton.LeftButton:
            hit = chart.sl_tp_hit_test(pos.y())
            if hit:
                chart._sl_dragging = (hit == "sl")
                chart._tp_dragging = (hit == "tp")
                return

        if not chart._get_chart_rect().contains(pos):
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._handle_left_press(event)
        elif event.button() == Qt.MouseButton.RightButton:
            self._handle_right_press(event)

    def mouse_move(self, event: QMouseEvent) -> None:
        chart = self._chart

        # SL/TP Drag
        if chart._sl_dragging or chart._tp_dragging:
            price = chart._y_to_price(event.position().y())
            if chart._sl_dragging:
                chart._sl_price = price
            else:
                chart._tp_price = price
            chart.update()
            return

        pos   = event.position()
        chart._hover_pos = pos

        if chart._zoom_mode and chart._zoom_selection_start:
            chart._zoom_selection_rect = QRectF(
                chart._zoom_selection_start, pos).normalized()
            chart.update()
            return

        # Viewport-Zoom-Modus: Rechteck live zeichnen
        if chart._viewport_zoom_mode and chart._viewport_zoom_start:
            chart._viewport_zoom_rect = QRectF(
                chart._viewport_zoom_start, pos).normalized()
            chart.update()
            return

        # Magnifier-Modus: Lupe-Rect live aktualisieren
        if chart._magnifier_mode and chart._magnifier_drag_start:
            chart._magnifier_drag_rect = QRectF(
                chart._magnifier_drag_start, pos).normalized()
            chart.update()
            return

        if chart._drag_context is not None:
            self._handle_drag_move(event)
            return

        if chart._panning and chart.candles:
            dx        = pos.x() - chart._pan_start_x
            dy        = pos.y() - chart._pan_start_y
            cw        = chart.width() / max(chart.visible_count, 1)
            raw_delta  = -dx / cw
            max_first  = max(0, len(chart.candles) - chart.visible_count)

            # Unbegrenzte Zukufts-Slots: raw_delta über das Maximum hinaus →
            # _future_offset erhöhen statt visible_first_index zu clampen
            unclamped = chart._visible_first_at_pan_start + raw_delta
            new_first = int(clamp(unclamped, 0, max_first))

            # Überhang rechts (in Slots) → _future_offset
            overshoot = max(0.0, unclamped - max_first)
            new_future = int(overshoot)

            # Vertikales Panning: dy → padding_top/bottom verschieben
            ch       = chart.height() or 1
            pad_delta = dy / ch * 0.5
            start_pt  = getattr(chart, '_pan_start_padding_top',    chart.padding_top)
            start_pb  = getattr(chart, '_pan_start_padding_bottom', chart.padding_bottom)
            new_pt    = max(0.01, start_pt + pad_delta)
            new_pb    = max(0.01, start_pb - pad_delta)

            h_changed = (new_first != chart.visible_first_index
                         or new_future != chart._future_offset)
            v_changed = (abs(new_pt - chart.padding_top)    > 1e-6
                         or abs(new_pb - chart.padding_bottom) > 1e-6)

            if h_changed or v_changed:
                chart.visible_first_index = new_first
                chart._future_offset      = new_future
                chart.padding_top         = new_pt
                chart.padding_bottom      = new_pb
                chart._update_view_state()
                # PERF: Horizontales Pan aendert nur welche Candles sichtbar sind —
                # Preisbereich und Grid-Labels bleiben gleich → Grid behalten.
                # Vertikales Pan aendert padding → Preisbereich aendert sich →
                # Grid muss neu gerendert werden (keep_grid=False).
                chart.cache.invalidate_candles(keep_grid=not v_changed)
                # PERF: Objects-Layer nur bei vertikalem Pan invalidieren —
                # horizontales Pan aendert den Preismassstab nicht.
                if v_changed:
                    chart.cache.invalidate_objects()
                chart.update()
            return

        # Snap-Preview: nur aktiv wenn ein Zeichenwerkzeug aktiv ist.
        # Laeuft VOR dem Throttle damit der Indikator fluessig folgt.
        if chart.current_tool in chart.TOOL_CLICKS:
            t, p = chart._x_to_time(pos.x()), chart._y_to_price(pos.y())
            prev_snap = getattr(chart, '_snap_preview_screen', None)
            prev_x = prev_snap.x() if prev_snap is not None else None
            prev_y = prev_snap.y() if prev_snap is not None else None
            self._snap_point(t, p, pos)  # aktualisiert _snap_preview_screen/_kind
            new_snap = getattr(chart, '_snap_preview_screen', None)
            # Sofort repainten wenn sich Snap-Zustand geaendert hat:
            # - ein-/ausrasten
            # - Position hat sich veraendert (anderer Snap-Punkt)
            if new_snap is None:
                snap_changed = prev_snap is not None
            else:
                snap_changed = (prev_x != new_snap.x() or prev_y != new_snap.y())
            if snap_changed:
                chart.update()
                return
        else:
            # Kein Zeichenwerkzeug → Preview loeschen
            if getattr(chart, '_snap_preview_screen', None) is not None:
                chart._snap_preview_screen = None
                chart._snap_preview_kind   = None
                chart.update()
                return

        # Crosshair-Update auf max. 60 fps gedrosselt
        now  = _time.monotonic()
        last = getattr(chart, '_last_hover_update', 0.0)
        if now - last < 0.016:
            return
        chart._last_hover_update = now
        chart.update()

    def mouse_release(self, event: QMouseEvent) -> None:
        chart = self._chart
        if chart._sl_dragging or chart._tp_dragging:
            chart._sl_dragging = False
            chart._tp_dragging = False
            chart.setCursor(Qt.CursorShape.ArrowCursor)
            # Signal → Trading Panel
            chart.sl_tp_changed.emit(chart._sl_price, chart._tp_price)
            chart.update()
            return

        chart = self._chart

        if (chart._zoom_mode and chart._zoom_selection_start
                and event.button() == Qt.MouseButton.LeftButton):
            chart._zoom_selection_rect = QRectF(
                chart._zoom_selection_start, event.position()).normalized()
            self._zoom_to_selection()
            chart._zoom_mode              = False
            chart._zoom_selection_start   = None
            chart._zoom_selection_rect    = None
            chart.setCursor(Qt.CursorShape.ArrowCursor)
            chart.zoom_changed.emit(0.0)
            return

        # Viewport-Zoom (Doppelklick): Sichtbereich einengen, kein TF-Wechsel
        if (chart._viewport_zoom_mode and chart._viewport_zoom_start
                and event.button() == Qt.MouseButton.LeftButton):
            final_rect = QRectF(
                chart._viewport_zoom_start, event.position()).normalized()
            if final_rect.width() >= 10:   # Mindestbreite: 10 Pixel
                t_start = chart._x_to_time(final_rect.left())
                t_end   = chart._x_to_time(final_rect.right())
                if t_end > t_start:
                    chart.sync_to_time_range(t_start, t_end)
                    chart._emit_status("🔎 Bereich vergrößert — Doppelklick oder ESC zum Zurücksetzen")
            chart._viewport_zoom_mode  = False
            chart._viewport_zoom_start = None
            chart._viewport_zoom_rect  = None
            chart.setCursor(Qt.CursorShape.ArrowCursor)
            return

        # Magnifier-Modus: Lupe bei Mausloslassen aktivieren
        if (chart._magnifier_mode and chart._magnifier_drag_start
                and event.button() == Qt.MouseButton.LeftButton):
            final_rect = QRectF(
                chart._magnifier_drag_start, event.position()).normalized()
            # Mindestgröße: 60×60 px
            if final_rect.width() >= 60 and final_rect.height() >= 60:
                # activate_magnifier erwartet Pixel-Koordinaten (x_start, x_end),
                # NICHT Zeitstempel — die Konvertierung erfolgt intern in activate_magnifier
                chart.activate_magnifier(final_rect.left(), final_rect.right(), final_rect)
            chart._magnifier_mode      = False
            chart._magnifier_drag_start = None
            chart._magnifier_drag_rect  = None
            chart.setCursor(Qt.CursorShape.ArrowCursor)
            # Toolbar-Button zurücksetzen (Lupe ist jetzt persistent — kein Modus mehr aktiv)
            try:
                mw = chart.parent()
                while mw and not hasattr(mw, "toolbar"):
                    mw = mw.parent()
                if mw:
                    tb = getattr(mw, "toolbar", None)
                    if tb is not None:
                        btn = getattr(tb, "btn_magnifier", None)
                        if btn is not None:
                            btn.setChecked(False)
                            btn.update()
            except Exception:
                pass
            return

        if event.button() == Qt.MouseButton.RightButton:
            chart._panning = False

        # Linksklick-Pan beenden (nur wenn kein drag_context aktiv)
        if event.button() == Qt.MouseButton.LeftButton and chart._panning and not chart._drag_context:
            chart._panning = False
            chart.setCursor(Qt.CursorShape.ArrowCursor)
            return

        if event.button() == Qt.MouseButton.LeftButton and chart._drag_context:
            ctx = chart._drag_context
            if ctx.moved:
                significant = False
                if ctx.start_points and ctx.obj.points:
                    dp = abs(ctx.obj.points[0][1] - ctx.start_points[0][1])
                    dt = abs(ctx.obj.points[0][0] - ctx.start_points[0][0])
                    price_threshold = (
                        max(chart._vis_span * 0.001, 1e-5) if chart._vis_span else 1e-5)
                    significant = dp > price_threshold or dt > 0
                else:
                    significant = True

                if significant:
                    # Undo-State VOR dem Drag-Beginn speichern (start_points = Zustand davor)
                    # Dazu kurz zurücksetzen, State sichern, dann wieder auf aktuellen Stand
                    current_points = [(pt[0], pt[1]) for pt in ctx.obj.points]
                    ctx.obj.points = ctx.start_points
                    chart._push_undo_state()
                    ctx.obj.points = current_points

                obj = ctx.obj
                if chart.validation_enabled and obj.kind.startswith("ew_"):
                    result = chart._validator.validate(obj.kind, obj.points)
                    chart._apply_validation_result(obj, result)

            chart._drag_context      = None
            chart._interaction_state = InteractionState.IDLE
            chart.update()

    def mouse_double_click(self, event: QMouseEvent) -> None:
        chart = self._chart
        pos   = event.position()
        if not chart._get_chart_rect().contains(pos):
            return
        # Nach Tool-Abschluss: ersten Doppelklick ignorieren
        if getattr(chart, '_just_completed_tool', False):
            chart._just_completed_tool = False
            return

        # Viewport-Zoom-Modus bereits aktiv → zweiter Doppelklick bricht ab
        if chart._viewport_zoom_mode:
            self._cancel_viewport_zoom()
            return

        hit = chart._hit_test(pos)
        if hit.obj is not None and not hit.obj.locked:
            self._show_properties_dialog(hit.obj)
        else:
            # Kein Objekt getroffen → Viewport-Zoom-Modus starten
            chart._viewport_zoom_mode  = True
            chart._viewport_zoom_start = None
            chart._viewport_zoom_rect  = None
            chart.setCursor(Qt.CursorShape.CrossCursor)
            chart._emit_status("🔎 Bereich ziehen zum Vergrößern — ESC zum Abbrechen")
            chart.update()
        chart._just_completed_tool = False

    def wheel(self, event: QWheelEvent) -> None:
        chart = self._chart
        if not chart.candles:
            return

        px = event.pixelDelta()
        ad = event.angleDelta()
        has_pixel = not px.isNull() and (abs(px.x()) + abs(px.y()) > 0)

        if has_pixel:
            dx, dy = px.x(), px.y()
        elif not ad.isNull():
            dx, dy = ad.x(), ad.y()
        else:
            return

        if abs(dx) >= abs(dy):
            if dx == 0:
                return
            cw            = max(1.0, chart.width() / max(chart.visible_count, 1))
            delta_candles = int(-dx / cw * 1.5)
            if delta_candles == 0:
                delta_candles = -1 if dx > 0 else 1
            max_first     = max(0, len(chart.candles) - chart.visible_count)
            unclamped     = chart.visible_first_index + chart._future_offset + delta_candles
            new_first     = int(clamp(unclamped, 0, max_first))
            new_future    = int(max(0.0, unclamped - max_first))
            if new_first != chart.visible_first_index or new_future != chart._future_offset:
                chart.visible_first_index = new_first
                chart._future_offset      = new_future
                chart._update_view_state()
                # PERF: Horizontales Scrollen ändert nur den Zeitbereich,
                # nicht den Preisbereich → Grid-Labels bleiben gleich → Grid behalten.
                chart.cache.invalidate_candles(keep_grid=True)
                chart.cache.invalidate_objects()
                chart.update()
        else:
            if dy == 0:
                return
            factor = (1.0 + dy * 0.008) if has_pixel else (0.9 if dy > 0 else 1.1)
            self._apply_zoom(factor, event.position().x())

    # ------------------------------------------------------------------
    # Key Events
    # ------------------------------------------------------------------

    def key_press(self, event: QKeyEvent) -> None:
        chart    = self._chart
        mod      = event.modifiers()
        key      = event.key()
        key_text = event.text().lower()

        # Konami Code — positionsbasierte Prüfung:
        # Nur anhängen wenn der Buchstabe an der aktuellen Position in der Sequenz erwartet wird.
        # Verhindert Falsch-Aktivierung durch wiederholte Buchstaben die zufällig in der Sequenz vorkommen.
        expected_pos = len(chart._konami_code) % len(chart._konami_sequence)
        if key_text == chart._konami_sequence[expected_pos]:
            chart._konami_code.append(key_text)
            if chart._konami_code[-len(chart._konami_sequence):] == chart._konami_sequence:
                self._activate_easter_egg()
                chart._konami_code.clear()
        else:
            # Falscher Buchstabe → von vorne, aber prüfen ob er Sequenz-Anfang ist
            chart._konami_code.clear()
            if key_text == chart._konami_sequence[0]:
                chart._konami_code.append(key_text)

        if key_text == "p":
            self._toggle_pip_messer()
        if key_text == "e" and not (mod & Qt.KeyboardModifier.ControlModifier):
            self._activate_easter_egg()

        ctrl = Qt.KeyboardModifier.ControlModifier
        if mod == ctrl:
            if key == Qt.Key.Key_Z:
                chart.undo();          return
            if key == Qt.Key.Key_Y:
                chart.redo();          return
            if key == Qt.Key.Key_C:
                chart.copy_selected(); return
            if key == Qt.Key.Key_V:
                chart.paste_objects(); return

        if key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            chart.delete_selected_objects()
        elif key == Qt.Key.Key_Escape:
            chart.reset_tool_state("Escape")
            chart.current_tool = "select"
            # Zoom-Modus per ESC abbrechen
            if chart._zoom_mode:
                self._toggle_zoom_mode()   # setzt _zoom_mode=False + sync BottomBar
            # Magnifier-Drag-Modus per ESC abbrechen (noch kein Overlay aktiv)
            if chart._magnifier_mode:
                chart._magnifier_mode       = False
                chart._magnifier_drag_start = None
                chart._magnifier_drag_rect  = None
                chart.setCursor(Qt.CursorShape.ArrowCursor)
                # Toolbar-Button zurücksetzen
                try:
                    mw = chart.parent()
                    while mw and not hasattr(mw, "toolbar"):
                        mw = mw.parent()
                    if mw:
                        tb = getattr(mw, "toolbar", None)
                        if tb is not None:
                            btn = getattr(tb, "btn_magnifier", None)
                            if btn is not None:
                                btn.setChecked(False)
                                btn.update()
                except Exception:
                    pass
                chart.update()
            # Persistente Lupe (Overlay) per ESC schließen
            if (chart._magnifier_active
                    or (chart.magnifier is not None and chart.magnifier.active)):
                chart.deactivate_magnifier()
                if chart.magnifier is not None:
                    chart.magnifier.active = False
                chart._emit_status("🔍 Lupe geschlossen")
            # Viewport-Zoom-Modus per ESC abbrechen
            if chart._viewport_zoom_mode:
                self._cancel_viewport_zoom()
        elif key == Qt.Key.Key_W:
            chart.toggle_wave_animation(
                not (chart.wavetools.wave_animation_enabled if chart.wavetools else False))
        elif key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self._zoom_in()
        elif key == Qt.Key.Key_Minus:
            self._zoom_out()

    # ------------------------------------------------------------------
    # Internal: Left/Right Press
    # ------------------------------------------------------------------

    def _handle_left_press(self, event: QMouseEvent) -> None:
        chart = self._chart
        pos   = event.position()
        # Flag zurücksetzen — wird bei jedem Klick gecleant, nicht nur bei Doppelklick
        chart._just_completed_tool = False

        if chart._pip_messer_mode:
            if not chart._pip_start_pos:
                chart._pip_start_pos = pos
                chart._emit_status("📏 Pip Messer: Startpunkt gesetzt")
            else:
                pip   = 0.01 if "JPY" in (chart.symbol or "") else 0.0001
                p1    = chart._y_to_price(chart._pip_start_pos.y())
                p2    = chart._y_to_price(pos.y())
                pips  = abs(p2 - p1) / pip
                chart._emit_status(f"📏 Gemessen: {pips:.1f} pips")
                chart._pip_start_pos = None
            return

        if chart.current_tool == "select":
            hit = chart._hit_test_handles(pos)
            if hit.obj is None:
                hit = chart._hit_test(pos)
            if hit.obj is not None:
                chart.selected_object_id = hit.obj.id
                chart.selection_changed.emit(hit.obj)
                if not hit.obj.locked:
                    t, p = chart._model_pos_from_point(pos)
                    role = hit.handle_role or ""
                    if role in ("channel_offset", "channel_mid1",
                                "channel_l2_start", "channel_l2_end"):
                        drag_mode = "channel_offset"
                    elif hit.hit_type == "handle":
                        drag_mode = "point"
                    else:
                        drag_mode = "object"
                    chart._drag_context = DragContext(
                        obj                 = hit.obj,
                        mode                = drag_mode,
                        point_index         = hit.point_index,
                        handle_role         = hit.handle_role,
                        start_mouse         = QPointF(t, p),
                        start_mouse_screen  = QPointF(pos.x(), pos.y()),
                        start_points        = [(pt[0], pt[1]) for pt in hit.obj.points],
                    )
                    if drag_mode == "channel_offset":
                        chart._drag_context.start_channel_offset = float(
                            hit.obj.extra.get("channel_offset_price", 0.0))
                    # fibo_price / fibo_time: t_end Startwert für Objekt-Drag merken
                    if hit.obj.kind in ("fibo_price", "fibo_time") and "t_end" in hit.obj.extra:
                        chart._drag_context.start_t_end = float(hit.obj.extra["t_end"])
                    chart._interaction_state = InteractionState.MOVE_OBJECT
            else:
                chart.selected_object_id = None
                chart.selection_changed.emit(None)
                # Kein Objekt getroffen → Linksklick startet Pan (wie Rechtsklick)
                chart._panning                       = True
                chart._pan_start_x                   = pos.x()
                chart._pan_start_y                   = pos.y()
                chart._pan_start_padding_top         = chart.padding_top
                chart._pan_start_padding_bottom      = chart.padding_bottom
                chart._visible_first_at_pan_start    = chart.visible_first_index + chart._future_offset
                chart.setCursor(Qt.CursorShape.ClosedHandCursor)
            chart.update()
            return

        if chart.current_tool in chart.TOOL_CLICKS:
            # Zeichnen in der Lupe: wenn der Klick im Lupe-Overlay liegt,
            # Modell-Koordinaten aus dem Lupe-Zeitbereich berechnen.
            t, p = self._model_pos_from_magnifier_or_chart(pos)
            t, p   = self._snap_point(t, p, pos)
            clicks = chart._tool_click_state.setdefault(chart.current_tool, [])
            click_index = len(clicks)  # Index dieses Klicks im Objekt
            clicks.append((t, p))
            # Anker fuer diesen Klick-Punkt merken (wird bei _complete_tool_object angewendet)
            anchors = chart._tool_click_anchors.setdefault(chart.current_tool, {})
            anchor = getattr(chart, '_snap_anchor', None)
            if anchor is not None:
                anchors[click_index] = anchor
            else:
                anchors.pop(click_index, None)
            if len(clicks) >= chart.TOOL_CLICKS[chart.current_tool]:
                chart._complete_tool_object(chart.current_tool, clicks)
                chart.reset_tool_state("tool complete")
                chart._just_completed_tool = True
        chart.update()

    def _model_pos_from_magnifier_or_chart(self, pos: QPointF) -> tuple:
        """
        Gibt Modell-Koordinaten (t, p) für einen Screen-Punkt zurück.

        Liegt pos innerhalb des aktiven Lupe-Overlays, werden die Koordinaten
        aus dem Lupe-Zeitbereich berechnet — sodass Zeichenobjekte auf dem
        korrekten Zeitstempel der Lupe landen (nicht auf dem des Hauptcharts).

        Außerhalb der Lupe: normale Chart-Koordinaten.
        """
        chart = self._chart

        # ── MagnifierOverlay (neues Objekt-basiertes System) ──────────────
        mag = getattr(chart, "magnifier", None)
        if mag is not None and getattr(mag, "active", False):
            rect = getattr(mag, "rect", None)       # QRectF der Overlay-Position
            t_s  = getattr(mag, "t_start", None)
            t_e  = getattr(mag, "t_end",   None)
            if (rect is not None and t_s is not None and t_e is not None
                    and rect.contains(pos) and t_e > t_s):
                # Lineare Interpolation: x → Zeitstempel im Lupe-Fenster
                ratio = (pos.x() - rect.left()) / rect.width()
                t = t_s + ratio * (t_e - t_s)
                # y → Preis: Preisskala des Overlays (gleiche Kerzen, gleiche Skalierung)
                # Wir verwenden die sichtbaren Candles im Lupe-Bereich für High/Low
                sub = [c for c in chart.candles if t_s <= c.timestamp <= t_e]
                if sub:
                    lo  = min(c.low  for c in sub)
                    hi  = max(c.high for c in sub)
                    span = hi - lo or 1.0
                    # vertikale Rand-Padding wie ChartView (5 %)
                    pad  = span * 0.05
                    v_lo = lo - pad
                    v_hi = hi + pad
                    v_span = v_hi - v_lo or 1.0
                    p_ratio = (pos.y() - rect.top()) / rect.height()
                    p = v_hi - p_ratio * v_span
                    return t, p

        # ── Legacy-State-Fallback (_magnifier_active) ─────────────────────
        if (getattr(chart, "_magnifier_active", False)
                and getattr(chart, "_magnifier_rect", None) is not None):
            rect = chart._magnifier_rect
            t_s  = chart._magnifier_t_start
            t_e  = chart._magnifier_t_end
            if rect.contains(pos) and t_e > t_s:
                ratio = (pos.x() - rect.left()) / rect.width()
                t = t_s + ratio * (t_e - t_s)
                sub = [c for c in chart.candles if t_s <= c.timestamp <= t_e]
                if sub:
                    lo  = min(c.low  for c in sub)
                    hi  = max(c.high for c in sub)
                    span = hi - lo or 1.0
                    pad  = span * 0.05
                    v_lo = lo - pad
                    v_hi = hi + pad
                    v_span = v_hi - v_lo or 1.0
                    p_ratio = (pos.y() - rect.top()) / rect.height()
                    p = v_hi - p_ratio * v_span
                    return t, p

        # ── Standard: Hauptchart-Koordinaten ─────────────────────────────
        return chart._model_pos_from_point(pos)

    def _snap_point(self, t: float, p: float, screen_pos) -> tuple:
        """
        Magneteffekt:
        1) Snap auf EW-Wellenpunkte (Subwelle rastet auf übergeordnete Welle)
        2) Snap auf Kerzen OHLC
        Radius: 12 Pixel.

        Setzt chart._snap_preview_screen / _snap_preview_kind fuer visuelles Feedback.
        """
        chart      = self._chart
        SNAP_PX    = 12
        best_dist2 = SNAP_PX ** 2
        best_t, best_p = t, p
        best_kind      = None
        sx, sy = screen_pos.x(), screen_pos.y()

        # 1) EW-Punkte -- hoechste Prioritaet
        chart._snap_anchor_candidate = None
        for obj in chart.objects:
            if not obj.kind.startswith("ew_"):
                continue
            for i, pt in enumerate(obj.points):
                cx = chart._time_to_x(pt[0])
                cy = chart._price_to_y(pt[1])
                d2 = (cx - sx) ** 2 + (cy - sy) ** 2
                if d2 < best_dist2:
                    best_dist2 = d2
                    best_t, best_p = pt[0], pt[1]
                    best_kind = "ew"
                    chart._snap_anchor_candidate = {
                        "parent_id":    obj.id,
                        "point_index":  i,
                    }

        # 2) Kerzen OHLC -- nur wenn kein EW-Snap
        # High/Low werden bevorzugt (Elliott-typische Wendepunkte);
        # Open/Close nur als Fallback mit verkleinertem Radius.
        if best_kind is None and chart.candles:
            HL_BONUS = 0      # High/Low: voller Radius
            OC_MALUS = 0.5    # Open/Close: nur wenn deutlich näher (50 % Radius²)
            for c in chart.candles:
                cx = chart._time_to_x(c.timestamp)
                if abs(cx - sx) > SNAP_PX:
                    continue
                # High & Low — volle Magnetstärke
                for price in (c.high, c.low):
                    cy = chart._price_to_y(price)
                    d2 = (cx - sx) ** 2 + (cy - sy) ** 2
                    if d2 < best_dist2:
                        best_dist2 = d2
                        best_t, best_p = c.timestamp, price
                        best_kind = "candle"
                # Open & Close — nur bei deutlich kleinerem Abstand als bisheriger Treffer
                oc_threshold = best_dist2 * OC_MALUS
                for price in (c.open, c.close):
                    cy = chart._price_to_y(price)
                    d2 = (cx - sx) ** 2 + (cy - sy) ** 2
                    if d2 < min(best_dist2, oc_threshold if best_kind else best_dist2):
                        best_dist2 = d2
                        best_t, best_p = c.timestamp, price
                        best_kind = "candle"

        # Snap-Preview aktualisieren
        if best_kind is not None:
            chart._snap_preview_screen = QPointF(
                chart._time_to_x(best_t), chart._price_to_y(best_p))
            chart._snap_preview_kind = best_kind
            # Anker-Info fuer spaetere Verknuepfung speichern
            chart._snap_anchor = getattr(chart, '_snap_anchor_candidate', None)
        else:
            chart._snap_preview_screen = None
            chart._snap_preview_kind   = None
            chart._snap_anchor         = None

        return best_t, best_p

    def _handle_right_press(self, event: QMouseEvent) -> None:
        chart = self._chart
        if chart.current_tool != "select":
            chart.reset_tool_state("RMB cancel")
            chart.current_tool = "select"
            chart._emit_status("[tool] select")
            return

        # ── Rechtsklick auf Objekt → Kontext-Menü ────────────────────────
        pos = event.position()
        hit = chart._hit_test(pos)
        if hit.obj is not None:
            self._show_object_context_menu(hit.obj, event.globalPosition().toPoint())
            return

        # ── Leere Fläche → Pan wie bisher ────────────────────────────────
        chart._panning                       = True
        chart._pan_start_x                   = pos.x()
        chart._pan_start_y                   = pos.y()
        chart._pan_start_padding_top         = chart.padding_top
        chart._pan_start_padding_bottom      = chart.padding_bottom
        chart._visible_first_at_pan_start    = chart.visible_first_index + chart._future_offset

    # ------------------------------------------------------------------
    # Objekt-Kontext-Menü (Rechtsklick auf Drawing Object)
    # ------------------------------------------------------------------

    # Objekttypen die einen Linien-Alert unterstützen
    _LINE_ALERT_KINDS = frozenset({
        "line", "hline", "channel", "draw_trendline", "draw_arrow",
        "ew_impulse", "ew_abc", "ew_wxy", "ew_wxyxz",
        "ew_triangle", "ew_ld", "ew_ed",
    })

    def _show_object_context_menu(self, obj, global_pos) -> None:
        """Zeigt ein Rechtsklick-Menü für das angeklickte DrawingObject."""
        chart = self._chart

        try:
            from core.alert_engine import get_line_alert_registry
            registry = get_line_alert_registry()
        except ImportError:
            registry = None

        menu = QMenu(chart)
        menu.setStyleSheet(
            "QMenu { background:#1e2130; color:#d1d4dc; border:1px solid #2a2e3f; "
            "border-radius:4px; padding:4px 0; font-size:12px; }"
            "QMenu::item { padding:6px 20px; }"
            "QMenu::item:selected { background:#2962ff; color:#fff; }"
            "QMenu::separator { height:1px; background:#2a2e3f; margin:3px 8px; }"
        )

        # ── Eigenschaften ────────────────────────────────────────────────
        act_props = menu.addAction("⚙️  Eigenschaften…")
        act_props.triggered.connect(lambda: self._show_properties_dialog(obj))

        menu.addSeparator()

        # ── Linien-Alert ─────────────────────────────────────────────────
        if registry is not None and obj.kind in self._LINE_ALERT_KINDS:
            already = registry.is_registered(obj.id)
            if already:
                act_alert = menu.addAction("🔕  Linien-Alarm entfernen")
                act_alert.triggered.connect(
                    lambda: self._remove_line_alert(obj, registry))
            else:
                act_alert = menu.addAction("🔔  Linien-Alarm setzen")
                act_alert.triggered.connect(
                    lambda: self._add_line_alert(obj, registry))
            menu.addSeparator()

        # ── Sichtbarkeit / Sperre ────────────────────────────────────────
        act_lock = menu.addAction(
            "🔓  Entsperren" if obj.locked else "🔒  Sperren")
        act_lock.triggered.connect(lambda: self._toggle_lock(obj))

        act_vis = menu.addAction(
            "👁  Einblenden" if not obj.visible else "🙈  Ausblenden")
        act_vis.triggered.connect(lambda: self._toggle_visibility(obj))

        menu.addSeparator()

        # ── Löschen ──────────────────────────────────────────────────────
        act_del = menu.addAction("🗑  Löschen")
        act_del.triggered.connect(lambda: chart.delete_selected_objects())

        # Objekt vorher selektieren damit delete_selected_objects greift
        chart.selected_object_id = obj.id
        chart.selection_changed.emit(obj)
        chart.update()

        menu.exec(global_pos)

    def _add_line_alert(self, obj, registry) -> None:
        """Linien-Alert auf Objekt aktivieren und Benutzer informieren."""
        chart = self._chart
        registry.register(obj.id)
        chart.cache.invalidate_objects()
        chart.update()
        label = obj.extra.get("label", obj.kind)
        chart._emit_status(f"🔔 Linien-Alarm aktiv: {label or obj.kind} ({obj.id[:8]})")

    def _remove_line_alert(self, obj, registry) -> None:
        """Linien-Alert auf Objekt deaktivieren."""
        chart = self._chart
        registry.unregister(obj.id)
        chart.cache.invalidate_objects()
        chart.update()
        chart._emit_status(f"🔕 Linien-Alarm entfernt: {obj.kind} ({obj.id[:8]})")

    def _toggle_lock(self, obj) -> None:
        obj.locked = not obj.locked
        self._chart.cache.invalidate_objects()
        self._chart.update()
        state = "gesperrt" if obj.locked else "entsperrt"
        self._chart._emit_status(f"🔒 Objekt {state}")

    def _toggle_visibility(self, obj) -> None:
        obj.visible = not obj.visible
        self._chart.cache.invalidate_objects()
        self._chart.update()
        state = "sichtbar" if obj.visible else "ausgeblendet"
        self._chart._emit_status(f"👁 Objekt {state}")

    def _handle_drag_move(self, event: QMouseEvent) -> None:
        chart = self._chart
        ctx   = chart._drag_context
        if not ctx:
            return
        t, p = chart._model_pos_from_point(event.position())
        obj  = ctx.obj

        if obj.kind == "channel" and len(obj.points) >= 2:
            role = ctx.handle_role or ""
            if ctx.mode == "object":
                dt = t - ctx.start_mouse.x()
                dp = p - ctx.start_mouse.y()
                obj.points = [(t0 + dt, p0 + dp) for t0, p0 in ctx.start_points]
                # Offset bleibt relativ — keine Änderung nötig
            elif role == "point_0" or ctx.point_index == 0:
                # Anfangspunkt Linie 1 verschieben
                obj.points[0] = (t, p)
            elif role == "point_1" or ctx.point_index == 1:
                # Endpunkt Linie 1 verschieben
                obj.points[1] = (t, p)
            elif role == "channel_mid1":
                # Mittelpunkt Linie 1: nur Linie 1 vertikal verschieben
                p_now        = chart._y_to_price(event.position().y())
                p_drag_start = chart._y_to_price(ctx.start_mouse_screen.y())
                dp           = p_now - p_drag_start
                obj.points[0] = (ctx.start_points[0][0], ctx.start_points[0][1] + dp)
                obj.points[1] = (ctx.start_points[1][0], ctx.start_points[1][1] + dp)
                # Offset anpassen damit Linie 2 absolut stehen bleibt
                start_dp     = ctx.start_channel_offset if isinstance(
                    ctx.start_channel_offset, (int, float)) else 0.0
                obj.extra["channel_offset_price"] = start_dp - dp
            elif role == "channel_offset":
                # Mittelpunkt Linie 2: nur Linie 2 vertikal verschieben (Offset ändern)
                p_now        = chart._y_to_price(event.position().y())
                p_drag_start = chart._y_to_price(ctx.start_mouse_screen.y())
                start_dp     = ctx.start_channel_offset if isinstance(
                    ctx.start_channel_offset, (int, float)) else 0.0
                obj.extra["channel_offset_price"] = start_dp + (p_now - p_drag_start)
            elif role == "channel_l2_start":
                # Anfangspunkt Linie 2: Zeit von Linie 1 Anfang verschieben + Offset anpassen
                p_now        = chart._y_to_price(event.position().y())
                p_drag_start = chart._y_to_price(ctx.start_mouse_screen.y())
                start_dp     = ctx.start_channel_offset if isinstance(
                    ctx.start_channel_offset, (int, float)) else 0.0
                obj.extra["channel_offset_price"] = start_dp + (p_now - p_drag_start)
                obj.points[0] = (t, ctx.start_points[0][1])
            elif role == "channel_l2_end":
                # Endpunkt Linie 2: Zeit von Linie 1 Ende verschieben + Offset anpassen
                p_now        = chart._y_to_price(event.position().y())
                p_drag_start = chart._y_to_price(ctx.start_mouse_screen.y())
                start_dp     = ctx.start_channel_offset if isinstance(
                    ctx.start_channel_offset, (int, float)) else 0.0
                obj.extra["channel_offset_price"] = start_dp + (p_now - p_drag_start)
                obj.points[1] = (t, ctx.start_points[1][1])
            ctx.moved = True
            chart._invalidate_bbox(obj)
            chart.cache.invalidate_objects()
            chart.update()
            return

        if ctx.mode == "object":
            dt = t - ctx.start_mouse.x()
            dp = p - ctx.start_mouse.y()
            obj.points = [(t0 + dt, p0 + dp) for t0, p0 in ctx.start_points]
            # fibo_price/fibo_time: t_end mitverschieben wenn vorhanden
            if obj.kind in ("fibo_price", "fibo_time") and "t_end" in obj.extra:
                obj.extra["t_end"] = ctx.start_t_end + dt
        elif ctx.mode == "point" and ctx.point_index is not None:
            idx = ctx.point_index
            if 0 <= idx < len(obj.points):
                # fibo_extension Punkt 4: nur Zeit verschieben, Preis einfrieren
                if obj.kind == "fibo_extension" and idx == 3:
                    obj.points[idx] = (t, obj.points[idx][1])
                # fibo_price / fibo_time: fibo_end_time Handle → nur t_end in extra
                elif obj.kind in ("fibo_price", "fibo_time") and ctx.handle_role == "fibo_end_time":
                    obj.extra["t_end"] = t   # nur Zeitachse, kein Preis
                else:
                    obj.points[idx] = (t, p)
        elif ctx.mode == "channel_offset":
            p_now        = chart._y_to_price(event.position().y())
            p_drag_start = chart._y_to_price(ctx.start_mouse_screen.y())
            # start_channel_offset wird als float gespeichert (gesetzt in _handle_left_press)
            start_dp = ctx.start_channel_offset if isinstance(ctx.start_channel_offset, (int, float)) else 0.0
            obj.extra["channel_offset_price"] = start_dp + (p_now - p_drag_start)

        ctx.moved = True
        chart._invalidate_bbox(obj)

        # Anker-Propagation: alle Objekte die an einem Punkt von obj haengen mitziehen
        if ctx.mode in ("point", "object"):
            for child in chart.objects:
                if child.id == obj.id:
                    continue
                anchors = child.extra.get("anchors", {})
                for pt_idx_str, anchor in anchors.items():
                    if anchor.get("parent_id") != obj.id:
                        continue
                    parent_pt_idx = anchor.get("point_index", 0)
                    child_pt_idx  = int(pt_idx_str)
                    if ctx.mode == "point" and ctx.point_index != parent_pt_idx:
                        continue
                    if 0 <= parent_pt_idx < len(obj.points) and \
                       0 <= child_pt_idx  < len(child.points):
                        child.points[child_pt_idx] = obj.points[parent_pt_idx]
                        chart._invalidate_bbox(child)

        chart.cache.invalidate_objects()
        chart.update()

    # ------------------------------------------------------------------
    # Zoom
    # ------------------------------------------------------------------

    def _apply_zoom(self, factor: float, cursor_x: float) -> None:
        chart  = self._chart
        if not chart.candles:
            return
        factor      = max(0.5, min(factor, 2.0))
        new_count   = int(max(10, min(chart.visible_count * factor, len(chart.candles))))
        cursor_t    = chart._x_to_time(cursor_x)
        old_first_t = chart.candles[chart.visible_first_index].timestamp
        new_first_t = cursor_t - (cursor_t - old_first_t) * (new_count / chart.visible_count)
        ts          = chart._candles_ts
        i           = int(max(0, min(bisect.bisect_left(ts, new_first_t), len(ts) - 1)))
        if i + new_count > len(ts):
            i = max(0, len(ts) - new_count)
        chart.visible_first_index = i
        chart.visible_count       = new_count
        chart.zoom_changed.emit(chart.visible_count / len(chart.candles))
        chart._update_view_state()
        chart.cache.invalidate_candles()
        chart.cache.invalidate_objects()
        chart.update()

    def _zoom_in(self) -> None:
        chart = self._chart
        chart.visible_count = max(10, int(chart.visible_count * 0.85))
        chart._update_view_state()
        chart.cache.invalidate_candles()
        chart.cache.invalidate_objects()
        chart.update()

    def _zoom_out(self) -> None:
        chart = self._chart
        if not chart.candles:
            return
        chart.visible_count = min(len(chart.candles), int(chart.visible_count * 1.15))
        chart._update_view_state()
        chart.cache.invalidate_candles()
        chart.cache.invalidate_objects()
        chart.update()

    def _cancel_viewport_zoom(self) -> None:
        """Bricht den Viewport-Zoom-Modus ab (ESC oder zweiter Doppelklick)."""
        chart = self._chart
        chart._viewport_zoom_mode  = False
        chart._viewport_zoom_start = None
        chart._viewport_zoom_rect  = None
        chart.setCursor(Qt.CursorShape.ArrowCursor)
        chart._emit_status("🔎 Viewport-Zoom abgebrochen")
        chart.update()

    def _toggle_zoom_mode(self) -> None:
        chart = self._chart
        chart._zoom_mode = not chart._zoom_mode
        if chart._zoom_mode:
            chart._emit_status("🔍 Zoom-Modus: AKTIVIERT – Bereich ziehen")
            chart.setCursor(Qt.CursorShape.CrossCursor)
        else:
            chart._emit_status("🔍 Zoom-Modus: DEAKTIVIERT")
            chart._zoom_selection_start = None
            chart._zoom_selection_rect  = None
            chart.setCursor(Qt.CursorShape.ArrowCursor)
        chart.update()
        chart.zoom_changed.emit(1.0 if chart._zoom_mode else 0.0)

    def _zoom_to_selection(self) -> None:
        """
        Drill-Down-Zoom:
        1. Zeitbereich der Selektion ermitteln
        2. Einen TF tiefer wechseln
        3. Genau diesen Zeitbereich auf dem neuen TF laden
        4. Alten Zustand (TF + Zeitbereich) für Zoom- speichern
        """
        from core.constants import TIMEFRAME_SEQUENCE
        chart = self._chart
        if not chart._zoom_selection_rect or not chart.candles:
            return

        # Zeitbereich der Selektion
        start_t = chart._x_to_time(chart._zoom_selection_rect.left())
        end_t   = chart._x_to_time(chart._zoom_selection_rect.right())
        if end_t <= start_t:
            chart._emit_status("🔍 Zoom: Bereich zu klein")
            return

        # Einen TF tiefer bestimmen
        current_tf = chart.timeframe
        try:
            idx = TIMEFRAME_SEQUENCE.index(current_tf)
        except ValueError:
            chart._emit_status(f"🔍 Zoom: TF '{current_tf}' nicht in Sequenz")
            return
        if idx == 0:
            # Bereits auf kleinstem Timeframe → kein TF-Wechsel möglich.
            # Stattdessen: gleicher TF, nur Sichtbereich einengen (MotiveWave-Logik).
            fmt_t = lambda ts: _dt.datetime.utcfromtimestamp(ts).strftime("%H:%M")
            chart.sync_to_time_range(start_t, end_t)
            chart._emit_status(
                f"🔍 Zoom (M1): {fmt_t(start_t)} – {fmt_t(end_t)}")
            return
        new_tf = TIMEFRAME_SEQUENCE[idx - 1]

        # Alten Zustand speichern (für Zoom-)
        chart._zoom_pre_state = {
            "timeframe":           current_tf,
            "visible_first_index": chart.visible_first_index,
            "visible_count":       chart.visible_count,
            "t_start":             chart.candles[chart.visible_first_index].timestamp
                                   if chart.candles else None,
            "t_end":               chart.candles[
                                       min(chart.visible_first_index + chart.visible_count - 1,
                                           len(chart.candles) - 1)
                                   ].timestamp if chart.candles else None,
        }
        fmt_t = lambda ts: _dt.datetime.utcfromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
        chart._emit_status(
            f"🔍 Drill-Down: {current_tf} → {new_tf}  "
            f"({fmt_t(start_t)} – {fmt_t(end_t)})"
        )
        # Anzahl Kerzen im gewählten Zeitbereich auf dem neuen TF berechnen —
        # _apply_candles positioniert damit den Sichtbereich genau auf start_t…end_t.
        from core.constants import TIMEFRAME_SECONDS as _TFS
        new_tf_secs = _TFS.get(new_tf, 3600)
        span_candles = max(10, int((end_t - start_t) / new_tf_secs))
        chart._zoom_restore_count = span_candles
        chart._zoom_restore_first = -1   # _on_async_candles positioniert via bisect

        # TF VOR dem async Fetch setzen — _on_async_candles prüft current_tf==fetched_tf
        chart.timeframe = new_tf
        chart._zoom_tf_switch_pending = True

        # FIX #3: Jedes Attribut explizit prüfen — mw.toolbar kann vorhanden sein
        # aber timeframe_combo bereits None wenn der Chart gerade geschlossen wird.
        try:
            mw = chart.parent()
            while mw and not hasattr(mw, "toolbar"):
                mw = mw.parent()
            if mw:
                tb = getattr(mw, "toolbar", None)
                if tb is not None:
                    tc = getattr(tb, "timeframe_combo", None)
                    if tc is not None:
                        tc.blockSignals(True)
                        tc.setCurrentText(new_tf)
                        tc.blockSignals(False)
                    btn = getattr(tb, "btn_tf_zoom_in", None)
                    if btn is not None:
                        btn.setChecked(False)
                        btn.update()
                bb = getattr(mw, "bottom_bar", None)
                if bb is not None:
                    bb.set_active_timeframe(new_tf)
        except Exception:
            pass

        chart.load_candles_for_range(new_tf, t_start=start_t, t_end=end_t,
                                     reason="zoom drill-down")

    def _zoom_restore(self) -> None:
        """
        Zoom-: TF und Ansicht vor dem letzten Drill-Down-Zoom wiederherstellen.
        """
        chart = self._chart
        if not chart._zoom_pre_state:
            chart._emit_status("🔍 Zoom-: kein gespeicherter Zustand vorhanden")
            return

        state  = chart._zoom_pre_state
        old_tf = state["timeframe"]

        # visible_count und visible_first_index aus dem gespeicherten Zustand
        # wiederherstellen — damit der Chart nach dem Restore exakt gleich aussieht.
        chart._zoom_restore_count = state.get("visible_count", 0)
        chart._zoom_restore_first = state.get("visible_first_index", -1)

        chart._zoom_pre_state = None
        chart._emit_status(f"🔍 Zoom-: zurück zu {old_tf}")
        # TF VOR dem async Fetch setzen — gleiche Logik wie _zoom_to_selection
        chart.timeframe = old_tf
        chart._zoom_tf_switch_pending = True
        # t_start/t_end NICHT übergeben — der Provider soll den vollen Standard-
        # Zeitraum laden (load_candles_for_range berechnet ihn aus _default_window).
        # Die Positionierung übernimmt _apply_candles via _zoom_restore_count/first.
        chart.load_candles_for_range(old_tf, reason="zoom restore")

    # ------------------------------------------------------------------
    # Hit-Tests (ausgelagert aus ChartView)
    # ------------------------------------------------------------------

    def _iter_object_handles(self, obj):
        chart = self._chart
        from PyQt6.QtCore import QPointF

        if obj.kind == "channel" and len(obj.points) >= 2:
            # Linie 1: Punkt A (index 0) und Punkt B (index 1)
            t0, p0 = obj.points[0]
            t1, p1 = obj.points[1]
            # Mittelpunkt Linie 1
            tm1 = (t0 + t1) / 2
            pm1 = (p0 + p1) / 2
            # channel_offset_price: vertikaler Versatz von Linie 2 zu Linie 1
            offset = float(obj.extra.get("channel_offset_price", 0.0))
            # Linie 2: parallel zu Linie 1, versetzt um offset
            t2, p2 = t0, p0 + offset
            t3, p3 = t1, p1 + offset
            tm2 = (t2 + t3) / 2
            pm2 = (p2 + p3) / 2

            # Handles Linie 1: Anfang, Mitte (Breite), Ende
            yield (chart._make_edit_handle(obj.id, "point_0", 0),
                   QPointF(chart._time_to_x(t0), chart._price_to_y(p0)))
            yield (chart._make_edit_handle(obj.id, "channel_mid1", -1),
                   QPointF(chart._time_to_x(tm1), chart._price_to_y(pm1)))
            yield (chart._make_edit_handle(obj.id, "point_1", 1),
                   QPointF(chart._time_to_x(t1), chart._price_to_y(p1)))
            # Handles Linie 2: Anfang, Mitte (Breite), Ende
            yield (chart._make_edit_handle(obj.id, "channel_l2_start", -2),
                   QPointF(chart._time_to_x(t2), chart._price_to_y(p2)))
            yield (chart._make_edit_handle(obj.id, "channel_offset", -3),
                   QPointF(chart._time_to_x(tm2), chart._price_to_y(pm2)))
            yield (chart._make_edit_handle(obj.id, "channel_l2_end", -4),
                   QPointF(chart._time_to_x(t3), chart._price_to_y(p3)))
            return

        for i, pt in enumerate(obj.points):
            role = f"point_{i}"
            # fibo_extension: Punkt 4 (Index 3) ist reiner Zeitpunkt → nur horizontal
            if obj.kind == "fibo_extension" and i == 3:
                role = "fibo_end_time"
            yield (chart._make_edit_handle(obj.id, role, i),
                   QPointF(chart._time_to_x(pt[0]), chart._price_to_y(pt[1])))

        # fibo_price / fibo_time: extra Handle für t_end (horizontale Ausdehnung)
        if obj.kind in ("fibo_price", "fibo_time") and len(obj.points) >= 2:
            extra = obj.extra or {}
            t_end = extra.get('t_end', obj.points[1][0])
            # Handle in der vertikalen Mitte des Charts
            cr    = chart._get_chart_rect()
            mid_y = cr.top() + cr.height() / 2
            p_end = chart._y_to_price(mid_y)
            yield (chart._make_edit_handle(obj.id, "fibo_end_time", -1),
                   QPointF(chart._time_to_x(t_end), mid_y))

    def hit_test(self, pos):
        """Vollständiger Hit-Test: Handles zuerst, dann Body. Public API für ChartView."""
        chart  = self._chart
        px, py = pos.x(), pos.y()
        r2     = chart._handle_hit_radius ** 2
        candidates = chart._get_hit_candidates(px, py)

        for obj in reversed(candidates):
            if not obj.visible or obj.locked:
                continue
            for handle, hpos in self._iter_object_handles(obj):
                d2 = (hpos.x() - px) ** 2 + (hpos.y() - py) ** 2
                if d2 <= r2:
                    return HitResult(obj, "handle",
                                     point_index=handle.point_index,
                                     handle_role=handle.role, distance=d2)

        best = HitResult(None, "none")
        for obj in reversed(candidates):
            if not obj.visible or obj.locked or len(obj.points) < 2:
                continue

            # Segmente für Body-Hit sammeln
            segments = []
            for i in range(len(obj.points) - 1):
                segments.append((
                    chart._time_to_x(obj.points[i][0]),
                    chart._price_to_y(obj.points[i][1]),
                    chart._time_to_x(obj.points[i + 1][0]),
                    chart._price_to_y(obj.points[i + 1][1]),
                ))
            # Channel: auch Linie 2 testen
            if obj.kind == "channel":
                offset = float(obj.extra.get("channel_offset_price", 0.0))
                t0, p0 = obj.points[0]
                t1, p1 = obj.points[1]
                segments.append((
                    chart._time_to_x(t0), chart._price_to_y(p0 + offset),
                    chart._time_to_x(t1), chart._price_to_y(p1 + offset),
                ))

            for x1, y1, x2, y2 in segments:
                d2 = point_segment_distance_squared(px, py, x1, y1, x2, y2)
                if d2 < 64 and d2 < best.distance:
                    best = HitResult(obj, "body", distance=d2)
        return best

    def hit_test_handles(self, pos):
        """Nur Handle-Treffer. Public API für ChartView."""
        result = self.hit_test(pos)
        return result if result.hit_type == "handle" else HitResult(None, "none")

    # ------------------------------------------------------------------
    # Pip-Messer
    # ------------------------------------------------------------------

    def _toggle_pip_messer(self) -> None:
        chart = self._chart
        chart._pip_messer_mode = not chart._pip_messer_mode
        if chart._pip_messer_mode:
            chart._emit_status("📏 Pip Messer: AKTIVIERT!")
            chart.setCursor(Qt.CursorShape.CrossCursor)
        else:
            chart._emit_status("📏 Pip Messer: Deaktiviert")
            chart._pip_start_pos = None
            chart.setCursor(Qt.CursorShape.ArrowCursor)

    # ------------------------------------------------------------------
    # Easter Egg
    # ------------------------------------------------------------------

    def _activate_easter_egg(self) -> None:
        from PyQt6.QtGui import QColor
        chart = self._chart
        chart._easter_egg_mode = not chart._easter_egg_mode
        if chart._easter_egg_mode:
            # Generation hochzählen → Renderer-Cache für Zufallspixel wird invalidiert
            chart._easter_egg_generation += 1
            chart._emit_status("🎮 Easter Egg Mode: AKTIVIERT! 🌈")
            if chart.wavetools:
                chart.wavetools.wave_color              = QColor(255, 0, 255, 100)
                chart.wavetools.wave_intensity          = 2.0
                chart.wavetools.wave_animation_enabled  = True
            chart._wave_repaint_timer.start()
        else:
            chart._emit_status("🎮 Easter Egg Mode: Deaktiviert")
            if chart.wavetools:
                chart.wavetools.wave_color     = QColor(0, 160, 255, 60)
                chart.wavetools.wave_intensity = 0.7
        chart.update()

    # ------------------------------------------------------------------
    # Utilities
    # ------------------------------------------------------------------

    def _select_candle(self, pos: QPointF) -> None:
        chart = self._chart
        if not chart.candles:
            return
        t = chart._x_to_time(pos.x())
        # FIX #5: O(log n) statt O(n) — _candles_ts ist bereits sortiert
        ts  = chart._candles_ts
        idx = bisect.bisect_left(ts, t)
        idx = max(0, min(idx, len(chart.candles) - 1))
        # Prüfen ob der linke Nachbar näher liegt
        if idx > 0 and abs(ts[idx - 1] - t) < abs(ts[idx] - t):
            idx -= 1
        chart.selected_candle_index = idx
        chart.update()

    def _show_properties_dialog(self, obj: "DrawingObject") -> None:
        # FIX #8: zentralisiert in ui/dialog_helpers.py — kein duplizierter Code mehr
        try:
            from ui.dialog_helpers import open_properties_dialog
        except ImportError:
            self._chart._emit_status("PropertiesDialog nicht gefunden")
            return
        open_properties_dialog(obj, self._chart, parent_widget=self._chart)

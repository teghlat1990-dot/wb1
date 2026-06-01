"""
core/chart_view.py
------------------
Haupt-Chart-Komponente — nach Mixin-Refactoring.

ChartView ist reiner Koordinator (~350 Zeilen).
Ausgelagerte Logik:

  Mixins (kein eigener State, nur _init_*_state()-Aufruf):
    ChartZoomMixin      → core/chart_zoom_mixin.py       (Zoom-State + Zoom-Logik)
    ChartLiveDataMixin  → core/chart_live_data_mixin.py  (Timer/Pulse/Wave/Live)
    ChartDataMixin      → core/chart_data_mixin.py       (Candle-Fetch/-Apply/-Convert)

  Komposition (eigener Zustand in Klassen):
    ChartRenderer       → core/chart_renderer.py
    ChartInteraction    → core/chart_interaction.py
    ChartSerializer     → core/chart_serializer.py

Keine _draw_*-Methoden hier.
Keine Event-Handler-Logik hier.
"""

from __future__ import annotations

import copy
import uuid
import logging
from collections import deque
from typing import Optional, List, Tuple, Dict, Any
from dataclasses import dataclass  # noqa: F401 — wird von chart_types re-exportiert

_log = logging.getLogger(__name__)

from PyQt6.QtCore import Qt, QRectF, QPointF, pyqtSignal, QTimer
from PyQt6.QtGui import (QPainter, QPen, QColor, QFont, QMouseEvent,
                         QWheelEvent, QKeyEvent, QPixmap, QBrush, QPainterPath)
from PyQt6.QtWidgets import QWidget, QDialog

# ---------------------------------------------------------------------------
# Konstanten — zentral aus core.constants, hier re-exportiert für
# Rückwärtskompatibilität (bestehender Code importiert von core.chart_view).
# ---------------------------------------------------------------------------
from core.constants import (  # noqa: E402
    FIBO_LEVELS_WAVEBASIS_DEFAULT,
    TIMEFRAME_SEQUENCE,
    TIMEFRAME_SECONDS,
    MAX_CANDLE_HISTORY,
)

# ---------------------------------------------------------------------------
# Optionale Importe — Fallback auf core.fallbacks
# ---------------------------------------------------------------------------
try:
    from core.objects.base import DrawingObject, EditHandle, Candle, InteractionState
    from core.wave_engine import WaveBasis
    from core.wave_tools import WaveTools
    from core.wave_validator import get_validator, ValidationResult
    from core.fibo_projection import get_projector, ProjectionResult
    from core.candle_cache import get_candle_cache, CachedCandle
    from core.wave_degree import DEFAULT_DEGREE_ID
    from core.theme import get_theme
    from core.indicators import (IndicatorManager, RSIIndicator, VolumeIndicator,
                                  MovingAverageIndicator, BollingerBandsIndicator)
    from utils.color import mk_color
    from utils.geometry import clamp, point_segment_distance_squared
    from utils.cache import PixmapCache
except ImportError as _ie:
    import os as _os
    if _os.environ.get("WAVEBASIS_DEBUG"):
        import traceback as _tb
        print(f"[CHART_VIEW] Optionaler Import nicht verfügbar: {_ie}", flush=True)
        _tb.print_exc()
    from core.fallbacks import (
        DrawingObject, EditHandle, Candle, InteractionState,
        WaveBasis, WaveTools,
        IndicatorManager, RSIIndicator, VolumeIndicator,
        MovingAverageIndicator, BollingerBandsIndicator,
        mk_color, clamp, point_segment_distance_squared, PixmapCache,
        ValidationResult, get_validator, ProjectionResult, get_projector,
        get_candle_cache, CachedCandle, DEFAULT_DEGREE_ID, get_theme,
    )

# ---------------------------------------------------------------------------
# Mixins
# ---------------------------------------------------------------------------
from core.chart_zoom_mixin      import ChartZoomMixin
from core.chart_live_data_mixin import ChartLiveDataMixin
from core.chart_data_mixin      import ChartDataMixin

# ---------------------------------------------------------------------------
# Datenklassen — in core.chart_types ausgelagert (bricht Zirkel zu
# chart_interaction). Re-Export für Rückwärtskompatibilität.
# ---------------------------------------------------------------------------
from core.chart_types import HitResult, DragContext  # noqa: E402

# ---------------------------------------------------------------------------
# MagnifierOverlay — optionaler Import (Fallback: kein Overlay-Objekt)
# ---------------------------------------------------------------------------
try:
    from core.magnifier_overlay import MagnifierOverlay as _MagnifierOverlay
except ImportError:
    _MagnifierOverlay = None


# ---------------------------------------------------------------------------
# Objekt-Index (Vorfilter für Hit-Test)
# ---------------------------------------------------------------------------
class _ObjectIndex:
    """
    Leichtgewichtiger Spatial-Vorfilter für Hit-Tests.
    Speichert BBox in Modell-Koordinaten direkt am Objekt.

    TODO v2: shapely.strtree.STRtree wenn Objektzahl > 500.
    """

    def __init__(self) -> None:
        self._bboxes: Dict[str, Tuple[float, float, float, float]] = {}
        self._chart = None  # wird von ChartView nach __init__ gesetzt

    def _bbox_of(self, obj: DrawingObject) -> Tuple[float, float, float, float]:
        if not obj.points:
            obj.bbox_model = (0.0, 0.0, 0.0, 0.0)
            obj.bbox_dirty = False
            return obj.bbox_model
        ts = [pt[0] for pt in obj.points]
        ps = [pt[1] for pt in obj.points]
        # Channel: Linie 2 (versetzt) ebenfalls in BBox einbeziehen
        if obj.kind == "channel":
            offset = float(obj.extra.get("channel_offset_price", 0.0))
            ps += [pt[1] + offset for pt in obj.points]
        # fibo_price / fibo_time: t_end Handle liegt außerhalb der Punkte-BBox.
        # Der Handle sitzt bei mid_y (vertikale Chart-Mitte) → diesen Preiswert
        # ebenfalls in die BBox einbeziehen, damit candidates_near ihn findet.
        if obj.kind in ("fibo_price", "fibo_time") and "t_end" in obj.extra:
            ts.append(float(obj.extra["t_end"]))
            if self._chart is not None:
                try:
                    cr = self._chart._get_chart_rect()
                    mid_price = self._chart._y_to_price(cr.top() + cr.height() / 2)
                    ps.append(mid_price)
                except Exception:
                    pass
        obj.bbox_model = (min(ts), min(ps), max(ts), max(ps))
        obj.bbox_dirty = False
        return obj.bbox_model

    def update_one(self, obj: DrawingObject) -> None:
        bbox = self._bbox_of(obj) if obj.bbox_dirty else obj.bbox_model
        self._bboxes[obj.id] = bbox or (0.0, 0.0, 0.0, 0.0)

    def remove(self, obj_id: str) -> None:
        self._bboxes.pop(obj_id, None)

    def rebuild(self, objects: List[DrawingObject]) -> None:
        self._bboxes.clear()
        for obj in objects:
            self.update_one(obj)

    def mark_dirty(self, obj: DrawingObject) -> None:
        obj.bbox_dirty = True

    def candidates_near(self, t: float, p: float,
                         t_margin: float, p_margin: float) -> List[str]:
        return [
            obj_id
            for obj_id, (t_min, p_min, t_max, p_max) in self._bboxes.items()
            if (t_min - t_margin <= t <= t_max + t_margin and
                p_min - p_margin <= p <= p_max + p_margin)
        ]


# ---------------------------------------------------------------------------
# ChartView
# ---------------------------------------------------------------------------
class ChartView(ChartZoomMixin, ChartLiveDataMixin, ChartDataMixin, QWidget):
    """
    Haupt-Chart-Komponente — reiner Koordinator.

    Verantwortung:  State-Haltung + Koordination
    Zoom-Logik:     → ChartZoomMixin
    Live/Timer:     → ChartLiveDataMixin
    Candle-Daten:   → ChartDataMixin
    Rendering:      → ChartRenderer
    Interaktion:    → ChartInteraction
    Persistenz:     → ChartSerializer
    """

    selection_changed = pyqtSignal(object)
    zoom_changed      = pyqtSignal(float)
    status_message    = pyqtSignal(str)
    bid_clicked       = pyqtSignal(str, float)
    ask_clicked       = pyqtSignal(str, float)
    timeframe_changed = pyqtSignal(str)
    _candles_ready    = pyqtSignal(object, str, str, object, float, float)
    objects_changed   = pyqtSignal()          # feuert bei add / delete / paste → SidePanel
    sl_tp_changed     = pyqtSignal(float, float)  # (sl_price, tp_price) → Trading Panel

    TOOL_CLICKS: Dict[str, int] = {
        "hline": 1, "line": 2, "channel": 3,
        "fibo_price": 2, "fibo_time": 2,
        "fibo_extension": 4,
        "fibo_expansion": 3,
        "fibo_fan":       2,
        "fibo_arc":       2,
        "draw_trendline": 2, "draw_arrow": 2,
        "ew_impulse": 6, "ew_abc": 4, "ew_wxy": 4,
        "ew_wxyxz": 6, "ew_triangle": 6, "ew_ld": 6, "ew_ed": 6,
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        # ------------------------------------------------------------------
        # Kompositions-Objekte (Renderer / Interaction / Serializer)
        # ------------------------------------------------------------------
        try:
            from core.chart_renderer import ChartRenderer
        except ImportError as _e:
            _log.error("ChartRenderer nicht gefunden: %s", _e)
            class ChartRenderer:  # type: ignore[no-redef]
                def __init__(self, chart): self._chart = chart
                def paint(self, painter): pass
                def format_price(self, price: float) -> str: return str(round(price, 5))

        try:
            from core.chart_interaction import ChartInteraction
        except ImportError as _e:
            _log.error("ChartInteraction nicht gefunden: %s", _e)
            class ChartInteraction:  # type: ignore[no-redef]
                def __init__(self, chart): self._chart = chart
                def mouse_press(self, e): pass
                def mouse_move(self, e): pass
                def mouse_release(self, e): pass
                def mouse_double_click(self, e): pass
                def wheel(self, e): pass
                def key_press(self, e): pass
                def hit_test(self, pos):
                    return HitResult(None, "none")
                def _select_candle(self, pos): pass

        try:
            from core.chart_serializer import ChartSerializer
        except ImportError as _e:
            _log.error("ChartSerializer nicht gefunden: %s", _e)
            class ChartSerializer:  # type: ignore[no-redef]
                def __init__(self, chart): self._chart = chart
                def to_dict(self) -> dict: return {}
                def from_dict(self, d: dict) -> None: pass

        self._renderer    = ChartRenderer(self)
        self._interaction = ChartInteraction(self)
        self._serializer  = ChartSerializer(self)

        # Ruler
        try:
            from core.ruler_tool import RulerTool
            self._ruler = RulerTool(self)
        except ImportError:
            self._ruler = None

        # ------------------------------------------------------------------
        # Engine / Cache / Debug
        # ------------------------------------------------------------------
        self.wavebasis     = WaveBasis()
        self.cache         = PixmapCache()
        self.debug_enabled = False

        # ------------------------------------------------------------------
        # Elliott-Wellen
        # ------------------------------------------------------------------
        self._validator             = get_validator()
        self._projector             = get_projector()
        self._candle_cache          = get_candle_cache()
        self.validation_enabled:  bool = True
        self.active_wave_degree:  str  = DEFAULT_DEGREE_ID

        # ------------------------------------------------------------------
        # WaveTools (visual-only)
        # ------------------------------------------------------------------
        self.wavetools: Optional[WaveTools] = None

        # ------------------------------------------------------------------
        # Easter Eggs
        # ------------------------------------------------------------------
        self._easter_egg_mode  = False
        self._pip_messer_mode  = False
        self._pip_start_pos:   Optional[QPointF] = None
        self._konami_code:     List[str] = []
        self._konami_sequence  = ["u","u","d","d","l","r","l","r","b","a"]

        # ------------------------------------------------------------------
        # Status
        # ------------------------------------------------------------------
        self._status_callback = None

        # ------------------------------------------------------------------
        # Indikatoren
        # ------------------------------------------------------------------
        self.indicator_manager = IndicatorManager()
        self.indicator_manager.add_indicator("RSI",    RSIIndicator(14))
        self.indicator_manager.add_indicator("Volume", VolumeIndicator())
        self.indicator_manager.add_indicator("SMA20",  MovingAverageIndicator(20, "SMA"))
        self.indicator_manager.add_indicator("EMA20",  MovingAverageIndicator(20, "EMA"))
        self.indicator_manager.add_indicator("BB",     BollingerBandsIndicator(20, 2.0))

        # ------------------------------------------------------------------
        # Chart-Daten
        # ------------------------------------------------------------------
        self.timeframe             = "H1"
        self.symbol                = "EURUSD"
        self._market_data_provider = None
        self.candles:      List[Candle] = []
        self._candles_ts:  List[float]  = []
        self.visible_first_index   = 0
        self.visible_count         = 80

        # Padding
        self.padding_top    = 0.05
        self.padding_bottom = 0.05

        # View-Cache (Koordinaten)
        self._vis_low     = 0.0
        self._vis_high    = 0.0
        self._vis_span    = 1.0
        self._vis_first_t = 0.0
        self._vis_last_t  = 0.0

        # ------------------------------------------------------------------
        # Objekte & Selektion
        # ------------------------------------------------------------------
        # ------------------------------------------------------------------
        # SL / TP Linien (Trading Panel Integration)
        # ------------------------------------------------------------------
        self._sl_price: float = 0.0   # 0 = nicht gesetzt
        self._tp_price: float = 0.0
        self._sl_dragging: bool = False
        self._tp_dragging: bool = False

        # Offene Positionen für dieses Symbol (von ProviderController gesetzt)
        self._open_positions: list = []   # Liste von dicts (siehe set_open_positions)

        self.objects:               List[DrawingObject] = []
        self.selected_object_id:    Optional[str]       = None
        self.selected_candle_index: Optional[int]       = None
        self.objects_hidden:        bool                = False

        # ------------------------------------------------------------------
        # Tool-Zustand
        # ------------------------------------------------------------------
        self.current_tool       = "select"
        self._tool_click_state: Dict[str, List[Tuple[float, float]]] = {}
        self._tool_click_anchors: Dict[str, Dict[int, dict]] = {}  # tool → {click_idx: anchor}

        # ------------------------------------------------------------------
        # Interaktion
        # ------------------------------------------------------------------
        self._interaction_state          = InteractionState.IDLE
        self._hover_pos:  Optional[QPointF] = None
        self._panning               = False
        self._pan_start_x           = 0.0
        self._pan_start_y           = 0.0
        self._pan_start_padding_top    = 0.05
        self._pan_start_padding_bottom = 0.05
        self._visible_first_at_pan_start = 0.0
        self._future_offset         = 0
        self._handle_hit_radius     = 6.0
        self._drag_context:  Optional[DragContext] = None

        # ------------------------------------------------------------------
        # Indikator-Cache
        # ------------------------------------------------------------------
        self._indicators_dirty: bool = True

        # ------------------------------------------------------------------
        # Objekt-Index
        # ------------------------------------------------------------------
        self._object_index: _ObjectIndex = _ObjectIndex()
        self._object_index._chart = self

        # ------------------------------------------------------------------
        # Undo / Redo / Clipboard
        # ------------------------------------------------------------------
        self._max_undo_states = 50
        self._undo_stack: deque = deque(maxlen=self._max_undo_states)
        self._redo_stack: deque = deque(maxlen=self._max_undo_states)
        self._clipboard:  Optional[dict] = None

        # ------------------------------------------------------------------
        # Overlay
        # ------------------------------------------------------------------
        self._next_subwaves_overlay: Optional[Dict[str, Any]] = None
        self._next_subwaves_locked   = False

        # ------------------------------------------------------------------
        # Chart-Rect-Cache
        # ------------------------------------------------------------------
        self._chart_rect_cache:      Optional[QRectF] = None
        self._chart_rect_cache_size: Optional[tuple]  = None

        # ------------------------------------------------------------------
        # Easter-Egg — Generation wird bei jeder Aktivierung inkrementiert,
        # damit der Renderer-Cache für die Zufallspixel invalidiert wird.
        # ------------------------------------------------------------------
        self._easter_egg_generation: int = 0

        # ------------------------------------------------------------------
        # Crosshair-Throttle
        # ------------------------------------------------------------------
        self._last_hover_update: float = 0.0

        # ------------------------------------------------------------------
        # Snap-Preview (Magnet-Effekt visuell)
        # _snap_preview_screen : Bildschirmkoordinaten des einrastenden Punktes
        # _snap_preview_kind   : "ew" | "candle" | None
        # ------------------------------------------------------------------
        self._snap_preview_screen: Optional[QPointF] = None
        self._snap_preview_kind:   Optional[str]     = None
        self._snap_anchor:         Optional[dict]    = None   # aktueller Snap-Anker
        self._snap_anchor_candidate: Optional[dict]  = None   # intern fuer _snap_point

        # ------------------------------------------------------------------
        # Magnifier (Lupe) — MotiveWave-Style persistentes Overlay
        # ------------------------------------------------------------------
        self._magnifier_mode:    bool              = False   # Modus aktiv (Bereich ziehen)
        self._magnifier_drag_start: Optional[QPointF] = None  # temporärer Startpunkt
        self._magnifier_drag_rect:  Optional[QRectF]  = None  # temporäres Ziehechteck
        # Persistentes Overlay (bleibt nach Mausloslassen stehen):
        self._magnifier_active:  bool              = False
        self._magnifier_rect:    QRectF            = QRectF()  # Screen-Position der Lupe
        self._magnifier_t_start: float             = 0.0       # Zeitbereich links
        self._magnifier_t_end:   float             = 0.0       # Zeitbereich rechts
        # Close-Button-Rect (wird vom Renderer gesetzt, vom Interaction gelesen)
        self._magnifier_close_rect: QRectF         = QRectF()

        # ------------------------------------------------------------------
        # Mixin-State initialisieren
        # ------------------------------------------------------------------
        self._init_zoom_state()       # ChartZoomMixin
        self._init_live_data_state()  # ChartLiveDataMixin
        self._init_data_state()       # ChartDataMixin

        # ------------------------------------------------------------------
        # MagnifierOverlay — MotiveWave-Style Lupe als eigenständiges Objekt
        # ------------------------------------------------------------------
        if _MagnifierOverlay is not None:
            self.magnifier = _MagnifierOverlay(self)
        else:
            self.magnifier = None
        self._zoom_selection_active  = False   # State für das Ziehen des Zoom-Rechtecks

        # ------------------------------------------------------------------
        # Viewport-Zoom (Doppelklick-Modus) — kein TF-Wechsel, nur Sichtbereich
        # ------------------------------------------------------------------
        self._viewport_zoom_mode:   bool              = False
        self._viewport_zoom_start:  Optional[QPointF] = None
        self._viewport_zoom_rect:   Optional[QRectF]  = None

        # ------------------------------------------------------------------
        # Async-Signal verbinden (muss nach allen State-Inits stehen)
        # ------------------------------------------------------------------
        self._candles_ready.connect(self._on_async_candles)
        self._update_view_state()

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------
    @property
    def market_data_provider(self):
        return self._market_data_provider

    @market_data_provider.setter
    def market_data_provider(self, provider):
        # Nur den Provider speichern — KEIN automatisches Nachladen.
        # _apply_capital_provider() entscheidet explizit über Candle-Reload.
        self._market_data_provider = provider

    # ------------------------------------------------------------------
    # Qt Event-Delegation → ChartInteraction
    # ------------------------------------------------------------------
    def paintEvent(self, event) -> None:
        p = QPainter(self)
        self._renderer.paint(p)
        if self._ruler and self._ruler.is_active:
            self._ruler.draw(p)

        # NEU: MagnifierOverlay ganz oben drüber zeichnen
        if self.magnifier is not None and self.magnifier.active:
            self.magnifier.draw(p)

        # Zeichne das Auswahl-Rechteck während des Ziehens (Zoom-Selection)
        if self._zoom_selection_active and hasattr(self, "_zoom_rect") \
                and self._zoom_rect is not None:
            p.setPen(QPen(QColor("#f0b90b"), 1, Qt.PenStyle.DashLine))
            p.setBrush(QBrush(QColor(240, 185, 11, 30)))
            p.drawRect(self._zoom_rect)

        # Zeichne das Auswahl-Rechteck für den Viewport-Zoom (Doppelklick)
        if self._viewport_zoom_mode and self._viewport_zoom_rect is not None:
            p.setPen(QPen(QColor("#26c6da"), 1, Qt.PenStyle.DashLine))
            p.setBrush(QBrush(QColor(38, 198, 218, 30)))
            p.drawRect(self._viewport_zoom_rect)

        p.end()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if self.current_tool == "ruler" and self._ruler:
            if self._ruler.is_active:
                self._ruler.stop()
            else:
                self._ruler.start(event.position())
            self.update()
            return
        self._interaction.mouse_press(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self.current_tool == "ruler" and self._ruler and self._ruler.is_active:
            self._ruler.update(event.position())
            self.update()
            return
        self._interaction.mouse_move(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self.current_tool == "ruler" and self._ruler:
            self.update()
            return
        self._interaction.mouse_release(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        self._interaction.mouse_double_click(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        self._interaction.key_press(event)
        super().keyPressEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:
        self._interaction.wheel(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if not hasattr(self, "_chart_rect_cache"):
            return
        self._chart_rect_cache      = None
        self._chart_rect_cache_size = None
        self._update_view_state()
        self.cache.invalidate_all()
        if hasattr(self, "_renderer"):
            self._renderer._final_pixmap = None
        QTimer.singleShot(0, self.update)

    def enterEvent(self, event) -> None:
        """Fadenkreuz-Cursor wenn ein Zeichentool aktiv ist."""
        if getattr(self, "current_tool", None) and self.current_tool != "select":
            self.setCursor(Qt.CursorShape.CrossCursor)
        else:
            self.setCursor(Qt.CursorShape.ArrowCursor)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        """Normaler Cursor sobald die Maus den Chart verlässt."""
        self.setCursor(Qt.CursorShape.ArrowCursor)
        super().leaveEvent(event)

    # ------------------------------------------------------------------
    # Serialisierung-Delegation → ChartSerializer
    # ------------------------------------------------------------------
    def _serialize_obj(self, obj: DrawingObject) -> dict:
        return self._serializer.serialize_obj(obj)

    def _restore_state(self, state: dict) -> None:
        self._serializer.restore_state(state)

    def to_dict(self) -> dict:
        return self._serializer.to_dict()

    def from_dict(self, data: dict) -> None:
        self._serializer.from_dict(data)

    def export_chart_as_image(self, path: str, fmt: str = "PNG") -> bool:
        return self._serializer.export_chart_as_image(path, fmt)

    def export_project_data(self, path: str) -> bool:
        return self._serializer.export_project_data(path)

    def export_candles_as_csv(self, path: str) -> bool:
        return self._serializer.export_candles_as_csv(path)

    def import_project_data(self, path: str) -> bool:
        return self._serializer.import_project_data(path)

    # ------------------------------------------------------------------
    # Indikatoren
    # ------------------------------------------------------------------
    def _invalidate_chart_rect_cache(self) -> None:
        self._chart_rect_cache      = None
        self._chart_rect_cache_size = None
        self._invalidate_cache()

    def toggle_indicator(self, name: str) -> None:
        self.indicator_manager.toggle_indicator(name)
        self.indicator_manager.calculate_all(self.candles)
        self._indicators_dirty = True
        self.cache.invalidate_indicators()
        self._invalidate_chart_rect_cache()
        status = "aktiviert" if self.indicator_manager.is_active(name) else "deaktiviert"
        self._emit_status(f"📊 {name} {status}")

    def get_indicator_data(self, name: str):
        return self.indicator_manager.get_indicator_data(name)

    # ------------------------------------------------------------------
    # Overlay
    # ------------------------------------------------------------------
    def set_next_subwaves_overlay(self, payload) -> None:
        self._next_subwaves_overlay = payload
        self.update()

    def clear_next_subwaves_overlay(self) -> None:
        self._next_subwaves_overlay = None
        self.update()

    # ------------------------------------------------------------------
    # Magnifier (Lupe) — öffentliche API
    # ------------------------------------------------------------------
    def toggle_magnifier_mode(self) -> None:
        """Aktiviert/deaktiviert den Lupe-Zeichen-Modus (Bereich ziehen)."""
        self._magnifier_mode = not self._magnifier_mode
        if self._magnifier_mode:
            self._emit_status("🔍 Lupe: Bereich ziehen — ESC zum Abbrechen")
            self.setCursor(Qt.CursorShape.CrossCursor)
        else:
            self._magnifier_drag_start = None
            self._magnifier_drag_rect  = None
            self.setCursor(Qt.CursorShape.ArrowCursor)
        self.update()

    def activate_magnifier(self, start_x_pix: float, end_x_pix: float,
                           screen_rect: "QRectF") -> None:
        """
        Aktiviert die persistente Lupe für den angegebenen Pixel-Bereich.

        Konvertiert Pixel-X-Koordinaten in Modell-Zeitstempel und befüllt
        das MagnifierOverlay mit den passenden Candles des Ausschnitts.

        Kompatibilität: Die ältere interne API (t_start, t_end, screen_rect)
        wird über activate_magnifier_by_time() bereitgestellt.
        """
        t_start = self._x_to_time(start_x_pix)
        t_end   = self._x_to_time(end_x_pix)

        # Sicherstellen, dass t_start < t_end
        if t_start > t_end:
            t_start, t_end = t_end, t_start

        # Candles im Zeitbereich filtern
        sub_data = [c for c in self.candles if t_start <= c.timestamp <= t_end]

        if sub_data and self.magnifier is not None:
            self.magnifier.set_range(t_start, t_end, screen_rect, sub_data)
            self._emit_status("🔍 Lupe aktiv — ✕ klicken zum Schließen")
            self.update()
            return

        # Fallback: altes State-basiertes Verhalten (kein MagnifierOverlay-Objekt)
        self._magnifier_active  = True
        self._magnifier_t_start = t_start
        self._magnifier_t_end   = t_end
        self._magnifier_rect    = screen_rect
        self._magnifier_drag_rect  = None
        self._magnifier_drag_start = None
        self._emit_status("🔍 Lupe aktiv — ✕ klicken zum Schließen")
        self.update()

    def activate_magnifier_by_time(self, t_start: float, t_end: float,
                                    screen_rect: "QRectF") -> None:
        """
        Aktiviert die persistente Lupe direkt per Zeitstempel-Bereich.
        (Interne Hilfsmethode für ChartInteraction & ChartRenderer.)
        """
        self._magnifier_active  = True
        self._magnifier_t_start = t_start
        self._magnifier_t_end   = t_end
        self._magnifier_rect    = screen_rect
        self._magnifier_drag_rect  = None
        self._magnifier_drag_start = None
        self._emit_status("🔍 Lupe aktiv — ✕ klicken zum Schließen")
        self.update()

    def deactivate_magnifier(self) -> None:
        """Schließt die persistente Lupe."""
        self._magnifier_active     = False
        self._magnifier_drag_start = None
        self._magnifier_drag_rect  = None
        self.update()

    def lock_next_subwaves_overlay(self) -> None:
        self._next_subwaves_locked = True
        self._emit_status("🔒 Subwaves locked")

    def unlock_next_subwaves_overlay(self) -> None:
        self._next_subwaves_locked = False
        self._emit_status("🔓 Subwaves unlocked")

    # ------------------------------------------------------------------
    # Tool-Engine
    # ------------------------------------------------------------------
    def set_tool(self, tool_name: str) -> None:
        if tool_name != "ruler" and self._ruler:
            self._ruler.stop()
        self.current_tool = tool_name
        self.reset_tool_state()
        # Cursor sofort aktualisieren, auch wenn die Maus schon im Widget ist
        if self.underMouse():
            if tool_name and tool_name != "select":
                self.setCursor(Qt.CursorShape.CrossCursor)
            else:
                self.setCursor(Qt.CursorShape.ArrowCursor)
        self.update()

    def reset_tool_state(self, reason: str = "") -> None:
        if self.current_tool in self._tool_click_state:
            self._tool_click_state[self.current_tool] = []
        self._panning              = False
        self._drag_context         = None
        self._interaction_state    = InteractionState.IDLE
        self._snap_preview_screen  = None
        self._snap_preview_kind    = None
        self._snap_anchor          = None
        self._snap_anchor_candidate = None
        if self.current_tool in self._tool_click_anchors:
            self._tool_click_anchors[self.current_tool] = {}
        if self.debug_enabled and reason:
            self._emit_status(f"[reset] {reason}")
        self.update()

    def _complete_tool_object(self, tool: str,
                               clicks: List[Tuple[float, float]]) -> None:
        obj_id  = str(uuid.uuid4())

        # ── Channel: Sonderbehandlung ────────────────────────────────────
        # clicks = [(t0,p0), (t1,p1), (t2,p2)]
        # t2/p2 ist der dritte Klick der die Breite festlegt.
        # Offset = senkrechter Preisabstand von p2 zur Linie 1 bei t2.
        # Wir speichern nur points[0] und points[1]; der Offset landet in extra.
        if tool == "channel" and len(clicks) == 3:
            t0, p0 = clicks[0]
            t1, p1 = clicks[1]
            t2, p2 = clicks[2]
            # Interpoliere Preis auf Linie 1 bei t2
            if abs(t1 - t0) > 0:
                ratio  = (t2 - t0) / (t1 - t0)
                p_on_l1 = p0 + ratio * (p1 - p0)
            else:
                p_on_l1 = (p0 + p1) / 2
            offset = p2 - p_on_l1
            new_obj = DrawingObject(
                id=obj_id, kind=tool,
                points=[clicks[0], clicks[1]],
            )
            new_obj.extra["channel_offset_price"] = offset
        else:
            new_obj = DrawingObject(id=obj_id, kind=tool, points=clicks.copy())

        if tool.startswith("ew_"):
            new_obj.extra["degree"] = self.active_wave_degree
            # Hierarchie: wenn eine übergeordnete EW-Welle ausgewählt ist,
            # wird die neue Welle automatisch als Subwelle verknüpft.
            # Das ermöglicht die MotiveWave-artige visuelle Integration.
            if self.selected_object_id:
                parent = next(
                    (o for o in self.objects if o.id == self.selected_object_id
                     and o.kind.startswith("ew_")),
                    None
                )
                if parent is not None:
                    new_obj.parent_id = parent.id
        # Anker-Verknuepfungen auf das neue Objekt uebertragen
        anchors = self._tool_click_anchors.get(tool, {})
        if anchors:
            new_obj.extra["anchors"] = {str(k): v for k, v in anchors.items()}
        if self.objects_hidden:
            new_obj.visible = False
        self._push_undo_state()
        self.objects.append(new_obj)
        self._object_index.update_one(new_obj)
        self.cache.invalidate_objects()
        self._tool_click_state[tool] = []
        self.current_tool       = "select"
        self.selected_object_id = obj_id
        self.selection_changed.emit(new_obj)
        self.update()
        self._emit_status(f"{tool} object created")
        self.objects_changed.emit()

        if tool.startswith("ew_"):
            if self.validation_enabled:
                result = self._validator.validate(tool, new_obj.points)
                self._apply_validation_result(new_obj, result)

            # ── Hierarchie-Validierung ────────────────────────────────────
            # Wenn die neue Welle einer Parent-Welle zugeordnet ist, prüfen
            # wir sofort ob alle Geschwister-Wellen (gleicher parent_id) noch
            # in den Zeit- und Preis-Grenzen der Parent-Welle liegen.
            if new_obj.parent_id:
                parent = next(
                    (o for o in self.objects if o.id == new_obj.parent_id),
                    None
                )
                if parent is not None:
                    siblings = [
                        o for o in self.objects
                        if o.parent_id == new_obj.parent_id
                    ]
                    is_ok, msg = self._validator.validate_subwaves(parent, siblings)
                    if not is_ok:
                        new_obj.color = "#FF4444"
                        self._emit_status(f"⚠️ Struktur-Fehler: {msg}")
                        _log.warning("Subwave hierarchy violation: %s", msg)
                    else:
                        self._emit_status(
                            f"✅ Hierarchie OK — {len(siblings)} Subwelle(n) "
                            f"in Parent {parent.kind[:12]}…"
                        )
            # ─────────────────────────────────────────────────────────────

            try:
                from intelligence.pattern_recorder import get_recorder
                get_recorder().on_pattern_completed(
                    new_obj,
                    getattr(self, "symbol", "UNKNOWN"),
                    getattr(self, "timeframe", "H1"))
            except Exception as _pe:
                _log.debug("pattern_recorder nicht verfügbar: %s", _pe)

    # ------------------------------------------------------------------
    # Elliott-Wellen-Validierung
    # ------------------------------------------------------------------
    def toggle_validation(self, enabled: bool) -> None:
        self.validation_enabled = enabled
        status = "aktiviert" if enabled else "deaktiviert"
        self._emit_status(f"🔍 Wave-Validierung {status}")
        self.cache.invalidate_objects()
        self.update()

    def _apply_validation_result(self, obj: DrawingObject,
                                  result: "ValidationResult") -> None:
        obj.extra["validation"] = {
            "is_valid":   result.is_valid,
            "violations": [
                {"rule_id": v.rule_id, "message": v.message,
                 "severity": v.severity, "wave_index": v.wave_index}
                for v in result.violations
            ],
            "suggestions": result.suggestions,
        }
        projection = self._projector.project(obj.kind, obj.points)
        if projection is not None:
            obj.extra["fibo_projections"] = projection.to_dict()
        else:
            obj.extra.pop("fibo_projections", None)
        self.cache.invalidate_objects()
        self.update()
        summary = result.summary()
        if summary:
            self._emit_status(summary)
        for v in result.violations:
            icon = "❌" if v.severity == "error" else "⚠️"
            self._emit_status(f"  {icon} {v.message}")
        for s in result.suggestions:
            self._emit_status(f"  {s}")

    # ------------------------------------------------------------------
    # Undo / Redo
    # ------------------------------------------------------------------
    def _snapshot(self) -> dict:
        """Vollständiger Snapshot des aktuellen Objekt-Zustands (für Undo/Redo)."""
        return {"objects": [self._serialize_obj(o) for o in self.objects]}

    def _push_undo_state(self) -> None:
        new_state = self._snapshot()
        # Doppel-Push vermeiden: wenn der letzte Eintrag identisch ist, nichts tun.
        if self._undo_stack and self._undo_stack[-1] == new_state:
            return
        self._undo_stack.append(new_state)
        self._redo_stack.clear()

    def _pop_undo_state(self) -> bool:
        if not self._undo_stack:
            return False
        self._redo_stack.append(self._snapshot())
        self._restore_state(self._undo_stack.pop())
        self.update()
        return True

    def _pop_redo_state(self) -> bool:
        if not self._redo_stack:
            return False
        self._undo_stack.append(self._snapshot())
        self._restore_state(self._redo_stack.pop())
        self.update()
        return True

    def undo(self) -> None:
        if self._pop_undo_state():
            self._emit_status("↩️ Undo")
            self.objects_changed.emit()

    def redo(self) -> None:
        if self._pop_redo_state():
            self._emit_status("↪️ Redo")
            self.objects_changed.emit()

    def can_undo(self) -> bool:
        return bool(self._undo_stack)

    def can_redo(self) -> bool:
        return bool(self._redo_stack)

    # ------------------------------------------------------------------
    # Clipboard
    # ------------------------------------------------------------------
    def copy_selected(self) -> None:
        if not self.selected_object_id:
            return
        obj = next((o for o in self.objects if o.id == self.selected_object_id), None)
        if obj:
            self._clipboard = self._serialize_obj(obj)
            self._emit_status(f"📋 Kopiert: {obj.kind}")

    # Rückwärtskompatibilität
    copy_selected_objects = copy_selected

    def paste_objects(self) -> None:
        if not self._clipboard:
            return
        data = copy.deepcopy(self._clipboard)
        data["id"] = str(uuid.uuid4())
        t_range = self._vis_last_t - self._vis_first_t
        dt = t_range * 0.02 if t_range > 0 else 1.0
        dp = self._vis_span  * 0.01 if self._vis_span  > 0 else 0.001
        data["points"] = [(t + dt, p + dp) for t, p in data["points"]]
        self._push_undo_state()
        new_obj = DrawingObject(
            id=data["id"], kind=data["kind"], points=data["points"],
            color=data["color"], width=data["width"], alpha=data["alpha"],
            visible=data["visible"], locked=data["locked"],
            extra=data.get("extra", {}),
            parent_id=data.get("parent_id", None),
        )
        self.objects.append(new_obj)
        self._object_index.update_one(new_obj)
        self.cache.invalidate_objects()
        self.update()
        self._emit_status(f"📋 Eingefügt: {data['kind']}")
        self.objects_changed.emit()

    def delete_selected_objects(self) -> None:
        if not self.selected_object_id:
            return
        self._push_undo_state()
        self._object_index.remove(self.selected_object_id)
        self.objects = [o for o in self.objects
                        if o.id != self.selected_object_id]
        self.selected_object_id = None
        self.selection_changed.emit(None)
        self.cache.invalidate_objects()
        self.update()
        self.objects_changed.emit()

    # ------------------------------------------------------------------
    # View-State & Koordinaten
    # ------------------------------------------------------------------
    def scroll_to_end(self) -> None:
        """Scrollt zur aktuellsten Kerze (rechts)."""
        if not self.candles:
            return
        self.visible_first_index = max(0, len(self.candles) - self.visible_count)
        self._update_view_state()
        self.update()

    def _update_view_state(self) -> None:
        if not self.candles:
            return
        if self.visible_first_index == 0 and len(self.candles) > self.visible_count:
            self.visible_first_index = max(0, len(self.candles) - self.visible_count)
        self.visible_first_index = int(clamp(
            self.visible_first_index, 0, max(0, len(self.candles) - 1)))
        self.visible_count = int(clamp(self.visible_count, 10, len(self.candles)))
        last_idx = min(len(self.candles) - 1,
                       self.visible_first_index + self.visible_count - 1)
        visible  = self.candles[self.visible_first_index: last_idx + 1]
        if not visible:
            return
        low  = min(c.low  for c in visible)
        high = max(c.high for c in visible)
        span = high - low or 1.0
        self._vis_low  = low  - span * self.padding_bottom
        self._vis_high = high + span * self.padding_top
        self._vis_span = self._vis_high - self._vis_low or 1.0
        first_t   = self.candles[self.visible_first_index].timestamp
        last_t    = self.candles[last_idx].timestamp
        tf_secs   = TIMEFRAME_SECONDS.get(self.timeframe, 3600)
        half_slot = tf_secs * 0.5
        future_offset = max(0, getattr(self, "_future_offset", 0))
        self._vis_first_t = first_t - half_slot
        self._vis_last_t  = last_t  + half_slot + tf_secs * future_offset

    def sync_to_time_range(self, start_ts: float, end_ts: float) -> None:
        """
        Setzt visible_first_index + visible_count anhand absoluter Zeitstempel
        (MotiveWave-Logik). Kein TF-Wechsel — nur Scroll-/Zoom-Position.

        Wird aufgerufen von:
          - ChartInteraction._zoom_to_selection() als Fallback auf M1
          - ChartInteraction._handle_zoom_selection() für same-TF Bereichs-Zoom
        """
        if not self.candles:
            return
        import bisect as _bisect
        ts        = self._candles_ts           # sortierte Timestamp-Liste (O(log n))
        first_idx = _bisect.bisect_left(ts, start_ts)
        first_idx = int(clamp(first_idx, 0, len(ts) - 1))
        last_idx  = _bisect.bisect_right(ts, end_ts) - 1
        last_idx  = int(clamp(last_idx, first_idx, len(ts) - 1))
        self.visible_first_index = first_idx
        self.visible_count       = max(10, last_idx - first_idx + 1)
        self._update_view_state()
        self.cache.invalidate_candles()
        self.cache.invalidate_objects()
        self.update()

    def _get_chart_rect(self) -> QRectF:
        w = self.width() - 70
        h = self.height() - 25
        # Cache-Key enthaelt auch Indikator-Status —
        # sonst falscher Rect wenn RSI/Volume ein-/ausgeschaltet wird.
        rsi_on = self.indicator_manager.is_active('RSI')
        vol_on = self.indicator_manager.is_active('Volume')
        cache_key = (w, h, rsi_on, vol_on)
        if self._chart_rect_cache is not None and \
                self._chart_rect_cache_size == cache_key:
            return self._chart_rect_cache
        full = QRectF(0, 0, w, h)
        chart_r, _, _ = self._renderer._sub_panel_rects(full)
        self._chart_rect_cache      = chart_r
        self._chart_rect_cache_size = cache_key
        return chart_r

    # ==================================================================
    # SL / TP Linien — Trading Panel Integration
    # ==================================================================

    def set_open_positions(self, positions: list) -> None:
        """
        Setzt die offenen Positionen für diesen Chart.
        positions: Liste von dicts mit keys:
            id, side, size, entry_price, sl, tp, pnl, symbol
        Nur Positionen die zum Chart-Symbol passen werden angezeigt.
        """
        symbol = (self.symbol or "").upper()
        self._open_positions = [
            p for p in positions
            if (p.get("symbol") or "").upper() == symbol
        ] if symbol else list(positions)
        self.update()

    def set_sl_tp_lines(self, sl: float = 0.0, tp: float = 0.0) -> None:
        """
        Setzt SL/TP Preislinien im Chart.
        Wird von TradingPanel aufgerufen wenn SL/TP Felder geändert werden.
        sl=0 / tp=0 bedeutet: Linie ausblenden.
        """
        self._sl_price = sl
        self._tp_price = tp
        self.update()

    def clear_sl_tp_lines(self) -> None:
        """Entfernt beide Linien."""
        self._sl_price = 0.0
        self._tp_price = 0.0
        self.update()

    def sl_tp_hit_test(self, y: float) -> Optional[str]:
        """
        Prüft ob y-Koordinate eine SL/TP Linie trifft.
        Gibt 'sl', 'tp' oder None zurück.
        """
        tol = 6.0   # Pixel-Toleranz
        if self._sl_price > 0:
            sl_y = self._price_to_y(self._sl_price)
            if abs(y - sl_y) <= tol:
                return "sl"
        if self._tp_price > 0:
            tp_y = self._price_to_y(self._tp_price)
            if abs(y - tp_y) <= tol:
                return "tp"
        return None

    def _price_to_y(self, price: float) -> float:
        if self._vis_span == 0:
            return self.height() / 2
        r = self._get_chart_rect()
        return r.top() + (self._vis_high - price) / self._vis_span * r.height()

    def _y_to_price(self, y: float) -> float:
        r = self._get_chart_rect()
        if r.height() == 0:
            return 0.0
        return self._vis_high - (y - r.top()) / r.height() * self._vis_span

    def _time_to_x(self, t: float) -> float:
        if self._vis_last_t == self._vis_first_t:
            return self.width() / 2
        r     = self._get_chart_rect()
        ratio = (t - self._vis_first_t) / (self._vis_last_t - self._vis_first_t)
        return r.left() + ratio * r.width()

    def _x_to_time(self, x: float) -> float:
        r = self._get_chart_rect()
        if r.width() == 0:
            return self._vis_first_t
        return self._vis_first_t + (x - r.left()) / r.width() * (
            self._vis_last_t - self._vis_first_t)

    def _model_pos_from_point(self, pos: QPointF) -> Tuple[float, float]:
        return self._x_to_time(pos.x()), self._y_to_price(pos.y())

    def _invalidate_cache(self) -> None:
        self.cache.invalidate_objects()
        self.update()

    def _invalidate_objects_fully(self) -> None:
        """Objects + Renderer-Cache leeren."""
        self.cache.invalidate_objects()
        if hasattr(self, "_renderer"):
            self._renderer.invalidate_objects_cache()
        self.update()

    # ------------------------------------------------------------------
    # Objekt-Index
    # ------------------------------------------------------------------
    def _invalidate_bbox(self, obj: DrawingObject) -> None:
        obj.bbox_dirty = True
        self._object_index.update_one(obj)

    def _rebuild_object_index(self) -> None:
        self._object_index.rebuild(self.objects)

    def _get_hit_candidates(self, px: float, py: float) -> List[DrawingObject]:
        if not self.objects:
            return []
        if not self.candles or self._vis_span == 0:
            return list(self.objects)
        t        = self._x_to_time(px)
        p        = self._y_to_price(py)
        t_range  = self._vis_last_t - self._vis_first_t
        pix_w    = self.width() or 1
        pix_h    = self.height() or 1
        t_margin = self._handle_hit_radius * (t_range / pix_w) if t_range > 0 else 0.0
        p_margin = self._handle_hit_radius * (self._vis_span / pix_h)
        candidate_ids = set(
            self._object_index.candidates_near(t, p, t_margin, p_margin))
        if not candidate_ids:
            return []
        return [o for o in self.objects if o.id in candidate_ids]

    # ------------------------------------------------------------------
    # Hit-Tests (delegiert an ChartInteraction)
    # ------------------------------------------------------------------
    def _make_edit_handle(self, obj_id: str, role: str, point_index: int):
        return EditHandle(obj_id, role, point_index)

    def _iter_object_handles(self, obj: DrawingObject):
        yield from self._interaction._iter_object_handles(obj)

    def _hit_test(self, pos: QPointF) -> HitResult:
        return self._interaction.hit_test(pos)

    def _hit_test_handles(self, pos: QPointF) -> HitResult:
        return self._interaction.hit_test_handles(pos)

    # ------------------------------------------------------------------
    # Hilfsmethoden
    # ------------------------------------------------------------------
    def set_status_callback(self, cb) -> None:
        self._status_callback = cb

    def _select_candle(self, pos: QPointF) -> None:
        self._interaction._select_candle(pos)

    def _format_price(self, price: float) -> str:
        return self._renderer.format_price(price)

    def _emit_status(self, msg: str) -> None:
        self.status_message.emit(msg)
        _log.debug("status: %s", msg)
        if self.debug_enabled:
            print(f"📢 {msg}")

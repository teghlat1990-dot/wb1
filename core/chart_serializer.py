"""
core/chart_serializer.py
------------------------
Serialisierung, Deserialisierung und Datei-Export/Import für ChartView.

Vorher: ~130 Zeilen direkt in ChartView (to_dict, from_dict, _serialize_obj,
        _restore_state, export_*, import_*)
Jetzt:  Eigene Klasse, ChartView delegiert via self._serializer.

Zugriff auf Chart-State:
    ChartSerializer bekommt eine Referenz auf das ChartView-Objekt (chart).
    Es liest und schreibt direkt auf chart.candles, chart.objects etc.
    Kein State wird hier dupliziert.
"""

from __future__ import annotations

import json
import time
import uuid
import logging
from typing import TYPE_CHECKING

_log = logging.getLogger(__name__)

if TYPE_CHECKING:
    from core.chart_view import ChartView


class ChartSerializer:
    """Verantwortlich für alle Persistenz-Operationen von ChartView."""

    def __init__(self, chart: "ChartView") -> None:
        self._chart = chart

    # ------------------------------------------------------------------
    # Objekt-Serialisierung (intern + für Undo/Redo)
    # ------------------------------------------------------------------

    def serialize_obj(self, obj) -> dict:
        """
        Serialisiert ein DrawingObject in ein JSON-kompatibles Dict.

        'validation' und 'fibo_projections' werden bewusst NICHT serialisiert —
        beides sind View-Hilfsdaten, keine persistente Modell-Wahrheit.
        Sie werden beim nächsten Öffnen/Drag neu berechnet.
        """
        return {
            "id":        obj.id,
            "kind":      obj.kind,
            "points":    list(obj.points),
            "color":     str(obj.color),
            "width":     obj.width,
            "alpha":     obj.alpha,
            "visible":   obj.visible,
            "locked":    obj.locked,
            "parent_id": getattr(obj, "parent_id", None),
            "extra": {
                k: v for k, v in obj.extra.items()
                if k not in ("validation", "fibo_projections")
                and isinstance(v, (str, int, float, bool, list, dict))
            },
        }

    def restore_state(self, state: dict) -> None:
        """
        Stellt Objekte aus einem serialisierten State-Dict wieder her.
        Wird von Undo/Redo aufgerufen.
        """
        from core.chart_view import DrawingObject  # late import vermeidet Zirkel

        chart = self._chart
        chart.objects = [
            DrawingObject(
                id        = d["id"],
                kind      = d["kind"],
                points    = d["points"],
                color     = d["color"],
                width     = d["width"],
                alpha     = d["alpha"],
                visible   = d["visible"],
                locked    = d["locked"],
                extra     = d.get("extra", {}),
                parent_id = d.get("parent_id", None),
            )
            for d in state.get("objects", [])
        ]
        chart._rebuild_object_index()
        chart.cache.invalidate_objects()

    # ------------------------------------------------------------------
    # Chart-State (für Autosave / Multi-Chart-Sessions)
    # ------------------------------------------------------------------

    def to_dict(self) -> dict:
        chart = self._chart
        return {
            "symbol":              chart.symbol,
            "timeframe":           chart.timeframe,
            "visible_first_index": chart.visible_first_index,
            "visible_count":       chart.visible_count,
            "candles": [
                {
                    "timestamp": c.timestamp,
                    "open":      c.open,
                    "high":      c.high,
                    "low":       c.low,
                    "close":     c.close,
                    "volume":    getattr(c, "volume", 0.0),
                }
                for c in chart.candles
            ],
            "objects":   [self.serialize_obj(o) for o in chart.objects],
            "timestamp": time.time(),
            "active_indicators": [
                name for name in ("RSI", "Volume", "SMA20", "EMA20", "BB")
                if chart.indicator_manager.is_active(name)
            ],
        }

    def from_dict(self, data: dict) -> None:
        """Lädt Chart-State aus einem Dict (z.B. aus Autosave oder Projekt-JSON)."""
        if not isinstance(data, dict):
            return

        from core.chart_view import Candle, DrawingObject  # late import

        chart = self._chart
        # Version-Check — zukünftige Migrationen hier eintragen
        version = data.get("version")
        if version is not None and version > 1:
            _log.warning("ChartSerializer: Unbekannte Version %s, lade trotzdem", version)

        chart.symbol    = data.get("symbol", "EURUSD")
        chart.timeframe = data.get("timeframe", "H1")

        chart.candles     = []
        chart._candles_ts = []
        for cd in data.get("candles", []):
            if isinstance(cd, dict):
                c = Candle(
                    cd["timestamp"], cd["open"],
                    cd["high"], cd["low"], cd["close"],
                    cd.get("volume", 0.0),
                )
                chart.candles.append(c)
                chart._candles_ts.append(c.timestamp)

        chart.objects = []
        for od in data.get("objects", []):
            if isinstance(od, dict):
                chart.objects.append(DrawingObject(
                    id        = od.get("id", str(uuid.uuid4())),
                    kind      = od.get("kind", "line"),
                    points    = od.get("points", []),
                    color     = od.get("color", "#FFFFFF"),
                    width     = od.get("width", 1.0),
                    alpha     = od.get("alpha", 255),
                    visible   = od.get("visible", True),
                    locked    = od.get("locked", False),
                    extra     = od.get("extra", {}),
                    parent_id = od.get("parent_id", None),
                ))

        # Gespeicherte View-Parameter wiederherstellen, dann einmal aktualisieren
        saved_vfi = data.get("visible_first_index")
        saved_vc  = data.get("visible_count")
        if saved_vfi is not None and chart.candles:
            chart.visible_first_index = max(0, min(saved_vfi, len(chart.candles) - 1))
        if saved_vc is not None and chart.candles:
            chart.visible_count = max(10, min(saved_vc, len(chart.candles)))
        chart._update_view_state()

        chart._rebuild_object_index()

        # Indikatoren wiederherstellen
        for name in data.get("active_indicators", []):
            if not chart.indicator_manager.is_active(name):
                chart.indicator_manager.toggle_indicator(name)
        if chart.candles:
            chart.indicator_manager.calculate_all(chart.candles)

        chart.update()

    # ------------------------------------------------------------------
    # Datei-Export
    # ------------------------------------------------------------------

    def export_chart_as_image(self, path: str, fmt: str = "PNG") -> bool:
        chart = self._chart
        try:
            ok = chart.grab().save(path, fmt)
            if ok:
                chart._emit_status(f"✅ Gespeichert: {path}")
            return ok
        except Exception as e:
            chart._emit_status(f"❌ Export fehlgeschlagen: {e}")
            return False

    def export_project_data(self, path: str) -> bool:
        chart = self._chart
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"version": 1, "charts": [self.to_dict()]}, f, indent=2)
            chart._emit_status(f"✅ Projekt gespeichert: {path}")
            return True
        except Exception as e:
            chart._emit_status(f"❌ Export fehlgeschlagen: {e}")
            return False

    def export_candles_as_csv(self, path: str) -> bool:
        chart = self._chart
        try:
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write("timestamp,open,high,low,close,volume\n")
                for c in chart.candles:
                    f.write(
                        f"{c.timestamp},{c.open},{c.high},"
                        f"{c.low},{c.close},{getattr(c, 'volume', 0.0)}\n"
                    )
            chart._emit_status(f"✅ CSV gespeichert: {path}")
            return True
        except Exception as e:
            chart._emit_status(f"❌ CSV-Export fehlgeschlagen: {e}")
            return False

    def import_project_data(self, path: str) -> bool:
        chart = self._chart
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            charts = data.get("charts", [data])
            if charts:
                self.from_dict(charts[0])
            chart._emit_status(f"✅ Projekt geladen: {path}")
            return True
        except Exception as e:
            chart._emit_status(f"❌ Import fehlgeschlagen: {e}")
            return False

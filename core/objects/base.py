"""
core/objects/base.py
--------------------
Basis-Datenklassen für alle Zeichenobjekte in WaveBasis Pro.
"""

from dataclasses import dataclass, field
from typing import List, Tuple, Dict, Any, Optional
from enum import Enum


class InteractionState(Enum):
    """Interaktions-Zustände der Maus im Chart."""
    IDLE        = 0
    MOVE_OBJECT = 1
    DRAG_HANDLE = 2
    DRAGGING    = 3   # generischer Drag (Panning etc.)
    PANNING     = 4
    DRAWING     = 5


@dataclass
class DrawingObject:
    """
    Ein Zeichenobjekt auf dem Chart (Linie, Kanal, Fibonacci, Elliott-Welle …).

    Persistente Felder (werden serialisiert):
        id, kind, points, color, width, alpha, visible, locked, extra

    Transiente Render-Cache-Felder (werden NICHT serialisiert):
        bbox_model  – (t_min, p_min, t_max, p_max) in Modell-Koordinaten
        bbox_dirty  – True wenn bbox neu berechnet werden muss
    """
    id:      str
    kind:    str
    points:  List[Tuple[float, float]]
    color:   str            = "#FFFFFF"
    width:   float          = 1.5
    alpha:   int            = 255
    visible: bool           = True
    locked:  bool           = False
    extra:   Dict[str, Any] = field(default_factory=dict)

    # Hierarchie — parent_id verweist auf übergeordnete Welle (optional)
    # Wird gesetzt wenn User eine Subwelle innerhalb einer Hauptwelle zeichnet.
    # Serialisiert → bleibt beim Speichern/Laden erhalten.
    parent_id: Optional[str] = field(default=None)

    # Render-Cache
    bbox_model: Optional[Tuple[float, float, float, float]] = field(
        default=None, repr=False, compare=False
    )
    bbox_dirty: bool = field(default=True, repr=False, compare=False)

    # ------------------------------------------------------------------
    # Convenience-Property für den Elliott-Grad.
    # Physisch gespeichert in extra["degree"] — kein neues dataclass-Feld,
    # damit der Serializer unverändert bleibt.
    # ------------------------------------------------------------------
    @property
    def degree(self) -> str:
        """Gibt den Elliott-Grad zurück (default: 'minor')."""
        return (self.extra or {}).get("degree", "minor")

    @degree.setter
    def degree(self, value: str) -> None:
        """Setzt den Elliott-Grad in extra['degree']."""
        if self.extra is None:
            self.extra = {}
        self.extra["degree"] = value


@dataclass
class EditHandle:
    """Interaktiver Griff zum Bearbeiten eines DrawingObject."""
    obj_id:      str
    role:        str   # z.B. 'point_0', 'channel_offset'
    point_index: int   # >= 0 für Punkte, -1 für Spezialgriffe


@dataclass
class Candle:
    """Eine einzelne OHLCV-Kerze."""
    timestamp: float
    open:      float
    high:      float
    low:       float
    close:     float
    volume:    float = 0.0

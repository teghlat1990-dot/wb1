"""
core/chart_types.py
-------------------
Gemeinsame Datenklassen für ChartView und ChartInteraction.
Ausgelagert um zirkuläre Importe zwischen chart_view.py und
chart_interaction.py zu vermeiden.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from PyQt6.QtCore import QPointF


# ---------------------------------------------------------------------------
# HitResult — Ergebnis eines Hit-Tests auf Chart-Objekte
# ---------------------------------------------------------------------------

@dataclass
class HitResult:
    """Beschreibt, was an einer bestimmten Position getroffen wurde.

    Attribute:
        obj:          Das getroffene Wave-/Drawing-Objekt (None = nichts).
        hit_type:     Art des Treffers: "none" | "body" | "handle" | "label"
        point_index:  Index des getroffenen Handle-Punktes (-1 wenn kein Handle).
        handle_role:  Semantische Rolle des Handles (z.B. "channel_l2_start").
        distance:     Quadratischer Abstand zum Treffer (für Best-Match-Selektion).
    """
    obj:          Any   = None
    hit_type:     str   = "none"        # "none" | "body" | "handle" | "label"
    point_index:  int   = -1
    handle_role:  str   = ""
    distance:     float = float("inf")

    @property
    def hit(self) -> bool:
        return self.obj is not None and self.hit_type != "none"

    @property
    def is_handle(self) -> bool:
        return self.hit_type == "handle"

    @property
    def is_body(self) -> bool:
        return self.hit_type == "body"


# ---------------------------------------------------------------------------
# DragContext — Zustand während eines aktiven Drag-Vorgangs
# ---------------------------------------------------------------------------

@dataclass
class DragContext:
    """Hält den gesamten Zustand eines laufenden Drag-Vorgangs.

    Attribute:
        obj:                   Das gezogene Objekt.
        mode:                  "point" | "object" | "channel_offset"
        point_index:           Index des gezogenen Handle-Punktes (-1 bei mode=="object").
        handle_role:           Semantische Rolle des Handles.
        start_mouse:           Mausposition zu Beginn (Chart-Koordinaten: time, price).
        start_mouse_screen:    Mausposition in Screen-Koordinaten (px).
        start_points:          Tiefe Kopie der Originalpunkte [(time, price), ...].
        start_channel_offset:  Ursprünglicher channel_offset_price (nur channel_offset).
        start_t_end:           Ursprünglicher t_end-Wert für fibo_price/fibo_time (Object-Drag).
    """
    obj:                  Any     = None
    mode:                 str     = "object"   # "point" | "object" | "channel_offset"
    point_index:          int     = -1
    handle_role:          str     = ""
    start_mouse:          QPointF = field(default_factory=QPointF)
    start_mouse_screen:   QPointF = field(default_factory=QPointF)
    start_points:         list    = field(default_factory=list)
    start_channel_offset: float   = 0.0
    start_t_end:          float   = 0.0
    moved:                bool    = False

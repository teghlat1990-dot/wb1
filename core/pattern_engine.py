"""
core/pattern_engine.py — Automatische Muster-Erkennung für WaveBasis Pro

DESIGN-REGEL:
  ✓  Nur reine Candle-Daten als Eingabe
  ✓  Kein PyQt, kein Zeichnen, keine UI-Logik
  ✓  Gibt PatternResult-Objekte zurück
  ✗  Keine DrawingObject-Erzeugung (das macht ChartView)
  ✗  Keine Netzwerk-Verbindungen

Was erkannt wird:
  Klassische Muster:
    - Head & Shoulders / Inverse H&S
    - Double Top / Double Bottom
    - Triple Top / Triple Bottom
    - Ascending / Descending / Symmetrical Triangle
    - Bull/Bear Flag
    - Rising/Falling Wedge

  Elliott-Wellen-Muster (Swing-basiert):
    - Impulswelle 1-2-3-4-5 (Kandidaten)
    - ABC-Korrektur (Kandidaten)

  Kerzen-Muster (einzelne/mehrere Kerzen):
    - Doji, Hammer, Shooting Star
    - Engulfing (Bullish/Bearish)
    - Morning/Evening Star

Aufgerufen von:
    PatternAnalyticsWidget.refresh()
    ChartView._complete_tool_object() (optional, für Auto-Vorschläge)
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import List, Optional, Tuple


# ---------------------------------------------------------------------------
# Datenklassen
# ---------------------------------------------------------------------------

@dataclass
class PatternResult:
    """Ein erkanntes Muster."""
    kind:        str           # z.B. "head_shoulders", "double_top", "doji"
    label:       str           # Anzeigename, z.B. "Head & Shoulders"
    confidence:  float         # 0.0–1.0
    direction:   str           # "bullish" | "bearish" | "neutral"
    start_idx:   int           # erster Candle-Index
    end_idx:     int           # letzter Candle-Index
    key_prices:  List[float]   = field(default_factory=list)   # wichtige Preise (Neckline etc.)
    description: str           = ""
    target:      Optional[float] = None   # Kursziel
    stop:        Optional[float] = None   # Stop-Loss-Niveau

    @property
    def emoji(self) -> str:
        if self.direction == "bullish":  return "🟢"
        if self.direction == "bearish":  return "🔴"
        return "⚪"

    @property
    def confidence_pct(self) -> str:
        return f"{self.confidence * 100:.0f}%"


# ---------------------------------------------------------------------------
# Hilfsfunktionen
# ---------------------------------------------------------------------------

def _highs(candles, start: int, end: int) -> List[float]:
    return [c.high for c in candles[start:end+1]]

def _lows(candles, start: int, end: int) -> List[float]:
    return [c.low for c in candles[start:end+1]]

def _closes(candles, start: int, end: int) -> List[float]:
    return [c.close for c in candles[start:end+1]]

def _is_local_high(candles, i: int, window: int = 3) -> bool:
    """True wenn candles[i] ein lokales Hoch ist."""
    if i < window or i >= len(candles) - window:
        return False
    h = candles[i].high
    return all(candles[i-j].high <= h for j in range(1, window+1)) and \
           all(candles[i+j].high <= h for j in range(1, window+1))

def _is_local_low(candles, i: int, window: int = 3) -> bool:
    """True wenn candles[i] ein lokales Tief ist."""
    if i < window or i >= len(candles) - window:
        return False
    l = candles[i].low
    return all(candles[i-j].low >= l for j in range(1, window+1)) and \
           all(candles[i+j].low >= l for j in range(1, window+1))

def _find_swings(candles, window: int = 3) -> Tuple[List[int], List[int]]:
    """Gibt Indizes der lokalen Hochs und Tiefs zurück."""
    highs = [i for i in range(len(candles)) if _is_local_high(candles, i, window)]
    lows  = [i for i in range(len(candles)) if _is_local_low(candles, i, window)]
    return highs, lows

def _body_size(c) -> float:
    return abs(c.close - c.open)

def _candle_range(c) -> float:
    return c.high - c.low

def _is_bullish(c) -> bool:
    return c.close > c.open

def _is_bearish(c) -> bool:
    return c.close < c.open

def _avg_range(candles, n: int = 14) -> float:
    if not candles:
        return 1.0
    subset = candles[-n:]
    return sum(c.high - c.low for c in subset) / len(subset) or 1.0

def _tol(price: float, pct: float = 0.03) -> float:
    """Toleranz in Preis-Einheiten (Standard: 3%)."""
    return price * pct


# ---------------------------------------------------------------------------
# Pattern Engine
# ---------------------------------------------------------------------------

class PatternEngine:
    """
    Erkennt klassische Chart-Muster, Elliott-Wellen-Kandidaten
    und Kerzen-Muster in einer Candle-Liste.
    """

    def __init__(self, swing_window: int = 3,
                 min_confidence: float = 0.50):
        self.swing_window   = swing_window
        self.min_confidence = min_confidence

    # ------------------------------------------------------------------
    # Haupt-Eintrittspunkt
    # ------------------------------------------------------------------
    def analyze(self, candles: list,
                max_lookback: int = 300) -> List[PatternResult]:
        """
        Analysiert die letzten max_lookback Candles.
        Gibt alle gefundenen Muster zurück, sortiert nach Konfidenz.
        """
        if len(candles) < 10:
            return []

        # Auf max_lookback begrenzen
        subset    = candles[-max_lookback:]
        offset    = max(0, len(candles) - max_lookback)

        results: List[PatternResult] = []

        # 1. Kerzen-Muster (letzte 10 Kerzen)
        results.extend(self._scan_candle_patterns(subset[-20:],
                                                   offset + len(subset) - 20))

        # 2. Klassische Muster (Swing-basiert)
        swing_h, swing_l = _find_swings(subset, self.swing_window)
        results.extend(self._scan_head_shoulders(subset, swing_h, offset))
        results.extend(self._scan_double_top_bottom(subset, swing_h, swing_l, offset))
        results.extend(self._scan_triple_top_bottom(subset, swing_h, swing_l, offset))
        results.extend(self._scan_triangle(subset, swing_h, swing_l, offset))
        results.extend(self._scan_flag(subset, swing_h, swing_l, offset))
        results.extend(self._scan_wedge(subset, swing_h, swing_l, offset))

        # 3. Elliott-Wellen-Kandidaten
        results.extend(self._scan_ew_impulse(subset, swing_h, swing_l, offset))
        results.extend(self._scan_ew_abc(subset, swing_h, swing_l, offset))

        # Filtern + sortieren
        results = [r for r in results if r.confidence >= self.min_confidence]
        results.sort(key=lambda r: r.confidence, reverse=True)
        return results

    # ------------------------------------------------------------------
    # 1. KERZEN-MUSTER
    # ------------------------------------------------------------------
    def _scan_candle_patterns(self, candles: list,
                               offset: int) -> List[PatternResult]:
        results = []
        avg_r   = _avg_range(candles)
        n       = len(candles)

        for i in range(n):
            c = candles[i]
            rng  = _candle_range(c)
            body = _body_size(c)
            if rng < 1e-10:
                continue

            # Doji
            if body / rng < 0.1:
                results.append(PatternResult(
                    kind="doji", label="Doji",
                    confidence=0.65, direction="neutral",
                    start_idx=offset+i, end_idx=offset+i,
                    key_prices=[c.close],
                    description="Unentschlossenheit — mögliche Trendwende."))

            # Hammer (unten langer Docht, kleiner Körper oben)
            elif (i > 5 and
                  (c.open - c.low) > body * 2 and
                  (c.high - max(c.open, c.close)) < body * 0.5):
                # Nur nach Abwärtstrend
                prev_closes = [candles[j].close for j in range(max(0,i-5), i)]
                if prev_closes and prev_closes[-1] < prev_closes[0]:
                    results.append(PatternResult(
                        kind="hammer", label="Hammer",
                        confidence=0.70, direction="bullish",
                        start_idx=offset+i, end_idx=offset+i,
                        key_prices=[c.low, c.close],
                        description="Bullisches Umkehrsignal nach Abwärtstrend."))

            # Shooting Star (oben langer Docht, kleiner Körper unten)
            elif (i > 5 and
                  (c.high - max(c.open, c.close)) > body * 2 and
                  (min(c.open, c.close) - c.low) < body * 0.5):
                prev_closes = [candles[j].close for j in range(max(0,i-5), i)]
                if prev_closes and prev_closes[-1] > prev_closes[0]:
                    results.append(PatternResult(
                        kind="shooting_star", label="Shooting Star",
                        confidence=0.70, direction="bearish",
                        start_idx=offset+i, end_idx=offset+i,
                        key_prices=[c.high, c.close],
                        description="Bärisches Umkehrsignal nach Aufwärtstrend."))

            # Engulfing
            if i > 0:
                prev = candles[i-1]
                prev_body = _body_size(prev)
                # Bullish Engulfing
                if (_is_bearish(prev) and _is_bullish(c) and
                        body > prev_body * 1.1 and
                        c.open < prev.close and c.close > prev.open):
                    results.append(PatternResult(
                        kind="bullish_engulfing", label="Bullish Engulfing",
                        confidence=0.75, direction="bullish",
                        start_idx=offset+i-1, end_idx=offset+i,
                        key_prices=[prev.open, c.close],
                        description="Starkes bullisches Umkehrsignal."))
                # Bearish Engulfing
                elif (_is_bullish(prev) and _is_bearish(c) and
                        body > prev_body * 1.1 and
                        c.open > prev.close and c.close < prev.open):
                    results.append(PatternResult(
                        kind="bearish_engulfing", label="Bearish Engulfing",
                        confidence=0.75, direction="bearish",
                        start_idx=offset+i-1, end_idx=offset+i,
                        key_prices=[prev.open, c.close],
                        description="Starkes bärisches Umkehrsignal."))

            # Morning Star (3-Kerzen)
            if i >= 2:
                c0, c1, c2 = candles[i-2], candles[i-1], candles[i]
                if (_is_bearish(c0) and _body_size(c1) < _body_size(c0) * 0.3
                        and _is_bullish(c2)
                        and c2.close > (c0.open + c0.close) / 2):
                    results.append(PatternResult(
                        kind="morning_star", label="Morning Star",
                        confidence=0.78, direction="bullish",
                        start_idx=offset+i-2, end_idx=offset+i,
                        key_prices=[c1.low, c2.close],
                        description="Dreikantige bullische Umkehrformation."))

                # Evening Star
                if (_is_bullish(c0) and _body_size(c1) < _body_size(c0) * 0.3
                        and _is_bearish(c2)
                        and c2.close < (c0.open + c0.close) / 2):
                    results.append(PatternResult(
                        kind="evening_star", label="Evening Star",
                        confidence=0.78, direction="bearish",
                        start_idx=offset+i-2, end_idx=offset+i,
                        key_prices=[c1.high, c2.close],
                        description="Dreikantige bärische Umkehrformation."))

        return results

    # ------------------------------------------------------------------
    # 2. HEAD & SHOULDERS
    # ------------------------------------------------------------------
    def _scan_head_shoulders(self, candles, swing_highs: List[int],
                              offset: int) -> List[PatternResult]:
        results = []
        if len(swing_highs) < 3:
            return results

        for i in range(len(swing_highs) - 2):
            li, hi, ri = swing_highs[i], swing_highs[i+1], swing_highs[i+2]
            lh = candles[li].high
            hh = candles[hi].high  # Head
            rh = candles[ri].high

            # Head muss höher als beide Schultern sein
            if not (hh > lh and hh > rh):
                continue

            # Schultern ähnlich hoch (±5%)
            if abs(lh - rh) > _tol((lh + rh) / 2, 0.05):
                continue

            # Neckline: Tiefs zwischen den Schwüngen
            left_low  = min(c.low for c in candles[li:hi+1])
            right_low = min(c.low for c in candles[hi:ri+1])
            neckline  = (left_low + right_low) / 2

            height     = hh - neckline
            symmetry   = 1 - abs(lh - rh) / max(lh, rh, 1e-10)
            confidence = min(0.95, 0.60 + symmetry * 0.3)

            target = neckline - height
            stop   = hh * 1.01

            results.append(PatternResult(
                kind="head_shoulders", label="Head & Shoulders",
                confidence=confidence, direction="bearish",
                start_idx=offset+li, end_idx=offset+ri,
                key_prices=[lh, hh, rh, neckline],
                description=(f"Kopf bei {hh:.5f}, Neckline bei {neckline:.5f}. "
                             f"Ziel: {target:.5f}"),
                target=target, stop=stop))

        # Inverse H&S (Tiefs statt Hochs)
        swing_lows = [i for i in range(len(candles)) if _is_local_low(candles, i, self.swing_window)]
        for i in range(len(swing_lows) - 2):
            li, hi, ri = swing_lows[i], swing_lows[i+1], swing_lows[i+2]
            ll = candles[li].low
            hl = candles[hi].low   # Head (tiefstes Tief)
            rl = candles[ri].low

            if not (hl < ll and hl < rl):
                continue
            if abs(ll - rl) > _tol((ll + rl) / 2, 0.05):
                continue

            left_high  = max(c.high for c in candles[li:hi+1])
            right_high = max(c.high for c in candles[hi:ri+1])
            neckline   = (left_high + right_high) / 2
            height     = neckline - hl
            symmetry   = 1 - abs(ll - rl) / max(abs(ll), abs(rl), 1e-10)
            confidence = min(0.95, 0.60 + symmetry * 0.3)
            target     = neckline + height
            stop       = hl * 0.99

            results.append(PatternResult(
                kind="inv_head_shoulders", label="Inverse Head & Shoulders",
                confidence=confidence, direction="bullish",
                start_idx=offset+li, end_idx=offset+ri,
                key_prices=[ll, hl, rl, neckline],
                description=(f"Kopf bei {hl:.5f}, Neckline bei {neckline:.5f}. "
                             f"Ziel: {target:.5f}"),
                target=target, stop=stop))

        return results

    # ------------------------------------------------------------------
    # 3. DOUBLE TOP / DOUBLE BOTTOM
    # ------------------------------------------------------------------
    def _scan_double_top_bottom(self, candles, swing_highs, swing_lows,
                                 offset: int) -> List[PatternResult]:
        results = []

        # Double Top
        for i in range(len(swing_highs) - 1):
            a, b = swing_highs[i], swing_highs[i+1]
            ha, hb = candles[a].high, candles[b].high
            if abs(ha - hb) > _tol((ha + hb) / 2, 0.03):
                continue
            # Mindestabstand: 5 Candles
            if b - a < 5:
                continue
            valley = min(c.low for c in candles[a:b+1])
            height = ((ha + hb) / 2) - valley
            target = valley - height
            confidence = 0.72 - abs(ha - hb) / max(ha, 1e-10) * 5
            results.append(PatternResult(
                kind="double_top", label="Double Top",
                confidence=min(0.92, confidence), direction="bearish",
                start_idx=offset+a, end_idx=offset+b,
                key_prices=[ha, hb, valley],
                description=f"Doppeltes Hoch bei ~{(ha+hb)/2:.5f}. Ziel: {target:.5f}",
                target=target, stop=(max(ha, hb) * 1.005)))

        # Double Bottom
        for i in range(len(swing_lows) - 1):
            a, b = swing_lows[i], swing_lows[i+1]
            la, lb = candles[a].low, candles[b].low
            if abs(la - lb) > _tol((la + lb) / 2, 0.03):
                continue
            if b - a < 5:
                continue
            peak = max(c.high for c in candles[a:b+1])
            height = peak - (la + lb) / 2
            target = peak + height
            confidence = 0.72 - abs(la - lb) / max(abs(la), 1e-10) * 5
            results.append(PatternResult(
                kind="double_bottom", label="Double Bottom",
                confidence=min(0.92, confidence), direction="bullish",
                start_idx=offset+a, end_idx=offset+b,
                key_prices=[la, lb, peak],
                description=f"Doppeltes Tief bei ~{(la+lb)/2:.5f}. Ziel: {target:.5f}",
                target=target, stop=(min(la, lb) * 0.995)))

        return results

    # ------------------------------------------------------------------
    # 4. TRIPLE TOP / TRIPLE BOTTOM
    # ------------------------------------------------------------------
    def _scan_triple_top_bottom(self, candles, swing_highs, swing_lows,
                                 offset: int) -> List[PatternResult]:
        results = []

        # Triple Top
        for i in range(len(swing_highs) - 2):
            a, b, c_ = swing_highs[i], swing_highs[i+1], swing_highs[i+2]
            ha, hb, hc = candles[a].high, candles[b].high, candles[c_].high
            avg_h = (ha + hb + hc) / 3
            if max(abs(ha-avg_h), abs(hb-avg_h), abs(hc-avg_h)) > _tol(avg_h, 0.03):
                continue
            valley = min(c.low for c in candles[a:c_+1])
            target = valley - (avg_h - valley)
            results.append(PatternResult(
                kind="triple_top", label="Triple Top",
                confidence=0.80, direction="bearish",
                start_idx=offset+a, end_idx=offset+c_,
                key_prices=[ha, hb, hc, valley],
                description=f"Dreifaches Hoch bei ~{avg_h:.5f}. Ziel: {target:.5f}",
                target=target, stop=avg_h * 1.005))

        # Triple Bottom
        for i in range(len(swing_lows) - 2):
            a, b, c_ = swing_lows[i], swing_lows[i+1], swing_lows[i+2]
            la, lb, lc = candles[a].low, candles[b].low, candles[c_].low
            avg_l = (la + lb + lc) / 3
            if max(abs(la-avg_l), abs(lb-avg_l), abs(lc-avg_l)) > _tol(avg_l, 0.03):
                continue
            peak = max(c.high for c in candles[a:c_+1])
            target = peak + (peak - avg_l)
            results.append(PatternResult(
                kind="triple_bottom", label="Triple Bottom",
                confidence=0.80, direction="bullish",
                start_idx=offset+a, end_idx=offset+c_,
                key_prices=[la, lb, lc, peak],
                description=f"Dreifaches Tief bei ~{avg_l:.5f}. Ziel: {target:.5f}",
                target=target, stop=avg_l * 0.995))

        return results

    # ------------------------------------------------------------------
    # 5. DREIECK
    # ------------------------------------------------------------------
    def _scan_triangle(self, candles, swing_highs, swing_lows,
                        offset: int) -> List[PatternResult]:
        results = []
        if len(swing_highs) < 2 or len(swing_lows) < 2:
            return results

        # Letzte 4 Swing-Hochs/-Tiefs
        rh = swing_highs[-4:] if len(swing_highs) >= 4 else swing_highs
        rl = swing_lows[-4:]  if len(swing_lows)  >= 4 else swing_lows

        if len(rh) >= 2 and len(rl) >= 2:
            h_slope = (candles[rh[-1]].high - candles[rh[0]].high) / max(rh[-1] - rh[0], 1)
            l_slope = (candles[rl[-1]].low  - candles[rl[0]].low)  / max(rl[-1] - rl[0], 1)

            avg_price = (candles[rh[-1]].high + candles[rl[-1]].low) / 2
            scale = max(avg_price * 0.0001, 1e-8)

            # Symmetrisches Dreieck: Hochs fallen, Tiefs steigen
            if h_slope < -scale and l_slope > scale:
                conf = min(0.85, 0.65 + len(rh) * 0.05)
                height = candles[rh[0]].high - candles[rl[0]].low
                results.append(PatternResult(
                    kind="sym_triangle", label="Symmetrisches Dreieck",
                    confidence=conf, direction="neutral",
                    start_idx=offset+min(rh[0], rl[0]),
                    end_idx=offset+max(rh[-1], rl[-1]),
                    key_prices=[candles[rh[0]].high, candles[rl[0]].low],
                    description="Konsolidierung — Ausbruch in beide Richtungen möglich.",
                    target=candles[rh[-1]].high + height))

            # Aufsteigendes Dreieck: flache Hochs, steigende Tiefs
            elif abs(h_slope) < scale * 2 and l_slope > scale:
                results.append(PatternResult(
                    kind="asc_triangle", label="Aufsteigendes Dreieck",
                    confidence=0.75, direction="bullish",
                    start_idx=offset+min(rh[0], rl[0]),
                    end_idx=offset+max(rh[-1], rl[-1]),
                    key_prices=[candles[rh[-1]].high],
                    description="Bullische Fortsetzungsformation — Ausbruch nach oben wahrscheinlich.",
                    target=candles[rh[-1]].high + (candles[rh[0]].high - candles[rl[0]].low)))

            # Absteigendes Dreieck: fallende Hochs, flache Tiefs
            elif h_slope < -scale and abs(l_slope) < scale * 2:
                results.append(PatternResult(
                    kind="desc_triangle", label="Absteigendes Dreieck",
                    confidence=0.75, direction="bearish",
                    start_idx=offset+min(rh[0], rl[0]),
                    end_idx=offset+max(rh[-1], rl[-1]),
                    key_prices=[candles[rl[-1]].low],
                    description="Bärische Fortsetzungsformation — Ausbruch nach unten wahrscheinlich.",
                    target=candles[rl[-1]].low - (candles[rh[0]].high - candles[rl[0]].low)))

        return results

    # ------------------------------------------------------------------
    # 6. FLAG (Bullish / Bearish)
    # ------------------------------------------------------------------
    def _scan_flag(self, candles, swing_highs, swing_lows,
                   offset: int) -> List[PatternResult]:
        results = []
        n = len(candles)
        if n < 15:
            return results

        avg_r = _avg_range(candles)

        # Letzten 30 Candles auf Flag-Muster prüfen
        for pole_end in range(10, min(n, 30)):
            # Flaggenmast: starker Anstieg/Abfall in 5–10 Candles
            for pole_len in range(5, 12):
                pole_start = pole_end - pole_len
                if pole_start < 0:
                    continue

                pole_move = candles[pole_end].close - candles[pole_start].close
                pole_size = abs(pole_move)

                # Mast muss signifikant sein (>5× ATR)
                if pole_size < avg_r * 5:
                    continue

                # Flag: Konsolidierung nach dem Mast (flacher Kanal)
                flag_end = min(n - 1, pole_end + 15)
                flag_candles = candles[pole_end:flag_end+1]
                if len(flag_candles) < 5:
                    continue

                flag_high  = max(c.high for c in flag_candles)
                flag_low   = min(c.low  for c in flag_candles)
                flag_range = flag_high - flag_low

                # Flag-Kanal kleiner als 50% des Mastes
                if flag_range > pole_size * 0.5:
                    continue

                if pole_move > 0:  # Bull Flag
                    target = flag_high + pole_size
                    results.append(PatternResult(
                        kind="bull_flag", label="Bull Flag",
                        confidence=0.73, direction="bullish",
                        start_idx=offset+pole_start, end_idx=offset+flag_end,
                        key_prices=[candles[pole_start].close,
                                    candles[pole_end].close, flag_high],
                        description=f"Bullisher Mast + Konsolidierung. Ziel: {target:.5f}",
                        target=target,
                        stop=flag_low * 0.998))
                else:  # Bear Flag
                    target = flag_low - pole_size
                    results.append(PatternResult(
                        kind="bear_flag", label="Bear Flag",
                        confidence=0.73, direction="bearish",
                        start_idx=offset+pole_start, end_idx=offset+flag_end,
                        key_prices=[candles[pole_start].close,
                                    candles[pole_end].close, flag_low],
                        description=f"Bärisher Mast + Konsolidierung. Ziel: {target:.5f}",
                        target=target,
                        stop=flag_high * 1.002))
                break

        return results

    # ------------------------------------------------------------------
    # 7. WEDGE (Rising / Falling)
    # ------------------------------------------------------------------
    def _scan_wedge(self, candles, swing_highs, swing_lows,
                    offset: int) -> List[PatternResult]:
        results = []
        if len(swing_highs) < 2 or len(swing_lows) < 2:
            return results

        rh = swing_highs[-4:] if len(swing_highs) >= 4 else swing_highs
        rl = swing_lows[-4:]  if len(swing_lows)  >= 4 else swing_lows

        if len(rh) < 2 or len(rl) < 2:
            return results

        h_slope = (candles[rh[-1]].high - candles[rh[0]].high) / max(rh[-1] - rh[0], 1)
        l_slope = (candles[rl[-1]].low  - candles[rl[0]].low)  / max(rl[-1] - rl[0], 1)

        # Rising Wedge: beide Linien steigen, aber Hochs steigen langsamer als Tiefs
        if h_slope > 0 and l_slope > 0 and l_slope > h_slope * 1.2:
            results.append(PatternResult(
                kind="rising_wedge", label="Rising Wedge",
                confidence=0.72, direction="bearish",
                start_idx=offset+min(rh[0], rl[0]),
                end_idx=offset+max(rh[-1], rl[-1]),
                key_prices=[candles[rh[-1]].high, candles[rl[-1]].low],
                description="Steigende Keile enden häufig mit einem bärischen Ausbruch.",
                target=candles[rl[0]].low))

        # Falling Wedge: beide Linien fallen, Tiefs fallen schneller
        elif h_slope < 0 and l_slope < 0 and l_slope < h_slope * 1.2:
            results.append(PatternResult(
                kind="falling_wedge", label="Falling Wedge",
                confidence=0.72, direction="bullish",
                start_idx=offset+min(rh[0], rl[0]),
                end_idx=offset+max(rh[-1], rl[-1]),
                key_prices=[candles[rh[-1]].high, candles[rl[-1]].low],
                description="Fallende Keile enden häufig mit einem bullischen Ausbruch.",
                target=candles[rh[0]].high))

        return results

    # ------------------------------------------------------------------
    # 8. ELLIOTT-WELLEN-KANDIDATEN
    # ------------------------------------------------------------------
    def _scan_ew_impulse(self, candles, swing_highs, swing_lows,
                          offset: int) -> List[PatternResult]:
        """Sucht 5-Wellen-Impulskandidaten in den letzten Swings."""
        results = []

        # Abwechselnd: Tief-Hoch-Tief-Hoch-Tief-Hoch (Aufwärtsimpuls)
        # Wir brauchen min. 3 Hochs und 3 Tiefs
        if len(swing_highs) < 3 or len(swing_lows) < 3:
            return results

        # Aufwärtsimpuls: beginnt mit lokalem Tief
        for li in range(len(swing_lows) - 2):
            for hi in range(len(swing_highs)):
                # p0 = swing_low[li], p1 = erstes Hoch danach
                p0_idx = swing_lows[li]
                # Finde nächstes Hoch nach p0
                h1_list = [h for h in swing_highs if h > p0_idx]
                if not h1_list:
                    continue
                p1_idx = h1_list[0]
                # p2 = nächstes Tief nach p1
                l2_list = [l for l in swing_lows if l > p1_idx]
                if not l2_list:
                    continue
                p2_idx = l2_list[0]
                # p3 = nächstes Hoch nach p2
                h3_list = [h for h in swing_highs if h > p2_idx]
                if not h3_list:
                    continue
                p3_idx = h3_list[0]
                # p4 = nächstes Tief nach p3
                l4_list = [l for l in swing_lows if l > p3_idx]
                if not l4_list:
                    continue
                p4_idx = l4_list[0]
                # p5 = nächstes Hoch nach p4
                h5_list = [h for h in swing_highs if h > p4_idx]
                if not h5_list:
                    continue
                p5_idx = h5_list[0]

                p = [candles[p0_idx], candles[p1_idx], candles[p2_idx],
                     candles[p3_idx], candles[p4_idx], candles[p5_idx]]
                pts = [(0, p[0].low), (1, p[1].high), (2, p[2].low),
                       (3, p[3].high), (4, p[4].low), (5, p[5].high)]

                # Schnelle Plausibilitätsprüfung
                l1 = pts[1][1] - pts[0][1]
                l3 = pts[3][1] - pts[2][1]
                l5 = pts[5][1] - pts[4][1]

                if l3 <= 0 or l1 <= 0 or l5 <= 0:
                    continue
                # W3 nicht die kürzeste
                if l3 < l1 and l3 < l5:
                    continue
                # W2 nicht unter Start
                if p[2].low <= p[0].low:
                    continue
                # W4 keine Überlappung mit W1
                if p[4].low <= p[1].high:
                    continue

                # Konfidenz aus Fibonacci-Verhältnissen
                conf = 0.60
                if abs(l3 / l1 - 1.618) < 0.2:
                    conf += 0.10
                if abs(l5 / l1 - 1.0) < 0.15:
                    conf += 0.08

                results.append(PatternResult(
                    kind="ew_impulse_candidate",
                    label="EW Impulswelle (Kandidat)",
                    confidence=min(0.88, conf),
                    direction="bullish",
                    start_idx=offset+p0_idx,
                    end_idx=offset+p5_idx,
                    key_prices=[p[0].low, p[1].high, p[2].low,
                                p[3].high, p[4].low, p[5].high],
                    description=(f"5-Wellen-Aufwärtsimpuls. "
                                f"W1={l1:.5f}  W3={l3:.5f}  W5={l5:.5f}")))
                break  # einen pro Startpunkt reicht

        return results[:3]  # max 3 Kandidaten

    def _scan_ew_abc(self, candles, swing_highs, swing_lows,
                     offset: int) -> List[PatternResult]:
        """Sucht ABC-Korrekturkandidaten."""
        results = []
        if len(swing_highs) < 2 or len(swing_lows) < 2:
            return results

        # Abwärts-ABC: Hoch → Tief → Hoch → Tief
        for hi in range(len(swing_highs) - 1):
            p0_idx = swing_highs[hi]
            la_list = [l for l in swing_lows if l > p0_idx]
            if not la_list:
                continue
            pA_idx = la_list[0]
            hb_list = [h for h in swing_highs if h > pA_idx]
            if not hb_list:
                continue
            pB_idx = hb_list[0]
            lc_list = [l for l in swing_lows if l > pB_idx]
            if not lc_list:
                continue
            pC_idx = lc_list[0]

            pA_price = candles[p0_idx].high - candles[pA_idx].low
            pC_price = candles[pB_idx].high - candles[pC_idx].low

            if pA_price <= 0 or pC_price <= 0:
                continue
            # B darf A-Hoch nicht überschreiten
            if candles[pB_idx].high >= candles[p0_idx].high:
                continue

            conf = 0.62
            r = pC_price / pA_price
            if abs(r - 1.0) < 0.1:
                conf += 0.12
            elif abs(r - 0.618) < 0.1:
                conf += 0.10
            elif abs(r - 1.618) < 0.12:
                conf += 0.10

            results.append(PatternResult(
                kind="ew_abc_candidate",
                label="EW ABC-Korrektur (Kandidat)",
                confidence=min(0.85, conf),
                direction="bearish",
                start_idx=offset+p0_idx,
                end_idx=offset+pC_idx,
                key_prices=[candles[p0_idx].high, candles[pA_idx].low,
                            candles[pB_idx].high, candles[pC_idx].low],
                description=(f"ABC-Abwärtskorrektur. "
                            f"A={pA_price:.5f}  C={pC_price:.5f}  "
                            f"C/A={r:.2f}")))
            break

        return results[:2]


# ---------------------------------------------------------------------------
# Singleton
# ---------------------------------------------------------------------------
_engine: Optional[PatternEngine] = None

def get_pattern_engine(swing_window: int = 3,
                       min_confidence: float = 0.50) -> PatternEngine:
    global _engine
    if _engine is None:
        _engine = PatternEngine(swing_window, min_confidence)
    return _engine

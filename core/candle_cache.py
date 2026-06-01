"""
core/candle_cache.py — Lokaler Candle-Cache für WaveBasis Pro

DESIGN-REGEL:
  ✓  Reine Datenhaltung – kein PyQt, kein Netzwerk, keine UI
  ✓  Thread-sicher (Lock um alle Schreib-Zugriffe)
  ✓  Persistiert optional auf Disk (~/.wavebasis_cache/)
  ✗  Keine DrawingObject-Kenntnis
  ✗  Keine Provider-Logik

Aufgerufen von ChartView.load_candles_for_range():
  1. Cache prüfen → Hit → sofort zurückgeben
  2. Cache Miss → Provider-Aufruf → Ergebnis in Cache schreiben
  3. Live-Tick → Cache aktualisieren (letzten Candle patchen)

Cache-Schlüssel:  "{SYMBOL}_{TIMEFRAME}"  z.B. "EURUSD_H1"
Cache-Eintrag:    CacheEntry(candles, t_min, t_max, fetched_at)

TTL pro Timeframe:
  M1  →  60s      (1 Minute)
  M5  →  5min
  M15 → 15min
  M30 → 30min
  H1  →  1h
  H4  →  4h
  D1  →  8h
  W1  →  24h
  W2  →  7 Tage   (historisch — ändert sich kaum)
  MN1 →  7 Tage   (historisch)
  MN3 →  7 Tage   (historisch)

Disk-Persistenz:
  ~/.wavebasis_cache/{SYMBOL}_{TIMEFRAME}.json
  Wird beim ersten Zugriff geladen, beim Schreiben gespeichert.
  Maximal MAX_DISK_CANDLES Einträge pro Datei.
"""

from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# TTL-Tabelle (Sekunden bis Cache-Eintrag als veraltet gilt)
#
# Live-Timeframes (W1 … M1): kurze TTL — Broker liefert häufig neue Daten
# Historische Timeframes (W2, MN1, MN3): lange TTL — Daten ändern sich kaum
# ---------------------------------------------------------------------------
_TTL: Dict[str, float] = {
    # ── Live-Timeframes ──────────────────────────────────────────────
    "M1":  60,
    "M5":  300,
    "M15": 900,
    "M30": 1_800,
    "H1":  3_600,
    "H4":  14_400,
    "H8":  28_800,
    "H12": 43_200,
    "D1":  28_800,
    "D2":  43_200,
    "D3":  43_200,
    "W1":  86_400,       # 1 Tag
    # ── Historische Timeframes ────────────────────────────────────────
    "W2":  7 * 86_400,   # 7 Tage  — ändert sich nicht täglich
    "MN1": 7 * 86_400,   # 7 Tage
    "MN3": 7 * 86_400,   # 7 Tage
}

MAX_DISK_CANDLES = 5000   # Max Kerzen pro Datei auf Disk
MAX_MEM_ENTRIES  = 40     # Max Symbole × Timeframes im RAM


# ---------------------------------------------------------------------------
# Candle (muss identisch zu core/objects/base.py sein – leichtgewichtige Kopie)
# ---------------------------------------------------------------------------
@dataclass
class CachedCandle:
    timestamp: float
    open:      float
    high:      float
    low:       float
    close:     float
    volume:    float = 0.0

    def to_list(self) -> list:
        return [self.timestamp, self.open, self.high, self.low, self.close, self.volume]

    @staticmethod
    def from_list(d: list) -> "CachedCandle":
        return CachedCandle(*d[:6])

    def to_dict(self) -> dict:
        return {"t": self.timestamp, "o": self.open, "h": self.high,
                "l": self.low, "c": self.close, "v": self.volume}

    @staticmethod
    def from_dict(d: dict) -> "CachedCandle":
        return CachedCandle(
            timestamp=float(d["t"]),
            open=float(d["o"]),
            high=float(d["h"]),
            low=float(d["l"]),
            close=float(d["c"]),
            volume=float(d.get("v", 0)),
        )


# ---------------------------------------------------------------------------
# Cache-Eintrag
# ---------------------------------------------------------------------------
@dataclass
class CacheEntry:
    candles:    List[CachedCandle]
    t_min:      float   # ältester Timestamp im Cache
    t_max:      float   # neuester Timestamp im Cache
    fetched_at: float   # Unix-Zeit des letzten API-Calls
    symbol:     str
    timeframe:  str

    def is_fresh(self, tf: str) -> bool:
        ttl = _TTL.get(tf.upper(), 3600)
        return (time.time() - self.fetched_at) < ttl

    def covers(self, t_start: float, t_end: float, tolerance: float = 0.1) -> bool:
        """
        Prüft ob der Cache den angefragten Zeitraum abdeckt.
        tolerance = 10% Puffer (kurze Lücken am Rand tolerieren)
        """
        span = t_end - t_start
        return (self.t_min <= t_start + span * tolerance and
                self.t_max >= t_end   - span * tolerance)

    def slice(self, t_start: float, t_end: float) -> List[CachedCandle]:
        """Gibt nur Kerzen im Zeitraum [t_start, t_end] zurück."""
        return [c for c in self.candles if t_start <= c.timestamp <= t_end]

    def update_last(self, bid: float, offer: float) -> None:
        """Aktualisiert den Close-Preis der letzten Kerze mit dem Live-Kurs."""
        if self.candles:
            mid = (bid + offer) / 2.0
            last = self.candles[-1]
            last.close  = mid
            last.high   = max(last.high, mid)
            last.low    = min(last.low,  mid)
            self.t_max  = last.timestamp


# ---------------------------------------------------------------------------
# Candle Cache
# ---------------------------------------------------------------------------
class CandleCache:
    """
    Lokaler Candle-Cache mit optionaler Disk-Persistenz.

    Nutzung in ChartView::

        # Singleton holen
        cache = get_candle_cache()

        # Vor API-Call prüfen
        entry = cache.get("EURUSD", "H1", t_start, t_end)
        if entry:
            return entry  # Cache-Hit

        # API-Call
        raw = provider.fetch_candles(...)

        # In Cache schreiben
        cache.put("EURUSD", "H1", converted_candles, t_start, t_end)

        # Live-Tick aktualisieren
        cache.update_live("EURUSD", bid, offer)
    """

    def __init__(self, cache_dir: Optional[str] = None):
        self._lock    = threading.Lock()
        self._entries: Dict[str, CacheEntry] = {}   # key = "SYMBOL_TF"
        self._cache_dir = cache_dir or os.path.expanduser("~/.wavebasis_cache")
        os.makedirs(self._cache_dir, exist_ok=True)

    # ------------------------------------------------------------------
    # Öffentliche API
    # ------------------------------------------------------------------
    def get(self, symbol: str, timeframe: str,
            t_start: float, t_end: float) -> Optional[List[CachedCandle]]:
        """
        Cache-Lookup.
        Gibt Candle-Liste zurück wenn:
          - Eintrag vorhanden
          - TTL nicht abgelaufen
          - Zeitraum abgedeckt
        Sonst None → Provider-Aufruf nötig.
        """
        key   = self._key(symbol, timeframe)
        entry = self._entries.get(key)

        # RAM-Miss → Disk prüfen (mit Lock gegen Race-Condition)
        if entry is None:
            with self._lock:
                # Nochmal prüfen — anderer Thread könnte inzwischen geladen haben
                entry = self._entries.get(key)
                if entry is None:
                    entry = self._load_from_disk(symbol, timeframe)
                    if entry:
                        self._entries[key] = entry
                        self._evict_if_needed()

        if entry is None:
            return None

        if not entry.is_fresh(timeframe):
            return None

        if not entry.covers(t_start, t_end):
            return None

        return entry.slice(t_start, t_end)

    def put(self, symbol: str, timeframe: str,
            candles: list, t_start: float, t_end: float) -> None:
        """
        Speichert Candle-Liste im Cache.
        candles kann list[CachedCandle] oder list[Candle] (aus base.py) sein.
        """
        converted = self._normalize(candles)
        if not converted:
            return

        key = self._key(symbol, timeframe)
        entry = CacheEntry(
            candles    = converted,
            t_min      = converted[0].timestamp,
            t_max      = converted[-1].timestamp,
            fetched_at = time.time(),
            symbol     = symbol.upper(),
            timeframe  = timeframe.upper(),
        )
        with self._lock:
            self._entries[key] = entry
            self._evict_if_needed()

        # Disk asynchron schreiben
        t = threading.Thread(target=self._save_to_disk,
                             args=(entry,), daemon=True)
        t.start()

    def update_live(self, symbol: str, bid: float, offer: float) -> None:
        """
        Aktualisiert den letzten Candle aller Timeframes für dieses Symbol
        mit dem aktuellen Live-Kurs.
        """
        sym = symbol.upper()
        with self._lock:
            for key, entry in self._entries.items():
                if entry.symbol == sym:
                    entry.update_last(bid, offer)

    def invalidate(self, symbol: str, timeframe: str = None) -> None:
        """Löscht Cache-Einträge für Symbol (optional nur einen Timeframe)."""
        with self._lock:
            if timeframe:
                key = self._key(symbol, timeframe)
                self._entries.pop(key, None)
            else:
                sym = symbol.upper()
                keys = [k for k, e in self._entries.items() if e.symbol == sym]
                for k in keys:
                    self._entries.pop(k, None)

    def stats(self) -> dict:
        """Gibt Cache-Statistiken zurück (für Debug/Status)."""
        with self._lock:
            total = sum(len(e.candles) for e in self._entries.values())
            return {
                "entries":       len(self._entries),
                "total_candles": total,
                "symbols":       list({e.symbol for e in self._entries.values()}),
            }

    # ------------------------------------------------------------------
    # Interne Hilfsfunktionen
    # ------------------------------------------------------------------
    @staticmethod
    def _key(symbol: str, timeframe: str) -> str:
        return f"{symbol.upper()}_{timeframe.upper()}"

    def _normalize(self, candles: list) -> List[CachedCandle]:
        """Konvertiert list[Candle|dict|CachedCandle] → list[CachedCandle]."""
        result = []
        for c in candles:
            if isinstance(c, CachedCandle):
                result.append(c)
            elif hasattr(c, 'timestamp'):
                # Candle-Objekt aus base.py
                result.append(CachedCandle(
                    timestamp=c.timestamp,
                    open=c.open, high=c.high, low=c.low,
                    close=c.close,
                    volume=getattr(c, 'volume', 0.0),
                ))
            elif isinstance(c, dict):
                try:
                    result.append(CachedCandle.from_dict(c))
                except Exception:
                    pass
        result.sort(key=lambda c: c.timestamp)
        return result

    def _evict_if_needed(self) -> None:
        """LRU-Eviction wenn zu viele Einträge im RAM."""
        if len(self._entries) > MAX_MEM_ENTRIES:
            # Ältester fetched_at raus
            oldest = min(self._entries, key=lambda k: self._entries[k].fetched_at)
            del self._entries[oldest]

    # ------------------------------------------------------------------
    # Disk-Persistenz
    # ------------------------------------------------------------------
    def _disk_path(self, symbol: str, timeframe: str) -> str:
        fname = f"{symbol.upper()}_{timeframe.upper()}.json"
        return os.path.join(self._cache_dir, fname)

    def _save_to_disk(self, entry: CacheEntry) -> None:
        path = self._disk_path(entry.symbol, entry.timeframe)
        try:
            # Nur die letzten MAX_DISK_CANDLES speichern
            candles = entry.candles[-MAX_DISK_CANDLES:]
            data = {
                "symbol":     entry.symbol,
                "timeframe":  entry.timeframe,
                "fetched_at": entry.fetched_at,
                "candles":    [c.to_dict() for c in candles],
            }
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, separators=(",", ":"))
            os.replace(tmp, path)   # atomisches Rename
        except Exception as e:
            print(f"[CandleCache] Disk-Schreibfehler ({path}): {e}")

    def _load_from_disk(self, symbol: str, timeframe: str) -> Optional[CacheEntry]:
        path = self._disk_path(symbol, timeframe)
        if not os.path.exists(path):
            return None
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            candles = [CachedCandle.from_dict(d) for d in data.get("candles", [])]
            if not candles:
                return None
            return CacheEntry(
                candles    = candles,
                t_min      = candles[0].timestamp,
                t_max      = candles[-1].timestamp,
                fetched_at = float(data.get("fetched_at", 0)),
                symbol     = data.get("symbol", symbol.upper()),
                timeframe  = data.get("timeframe", timeframe.upper()),
            )
        except Exception:
            return None


# ---------------------------------------------------------------------------
# Singleton
# ---------------------------------------------------------------------------
_cache_instance: Optional[CandleCache] = None

def get_candle_cache() -> CandleCache:
    global _cache_instance
    if _cache_instance is None:
        _cache_instance = CandleCache()
    return _cache_instance

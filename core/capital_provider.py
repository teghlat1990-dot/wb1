from __future__ import annotations
import os
CAPITAL_DEBUG = (os.environ.get('CAPITAL_DEBUG','').strip() == '1')

"""
capital_provider.py — Capital.com REST + WebSocket Provider (robust)

Ziele:
- Session erstellen (CST + X-SECURITY-TOKEN aus Response-Headern)
- EPICs sauber auflösen via GET /api/v1/markets?searchTerm=...
- Historische OHLC laden via GET /api/v1/prices/{epic}
  - korrekte Datumsformate (UTC, ohne microseconds)
  - Test von 2 Range-Formaten (Date-only + DateTime)
  - Fallback: wenn alle Range-Varianten fehlschlagen -> Request ohne from/to (nur max)
- Live Quotes streamen via WebSocket:
  - wss://api-streaming-capital.backend-capital.com/connect
  - marketData.subscribe / quote / ping

Multi-Timeframe Support:
- 1 Minute, 5 Minuten, 30 Minuten, 1 Stunde, 4 Stunden, 8 Stunden, 12 Stunden
- 1 Tag, 2 Tage, 3 Tage, 1 Woche, 2 Wochen, 1 Monat, 3 Monate

Abhängigkeiten:
  pip install requests websocket-client certifi pandas PyQt6
"""


import json
import logging
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import certifi

CERT_PATH = certifi.where()

import pandas as pd
import requests
import websocket

from PyQt6.QtCore import QObject, pyqtSignal


# ------------------------------------------------------------
# Helpers
# ------------------------------------------------------------
def _fmt_capital_datetime_utc(dt: datetime) -> str:
    """
    Capital expects: YYYY-MM-DDTHH:MM:SS (UTC, no microseconds)
    """
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    dt = dt.astimezone(timezone.utc).replace(tzinfo=None, microsecond=0)
    return dt.strftime("%Y-%m-%dT%H:%M:%S")


def _is_expiry_epic(ep: str) -> bool:
    """Erkennt Futures-EPICs mit Expiry-Muster (z.B. H2026, M2026, U2026, Z2026, GCJ2026)"""
    ep = (ep or "").strip().upper()
    
    # FX Futures/Rollcodes: ...H2026 / ...M2026 / ...U2026 / ...Z2026
    if re.search(r"[HMUZ]\d{4}$", ep):
        return True
    
    # Commodity Futures: z.B. GCJ2026 (Root + MonthCode + Year)
    # Month codes: F G H J K M N Q U V X Z
    if re.fullmatch(r"[A-Z]{2,5}[FGHJKMNQUVXZ]\d{4}", ep):
        return True
    
    return False


def _has_digits(ep: str) -> bool:
    """Prüft ob der EPIC Ziffern enthält"""
    return any(ch.isdigit() for ch in (ep or ""))


def _is_spot_like_epic(ep: str) -> bool:
    """Prüft ob EPIC wie ein Spot-Markt aussieht (keine Ziffern, kein Expiry)"""
    ep = (ep or "").strip().upper()
    # Spot-like: nur Buchstaben, keine Ziffern, nicht expiry, eher kurz (GOLD, OIL, USDJPY etc.)
    if _is_expiry_epic(ep):
        return False
    if _has_digits(ep):
        return False
    return bool(re.fullmatch(r"[A-Z]{3,10}", ep))


def _extract_price(d: Any) -> float:
    """Extrahiert Preis aus Dictionary mit Fallbacks bid → ask → ofr → mid"""
    if not isinstance(d, dict):
        return 0.0
    v = d.get("bid")
    if v is None:
        v = d.get("ask")
    if v is None:
        v = d.get("ofr")
    if v is None:
        v = d.get("mid")
    return float(v) if v is not None else 0.0


# ------------------------------------------------------------
# Bekannte EPICs – direkte Zuordnung ohne Resolver
# Capital.com Live verwendet diese EPICs für Spot-Märkte
# ------------------------------------------------------------
KNOWN_EPICS = {
    "EURUSD":  "EURUSD",
    "GBPUSD":  "GBPUSD",
    "USDJPY":  "USDJPY",
    "USDCHF":  "USDCHF",
    "AUDUSD":  "AUDUSD",
    "USDCAD":  "USDCAD",
    "NZDUSD":  "NZDUSD",
    "EURGBP":  "EURGBP",
    "EURJPY":  "EURJPY",
    "GBPJPY":  "GBPJPY",
    "GOLD":    "GOLD",
    "SILVER":  "SILVER",
    "OIL":     "OIL",
    "OILG":    "OILG",
    "US500":   "US500",
    "US30":    "US30",
    "USTEC":   "USTEC",
    "UK100":   "UK100",
    "GER40":   "GER40",
    "BTCUSD":  "BTCUSD",
    "ETHUSD":  "ETHUSD",
}

# ------------------------------------------------------------
# Multi-Timeframe Support
# ------------------------------------------------------------
TIMEFRAME_MAPPING = {
    "M1":  "MINUTE",
    "M5":  "MINUTE_5",
    "M15": "MINUTE_15",
    "M30": "MINUTE_30",
    "H1":  "HOUR",
    "H4":  "HOUR_4",
    "H8":  "HOUR_4",    # Capital.com kennt kein HOUR_8 → HOUR_4
    "H12": "HOUR_4",    # Capital.com kennt kein HOUR_12 → HOUR_4
    "D1":  "DAY",
    "D2":  "DAY",       # Capital.com kennt kein DAY_2 → DAY
    "D3":  "DAY",       # Capital.com kennt kein DAY_3 → DAY
    "W1":  "WEEK",
    "W2":  "WEEK",      # Capital.com kennt kein WEEK_2 → WEEK
    "MN1": "MONTH",
    "MN3": "MONTH",     # Capital.com kennt kein MONTH_3 → MONTH
}

def _get_capital_resolution(timeframe: str) -> str:
    """Konvertiert WaveBasis Timeframe zu Capital.com Resolution"""
    return TIMEFRAME_MAPPING.get(timeframe.upper(), "HOUR")

def _get_timeframe_minutes(timeframe: str) -> int:
    """Gibt Dauer in Minuten für Timeframe zurück"""
    mapping = {
        "M1": 1, "M5": 5, "M15": 15, "M30": 30,
        "H1": 60, "H4": 240, "H8": 480, "H12": 720,
        "D1": 1440, "D2": 2880, "D3": 4320,
        "W1": 10080, "W2": 20160,
        "MN1": 43200, "MN3": 129600
    }
    return mapping.get(timeframe.upper(), 60)


def looks_like_real_epic(ep: str, instrument_type: str = "") -> bool:
    """Prüft ob EPIC wie ein echter Markt aussieht (kein Future-Kontrakt)"""
    ep = (ep or "").strip().upper()
    it = (instrument_type or "").strip().upper()

    # 1) FX: 6-char pairs like GBPUSD, EURUSD
    if it == "CURRENCIES" and re.fullmatch(r"[A-Z]{6}", ep):
        return True

    # 2) Spot-like tickers for commodities/indices/etc: GOLD, OIL, US30, SPX500, etc.
    # Accept 3-12 chars, letters/digits, but reject obvious futures/expiry.
    if it in ("COMMODITIES", "INDICES", "SHARES", "ETFS", "CRYPTOCURRENCIES", ""):
        if not _is_expiry_epic(ep) and re.fullmatch(r"[A-Z0-9]{3,12}", ep):
            return True

    # 3) Fallback: long structured epics
    return len(ep) > 6


@dataclass
class Quote:
    epic: str
    bid: float
    offer: float
    timestamp: datetime

    @property
    def mid(self) -> float:
        if self.bid > 0 and self.offer > 0:
            return (self.bid + self.offer) / 2.0
        return self.bid or self.offer


# ------------------------------------------------------------
# WebSocket client (Streaming)
# ------------------------------------------------------------
class CapitalWebSocket(QObject):
    """
    Streaming client for Capital.com.
    Emits quotes via price_updated.
    """
    price_updated = pyqtSignal(str, float, float, datetime)  # epic, bid, offer, timestamp
    connection_status = pyqtSignal(bool)
    error = pyqtSignal(str)

    def __init__(self, cst: str, x_security_token: str, api_key: str | None = None, stream_endpoint: str | None = None,
                 token_refresh_callback=None):
        super().__init__()
        self.logger = logging.getLogger(__name__)

        # Streaming endpoint: prefer session-provided base URL
        base = (stream_endpoint or "wss://api-streaming-capital.backend-capital.com/").strip()
        base = base.rstrip("/")
        self.ws_url = base + "/connect"

        self.cst = cst
        self.x_security_token = x_security_token
        self.api_key = api_key  # FIX: was missing, _build_headers() needs this

        # FIX: optional callback so CapitalProvider can push fresh tokens before reconnect
        # Signature: token_refresh_callback() -> (new_cst: str, new_x_security_token: str) | None
        self._token_refresh_callback = token_refresh_callback

        self.ws: Optional[websocket.WebSocketApp] = None
        self.running = False
        self.connected = False
        self.thread: Optional[threading.Thread] = None

        self._corr = 0
        self._ping_interval_sec = 60
        self._ping_timer: Optional[threading.Timer] = None

        self.subscribed_epics: set[str] = set()

    def start(self) -> None:
        if self.running:
            return
        self.running = True
        self.thread = threading.Thread(target=self._run_forever_loop, daemon=True)
        self.thread.start()
        self.logger.info("🚀 Capital WS thread started")

    def stop(self) -> None:
        self.running = False
        self._stop_ping_timer()
        try:
            if self.ws:
                self.ws.close()
        except Exception:
            pass
        self.ws = None
        self.connected = False
        self.connection_status.emit(False)
        self.logger.info("🛑 Capital WS stopped")

    def subscribe(self, epic: str) -> None:
        epic = (epic or "").strip()
        if not epic:
            return
        self.subscribed_epics.add(epic)
        if self.connected and self.ws:
            self._send_subscribe([epic])

    def unsubscribe(self, epic: str) -> None:
        epic = (epic or "").strip()
        if not epic:
            return
        if epic in self.subscribed_epics:
            self.subscribed_epics.remove(epic)
        if self.connected and self.ws:
            self._send_unsubscribe([epic])

    # ---------------- internal ----------------
    def _next_corr(self, prefix: str) -> str:
        self._corr += 1
        return f"{prefix}_{self._corr}_{int(time.time())}"

    def _run_forever_loop(self) -> None:
        while self.running:
            # FIX: refresh tokens before every (re)connect attempt
            if self._token_refresh_callback is not None:
                try:
                    result = self._token_refresh_callback()
                    if result and len(result) == 2:
                        new_cst, new_tok = result
                        if new_cst and new_tok:
                            self.cst = new_cst
                            self.x_security_token = new_tok
                            self.logger.info("🔑 WS tokens refreshed before (re)connect")
                        else:
                            self.logger.warning("⚠️ token_refresh_callback returned empty tokens")
                except Exception as e:
                    self.logger.error("❌ token_refresh_callback error: %s", e)

            try:
                # Prüfe ob 'origin' von dieser websocket-client Version unterstützt wird
                import inspect
                ws_init_params = inspect.signature(websocket.WebSocketApp.__init__).parameters
                ws_kwargs = dict(
                    header    = self._build_headers(),
                    on_open   = self._on_open,
                    on_message= self._on_message,
                    on_error  = self._on_error,
                    on_close  = self._on_close,
                )
                if 'origin' in ws_init_params:
                    ws_kwargs['origin'] = "https://capital.com"

                self.ws = websocket.WebSocketApp(self.ws_url, **ws_kwargs)
                self.ws.run_forever(
                    ping_interval=None,
                    sslopt={"ca_certs": certifi.where()},
                )
            except Exception as e:
                self.logger.exception("WS run_forever exception: %s", e)
                self.error.emit(str(e))

            if self.running:
                self.connected = False
                self.connection_status.emit(False)
                self.logger.warning("📡 WS reconnect in 3s ...")
                time.sleep(3)

    def _send(self, msg: Dict[str, Any]) -> None:
        if not self.ws or not self.connected:
            return
        try:
            self.ws.send(json.dumps(msg))
        except Exception as e:
            self.logger.error("WS send error: %s", e)

    def _send_ping(self) -> None:
        msg = {
            "destination": "ping",
            "correlationId": self._next_corr("ping"),
            "cst": self.cst,
            "securityToken": self.x_security_token,
        }
        self._send(msg)

    def _send_subscribe(self, epics: List[str]) -> None:
        epics = [e for e in (epics or []) if e]
        if not epics:
            return
        msg = {
            "destination": "marketData.subscribe",
            "correlationId": self._next_corr("sub"),
            "cst": self.cst,
            "securityToken": self.x_security_token,
            "payload": {"epics": epics[:40]},
        }
        self._send(msg)

    def _send_unsubscribe(self, epics: List[str]) -> None:
        epics = [e for e in (epics or []) if e]
        if not epics:
            return
        msg = {
            "destination": "marketData.unsubscribe",
            "correlationId": self._next_corr("unsub"),
            "cst": self.cst,
            "securityToken": self.x_security_token,
            "payload": {"epics": epics[:40]},
        }
        self._send(msg)

    def _start_ping_timer(self) -> None:
        if not self.running or not self.connected:
            return

        def _tick():
            try:
                if self.running and self.connected:
                    self._send_ping()
            finally:
                if self.running and self.connected:
                    self._ping_timer = threading.Timer(self._ping_interval_sec, _tick)
                    self._ping_timer.daemon = True
                    self._ping_timer.start()

        self._ping_timer = threading.Timer(1.0, _tick)
        self._ping_timer.daemon = True
        self._ping_timer.start()

    def _stop_ping_timer(self) -> None:
        if self._ping_timer:
            try:
                self._ping_timer.cancel()
            except Exception:
                pass
            self._ping_timer = None

    def _build_headers(self):
        headers = []
        # Auth headers (best-effort)
        if getattr(self, 'api_key', None):
            headers.append(f"X-CAP-API-KEY: {self.api_key}")
        if getattr(self, 'cst', None):
            headers.append(f"CST: {self.cst}")
        if getattr(self, 'x_security_token', None):
            headers.append(f"X-SECURITY-TOKEN: {self.x_security_token}")
        return headers

    # ---------------- callbacks ----------------
    def _on_open(self, ws) -> None:
        self.connected = True
        self.connection_status.emit(True)
        self.logger.info("✅ Capital WS connected")
        self._start_ping_timer()

        # re-subscribe after reconnect
        if self.subscribed_epics:
            self._send_subscribe(list(self.subscribed_epics))

    def _on_close(self, ws, close_status_code, close_msg) -> None:
        self.connected = False
        self.connection_status.emit(False)
        self._stop_ping_timer()
        self.logger.warning("🌐 Capital WS disconnected: %s (%s)", close_msg, close_status_code)

    def _on_error(self, ws, error) -> None:
        self.logger.error("🌐 Capital WS error: %s", error)
        self.error.emit(str(error))

    def _on_message(self, ws, message: str) -> None:
        try:
            data = json.loads(message)
        except Exception:
            return

        dest = data.get("destination")

        # acks / keepalive
        if dest in ("marketData.subscribe", "marketData.unsubscribe", "ping"):
            return

        # quote messages
        if dest == "quote":
            payload = data.get("payload") or {}
            epic = payload.get("epic")
            bid = payload.get("bid")
            ofr = payload.get("ofr")
            ts = payload.get("timestamp")  # ms

            if not epic:
                return
            try:
                bid_f = float(bid) if bid is not None else 0.0
                ofr_f = float(ofr) if ofr is not None else 0.0
            except Exception:
                return

            if isinstance(ts, (int, float)):
                t = datetime.fromtimestamp(float(ts) / 1000.0, tz=timezone.utc)
            else:
                t = datetime.now(timezone.utc)

            if bid_f > 0 or ofr_f > 0:
                self.price_updated.emit(str(epic), bid_f, ofr_f, t)


# ------------------------------------------------------------
# Provider (REST + resolver + live)
# ------------------------------------------------------------
class CapitalProvider(QObject):

    # --- WaveBasis adapter: ChartView expects fetch_candles() -----------------
    # ------------------------------------------------------------------
    # Pagination-Konstanten
    # ------------------------------------------------------------------
    _PAGE_SIZE    = 1000   # hartes API-Limit pro Request
    _MAX_PAGES    = 10     # max. 10 × 1000 = 10.000 Kerzen

    # Sekunden pro Kerze pro Resolution
    _RES_SECONDS = {
        "MINUTE":    60,
        "MINUTE_5":  300,
        "MINUTE_15": 900,
        "MINUTE_30": 1_800,
        "HOUR":      3_600,
        "HOUR_4":    14_400,
        "DAY":       86_400,
        "WEEK":      604_800,
        "MONTH":     2_629_746,   # ⌀ 30,44 Tage — verhindert falsche page_span bei MN1/MN3
    }

    def _df_to_candle_list(self, df) -> list:
        """Konvertiert DataFrame oder list zu list[dict] mit time/open/high/low/close/volume."""
        candles = []
        if df is None:
            return candles
        if hasattr(df, "iterrows"):
            for idx, row in df.iterrows():
                try:
                    d = dict(row)
                    t = idx
                    if hasattr(t, "timestamp"):
                        t = t.timestamp()
                    else:
                        t = float(t)
                    o = d.get("open")   or d.get("o")  or 0
                    h = d.get("high")   or d.get("h")  or 0
                    l = d.get("low")    or d.get("l")  or 0
                    c = d.get("close")  or d.get("c")  or 0
                    v = d.get("volume") or d.get("v")  or 0
                    if t and c:
                        candles.append({
                            "time": t, "open": float(o), "high": float(h),
                            "low": float(l), "close": float(c), "volume": float(v),
                        })
                except Exception as e:
                    self.logger.debug("[df_to_candle_list] row error: %s", e)
        elif isinstance(df, list):
            for it in df:
                if isinstance(it, dict):
                    t = it.get("time") or it.get("timestamp") or it.get("date")
                    c = it.get("close") or it.get("c") or 0
                    if t and c:
                        candles.append({
                            "time": float(t),
                            "open":   float(it.get("open",   it.get("o",  0)) or 0),
                            "high":   float(it.get("high",   it.get("h",  0)) or 0),
                            "low":    float(it.get("low",    it.get("l",  0)) or 0),
                            "close":  float(c),
                            "volume": float(it.get("volume", it.get("v",  0)) or 0),
                        })
        return candles

    def _fetch_paginated(self, symbol: str, resolution: str,
                         to_dt: datetime, limit: int) -> list:
        """
        Lädt bis zu `limit` Kerzen rückwärts in der Zeit via Pagination.
        Jeder Request holt max. 1000 Kerzen (API-Limit).
        Gibt alle Kerzen zusammengeführt, aufsteigend sortiert zurück.
        """
        import time as _time_mod

        n_pages   = min(self._MAX_PAGES, max(1, -(-limit // self._PAGE_SIZE)))  # ceil division
        res_secs  = self._RES_SECONDS.get(resolution, 3600)
        page_span = self._PAGE_SIZE * res_secs   # Zeitfenster pro Seite in Sekunden

        all_candles: list = []
        seen_times: set   = set()
        current_to = to_dt

        self.logger.info(
            "[paginated] symbol=%s res=%s limit=%d → %d Seiten à %d Kerzen",
            symbol, resolution, limit, n_pages, self._PAGE_SIZE)

        for page in range(n_pages):
            current_from = current_to - timedelta(seconds=page_span)

            self.logger.debug(
                "[paginated] Seite %d/%d: %s → %s",
                page + 1, n_pages,
                current_from.strftime("%Y-%m-%d %H:%M"),
                current_to.strftime("%Y-%m-%d %H:%M"),
            )

            try:
                df = self.get_historical_data(
                    symbol, resolution,
                    max_points=self._PAGE_SIZE,
                    from_dt=current_from,
                    to_dt=current_to,
                )
            except Exception as e:
                self.logger.error("[paginated] Seite %d Fehler: %s", page + 1, e)
                break

            page_candles = self._df_to_candle_list(df)

            if not page_candles:
                self.logger.info(
                    "[paginated] Seite %d leer — API hat keine älteren Daten mehr",
                    page + 1)
                break

            # Duplikate entfernen
            new_count = 0
            for c in page_candles:
                t = c["time"]
                if t not in seen_times:
                    seen_times.add(t)
                    all_candles.append(c)
                    new_count += 1

            self.logger.info(
                "[paginated] Seite %d: %d neu, %d gesamt",
                page + 1, new_count, len(all_candles))

            if new_count == 0:
                self.logger.info("[paginated] Keine neuen Daten — Abbruch")
                break

            # Nächste Seite: von der ältesten Kerze dieser Seite rückwärts
            oldest_t = min(c["time"] for c in page_candles)
            current_to = datetime.utcfromtimestamp(oldest_t)

            # Limit erreicht?
            if len(all_candles) >= limit:
                break

            # Kurze Pause um Rate-Limit zu vermeiden
            # 0.05s reicht — Capital.com Rate-Limit ist großzügig genug
            _time_mod.sleep(0.05)

        # Aufsteigend sortieren, auf limit begrenzen
        all_candles.sort(key=lambda c: c["time"])
        if len(all_candles) > limit:
            all_candles = all_candles[-limit:]

        self.logger.info(
            "[paginated] Fertig: %d Kerzen für %s %s",
            len(all_candles), symbol, resolution)

        return all_candles

    def fetch_candles(self, symbol: str, tf: str, t_start=None, t_end=None, limit: int = 10000):
        """Adapter for ChartView.load_candles_for_range().

        Nutzt Pagination um bis zu 10.000 Kerzen zu laden (10 × 1000 API-Limit).

        Returns list of dict candles with keys:
            time, open, high, low, close, volume
        """
        res = _get_capital_resolution(tf)
        self.logger.info("[fetch_candles] symbol=%r tf=%r res=%r limit=%d",
                         symbol, tf, res, limit)

        if not hasattr(self, "get_historical_data"):
            raise RuntimeError("CapitalProvider missing get_historical_data(); cannot fetch")

        import time as _time_mod
        to_dt = None

        if t_end is not None:
            to_dt = datetime.utcfromtimestamp(t_end)
        else:
            to_dt = datetime.utcnow()

        # Wenn t_start angegeben: Limit aus Zeitfenster berechnen.
        # Das verhindert unnötige Seiten beim Zoom-Drill-Down:
        # z.B. 15min Bereich auf M1 → ~900 Kerzen → 1 Seite statt 10.
        if t_start is not None and t_end is not None:
            res_secs = self._RES_SECONDS.get(res, 3600)
            span_candles = int((t_end - t_start) / res_secs) + 50  # +50 Puffer
            # Nur nach oben begrenzen, nie künstlich auf 10000 hochsetzen
            limit = min(span_candles, self._PAGE_SIZE * self._MAX_PAGES)

        self.logger.info("[fetch_candles] to_dt=%s limit=%d (paginated)",
                         to_dt.isoformat(), limit)

        # Paginated fetch — holt bis zu 10.000 Kerzen via mehrere API-Requests
        candles = self._fetch_paginated(symbol, res, to_dt, limit)
        self.logger.info("[fetch_candles] → %d candles total", len(candles))
        return self._filter_candles_by_time(candles, t_start, t_end)


    def fetch_historical_candles(self, symbol: str, tf: str,
                                  t_start=None, t_end=None,
                                  limit: int = 10000):
        """Lädt historische Kerzen für MN1, MN3, W2 (keine Live-Daten nötig).

        Verwendet denselben paginierten API-Call wie fetch_candles(),
        aber mit explizitem Log-Tag "[hist]" für einfaches Debugging.

        Wird von ChartDataMixin._fetch_historical_candles() aufgerufen wenn
        der Timeframe in _HISTORICAL_ONLY_TF liegt (MN1, MN3, W2).

        Returns list of dict candles with keys:
            time, open, high, low, close, volume
        """
        res = _get_capital_resolution(tf)
        self.logger.info("[hist] fetch_historical_candles: symbol=%r tf=%r res=%r",
                         symbol, tf, res)

        if not hasattr(self, "get_historical_data"):
            raise RuntimeError(
                "CapitalProvider missing get_historical_data(); cannot fetch historical")

        if t_end is not None:
            to_dt = datetime.utcfromtimestamp(t_end)
        else:
            to_dt = datetime.utcnow()

        # Für historische TF: Limit aus Zeitfenster berechnen.
        # max() wird bewusst NICHT verwendet — bei MN1/MN3 sind 60 Kerzen
        # typischerweise genug, nicht 10.000.
        if t_start is not None and t_end is not None:
            res_secs = self._RES_SECONDS.get(res, 86_400)
            span_candles = int((t_end - t_start) / res_secs) + 50
            limit = min(span_candles, self._PAGE_SIZE * self._MAX_PAGES)

        self.logger.info("[hist] to_dt=%s limit=%d", to_dt.isoformat(), limit)

        candles = self._fetch_paginated(symbol, res, to_dt, limit)
        self.logger.info("[hist] → %d candles total for %s %s",
                         len(candles), symbol, tf)
        return self._filter_candles_by_time(candles, t_start, t_end)

    def _filter_candles_by_time(self, candles, t_start, t_end):
        """Filtert Candle-Liste auf t_start..t_end falls angegeben."""
        if not candles or (t_start is None and t_end is None):
            return candles
        result = []
        for c in candles:
            t = c.get("time") or c.get("timestamp") or 0
            if isinstance(t, float) or isinstance(t, int):
                ts = float(t)
            elif hasattr(t, 'timestamp'):
                ts = t.timestamp()
            else:
                continue
            if t_start is not None and ts < t_start:
                continue
            if t_end is not None and ts > t_end:
                continue
            result.append(c)
        return result
    # ------------------------------------------------------------------------

    """
    Capital Provider for WaveBasis.

    Signals (optional use):
      live_quote(epic, bid, offer, timestamp)
      ws_connected(True/False)
      ws_error(msg)
    """
    live_quote = pyqtSignal(str, float, float, datetime)
    ws_connected = pyqtSignal(bool)
    ws_error = pyqtSignal(str)

    def __init__(self, api_key: str, login: str, password: str, demo: bool = False):
        super().__init__()
        # [PATCH] reuse one requests Session + verify path (fix UI freeze / SSL verify reload)
        self._session = requests.Session()
        try:
            self._session.verify = CERT_PATH if 'CERT_PATH' in globals() and CERT_PATH else True
        except Exception:
            self._session.verify = True
        self.logger = logging.getLogger(__name__)

        self.api_key = api_key
        self.login = login
        self.password = password
        self.demo = demo

        # REST base URL
        self.base_url = "https://demo-api-capital.backend-capital.com" if demo else "https://api-capital.backend-capital.com"

        # session tokens
        self.cst: Optional[str] = None
        self.x_security_token: Optional[str] = None
        self.account_id: Optional[str] = None
        self.stream_endpoint: Optional[str] = None  # from session JSON

        # live
        self.ws: Optional[CapitalWebSocket] = None
        self.live_price_cache: Dict[str, Quote] = {}

        ok = self._create_session()
        if not ok:
            raise RuntimeError("Capital session failed (check API key/login/password + demo/live)")

    # ---------------- session ----------------
    def _create_session(self) -> bool:
        url = f"{self.base_url}/api/v1/session"
        headers = {
            "X-CAP-API-KEY": self.api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        payload = {
            "identifier": self.login,
            "password": self.password,
            "encryptedPassword": False,
        }
        self.logger.info(
            "SESSION TRY: base_url=%s identifier=%r demo=%s",
             self.base_url,
            self.login,
            self.demo,
        )
        try:
            r = self._session.post(url, headers=headers, json=payload, timeout=20)
        except Exception as e:
            self.logger.error("❌ Session request error: %s", e)
            return False

        if r.status_code != 200:
            self.logger.error("❌ Session error: %s %s", r.status_code, (r.text or "")[:400])
            return False

        self.cst = r.headers.get("CST")
        self.x_security_token = r.headers.get("X-SECURITY-TOKEN")

        self.logger.info(
            "✅ Session OK: CST=%s X-SECURITY-TOKEN=%s account_id=%s",
            bool(self.cst), bool(self.x_security_token), self.account_id
        )

        try:
            data = r.json() or {}
        except Exception:
            data = {}

        try:
            self.account_id = data.get("accountId")
        except Exception:
            self.account_id = None

        # WebSocket base endpoint from session response (preferred)
        self.stream_endpoint = (
            data.get("streamEndpoint")
            or data.get("streamingHost")
            or data.get("lightstreamerEndpoint")
            or None
        )
        if isinstance(self.stream_endpoint, str):
            self.stream_endpoint = self.stream_endpoint.strip()

        if not self.cst or not self.x_security_token:
            self.logger.error("❌ Session OK but CST/X-SECURITY-TOKEN missing in headers.")
            return False

        self.logger.info("✅ Session created (accountId=%s)", self.account_id)
        return True

    def _auth_headers(self) -> Dict[str, str]:
        if not self.cst or not self.x_security_token:
            raise RuntimeError("Missing session tokens (CST / X-SECURITY-TOKEN)")
        return {
            "CST": self.cst,
            "X-SECURITY-TOKEN": self.x_security_token,
            "Accept": "application/json",
        }

    # ---------------- markets / epic resolver ----------------
    def markets_search(self, search_term: str) -> List[Dict[str, Any]]:
        """
        GET /api/v1/markets?searchTerm=...
        returns list in json["markets"]
        """
        url = f"{self.base_url}/api/v1/markets"
        params = {"searchTerm": search_term}
        r = self._session.get(url, headers=self._auth_headers(), params=params, timeout=20)
        r.raise_for_status()
        data = r.json() or {}
        return data.get("markets", []) or []

    def resolve_epic(self, query: str, prefer_types: Optional[List[str]] = None) -> Optional[str]:
        """Resolve a human query/symbol into a Capital.com EPIC.
        FX_VARIANTS_PATCH_v1: tolerant for FX symbols like USDJPY -> USD/JPY variants.
        """
        q0 = str(query or "").strip()

        # Schnell-Lookup: bekannte EPICs direkt zurückgeben (kein API-Call nötig)
        q_upper = q0.upper().replace(" ", "").replace("-", "").replace("_", "")
        if q_upper in KNOWN_EPICS:
            self.logger.info("✅ KNOWN_EPIC: %r → %r", q0, KNOWN_EPICS[q_upper])
            return KNOWN_EPICS[q_upper]

        variants = [q0] if q0 else []
        u = q0.upper().replace(" ", "").replace("-", "").replace("_", "")
        if u and len(u) == 6 and u.isalpha() and "/" not in q0:
            a, b = u[:3], u[3:]
            variants = [q0, u, f"{a}/{b}", f"{a} {b}", f"{a}-{b}", f"{a}{b}"]
        if u in ("DOLLARINDEX", "USDOLLARINDEX"):
            variants = [q0, "USDX", "DXY", "US Dollar Index", "Dollar Index"]
        seen = set()
        variants = [v for v in variants if v and not (v in seen or seen.add(v))]

        def _resolve_once(q: str):
            # run original resolve logic, but with query overwritten
            query = q  # shadow outer 'query' name for original body compatibility
            query = (query or "").strip()
            if not query:
                return None
    
            # Versuche auch mit Slash-Version (EUR/USD statt EURUSD)
            variants = [query]
            if "/" not in query:
                variants.append(query[:3] + "/" + query[3:])  # z.B. EURUSD → EUR/USD
            if "-" not in query:
                variants.append(query[:3] + "-" + query[3:])  # z.B. GBPUSD → GBP-USD
    
            best_epic   = None
            best_score  = -1
            best_market: Optional[Dict[str, Any]] = None  # FIX: Market-Objekt mitführen

            for variant in variants:
                try:
                    markets = self.markets_search(variant)

                    try:
                        if markets:
                            top_markets = [(m.get("epic"), m.get("symbol"), m.get("instrumentName"),
                                           m.get("instrumentType")) for m in markets[:10]]
                            self.logger.debug("TOP MARKETS für '%s': %s", variant, top_markets)
                    except Exception:
                        pass

                    if not markets:
                        continue

                    if prefer_types:
                        filtered = [m for m in markets if m.get("instrumentType") in prefer_types]
                        if filtered:
                            markets = filtered

                    # EPIC_FALLBACK_V1
                    try:
                        for m in markets:
                            ep = str(m.get("epic", "")).strip()
                            it = str(m.get("instrumentType", "")).strip()
                            if not ep:
                                continue
                            if prefer_types and it and (it not in prefer_types):
                                continue
                            if it == "CURRENCIES":
                                return ep
                    except Exception:
                        pass

                    q = query.lower()

                    def score(m: Dict[str, Any]) -> int:
                        epic      = str(m.get("epic", "")).strip()
                        sym       = str(m.get("symbol", "")).strip()
                        name      = str(m.get("instrumentName", "")).strip()
                        inst_type = str(m.get("instrumentType", "")).strip()
                        epic_l = epic.lower(); sym_l = sym.lower()
                        name_l = name.lower(); epic_u = epic.upper()
                        s = 0
                        s += 50 if looks_like_real_epic(epic, inst_type) else -50
                        try:
                            if inst_type == "CURRENCIES": s += 20
                        except Exception:
                            pass
                        if "spot" in name_l or "fx" in name_l: s += 10
                        if _is_spot_like_epic(epic_u):  s += 120
                        if _is_expiry_epic(epic_u):     s -= 500
                        if _has_digits(epic_u):         s -= 200
                        if prefer_types and inst_type in prefer_types: s += 40
                        if sym_l == q:          s += 40
                        if q and q in sym_l:    s += 10
                        if q and q in name_l:   s += 5
                        if q and q in epic_l:   s += 8
                        try:
                            if int(m.get("delayTime", 0)) == 0: s += 3
                        except Exception:
                            pass
                        return s

                    markets.sort(key=score, reverse=True)
                    if markets:
                        candidate_epic  = (markets[0].get("epic") or "").strip()
                        candidate_score = score(markets[0])
                        if candidate_score > best_score:
                            best_score  = candidate_score
                            best_epic   = candidate_epic
                            best_market = markets[0]  # FIX: merken, kein erneuter API-Call nötig

                except Exception as e:
                    self.logger.debug("Fehler bei Suche mit '%s': %s", variant, e)
                    continue

            if best_epic and best_score > 0:
                # FIX: Validation nutzt bereits vorhandenes best_market – kein erneuter API-Call
                if best_market is not None:
                    best_type = str(best_market.get("instrumentType", "")).strip()
                    if looks_like_real_epic(best_epic, best_type):
                        self.logger.info("✅ Resolved %r → %s (Score: %d)", query, best_epic, best_score)
                        return best_epic
                    else:
                        self.logger.warning("❌ Beste EPIC %r nicht als 'real' akzeptiert (type=%s)",
                                            best_epic, best_type)
                        return None
                return best_epic  # Fallback

            self.logger.warning("❌ Kein EPIC gefunden für %r", query)
            return None
    

        # EPIC_THROTTLE_CACHE_v1
        # Avoid hammering Capital market search endpoint (prevents 429 + app kill)
        import time
        from requests import HTTPError

        # in-memory cache on provider instance
        if not hasattr(self, "_epic_cache"):
            self._epic_cache = {}
        if not hasattr(self, "_epic_last_call_ts"):
            self._epic_last_call_ts = 0.0

        cache_key = (q0, tuple(variants), tuple(prefer_types or []))
        if cache_key in self._epic_cache:
            return self._epic_cache[cache_key]

        def _throttle(min_delay=0.35):
            now = time.monotonic()
            dt = now - float(getattr(self, "_epic_last_call_ts", 0.0))
            if dt < min_delay:
                time.sleep(min_delay - dt)
            self._epic_last_call_ts = time.monotonic()
        for q in variants:
            try:
                # EPIC_429_BACKOFF_v1
                _throttle()
                try:
                    epic = _resolve_once(q)
                except HTTPError as e:
                    resp = getattr(e, "response", None)
                    code = getattr(resp, "status_code", None)
                    if code == 429:
                        # backoff and retry once
                        time.sleep(1.2)
                        _throttle(min_delay=0.6)
                        epic = _resolve_once(q)
                    else:
                        raise

            except Exception as e:
                self.logger.warning("resolve_epic failed for %r: %s", q, e)
                continue
            if epic:
                # FIX: LRU-Limit – Cache auf max 200 Einträge begrenzen
                if len(self._epic_cache) >= 200:
                    del self._epic_cache[next(iter(self._epic_cache))]
                self._epic_cache[cache_key] = epic
                return epic
        # None ebenfalls cachen (mit Limit)
        if len(self._epic_cache) >= 200:
            del self._epic_cache[next(iter(self._epic_cache))]
        self._epic_cache[cache_key] = None
        self.logger.error("❌ Kein EPIC gefunden für %r (variants=%r)", q0, variants)
        return None
    def resolve_default_watchlist_epics(self) -> List[str]:
        """
        Your requested list:
          EUR/USD, GBP/USD, AUD/USD, NZD/USD,
          USD/JPY, USD/CHF, USD/CAD,
          GOLD, Silver, Oil, Dollar Index
        """
        targets: List[Tuple[str, List[str]]] = [
            ("EURUSD", ["CURRENCIES"]),
            ("GBPUSD", ["CURRENCIES"]),
            ("AUDUSD", ["CURRENCIES"]),
            ("NZDUSD", ["CURRENCIES"]),
            ("USDJPY", ["CURRENCIES"]),
            ("USDCHF", ["CURRENCIES"]),
            ("USDCAD", ["CURRENCIES"]),
            ("GOLD", ["COMMODITIES"]),
            ("SILVER", ["COMMODITIES"]),
            ("OIL", ["COMMODITIES"]),
            ("DOLLAR INDEX", ["INDICES"]),
        ]

        epics: List[str] = []
        for term, types in targets:
            epic = self.resolve_epic(term, prefer_types=types)

            # fallbacks
            if not epic:
                if term == "OIL":
                    epic = self.resolve_epic("BRENT", prefer_types=["COMMODITIES"]) or \
                           self.resolve_epic("WTI", prefer_types=["COMMODITIES"])
                elif term == "DOLLAR INDEX":
                    epic = self.resolve_epic("USDX", prefer_types=["INDICES"]) or \
                           self.resolve_epic("DXY", prefer_types=["INDICES"])

            if epic:
                epics.append(epic)
                self.logger.info("✅ Watchlist: %s → %s", term, epic)
            else:
                self.logger.warning("❗ Kein EPIC für %r", term)

        # dedupe, keep order
        return list(dict.fromkeys(epics))

    # ---------------- historical prices ----------------
    def get_historical_data(
        self,
        epic_or_query: str,
        resolution: str = "DAY",
        days: int = 30,
        max_points: int = 1000,
        allow_fallback_without_range: bool = True,
        from_dt: Optional[datetime] = None,
        to_dt:   Optional[datetime] = None,
    ) -> Optional[pd.DataFrame]:
        """
        GET /api/v1/prices/{epic}

        Robust behaviour:
        1) Resolve EPIC if input is not an epic (EURUSD, gold, etc.)
        2) Try multiple range formats (date-only first, then datetime)
        3) If all range attempts fail -> retry without from/to (only max + resolution)
        """
        epic_or_query = (epic_or_query or "").strip()
        if not epic_or_query:
            return None

        # Resolve epic
        resolved = self.resolve_epic(
            epic_or_query,
            prefer_types=["CURRENCIES", "COMMODITIES", "INDICES"]
        )
        
        self.logger.debug("resolve: query=%r -> resolved=%r", epic_or_query, resolved)
        
        if not resolved:
            self.logger.error("❌ Kein EPIC für %r. Aborting prices request.", epic_or_query)
            return None

        epic = resolved
        url = f"{self.base_url}/api/v1/prices/{epic}"

        # Max Points auf 1000 begrenzen (API-Limit)
        max_points = min(int(max_points), 1000)

        # Resolution in Minuten umrechnen
        resolution_multiplier = {
            "MINUTE": 1,
            "MINUTE_5": 5,
            "MINUTE_15": 15,
            "MINUTE_30": 30,
            "HOUR": 60,
            "HOUR_4": 240,
            "DAY": 1440,
            "WEEK": 10080,
        }
        
        resolution_minutes = resolution_multiplier.get(resolution, 1440)
        
        # Einfache Tage-Berechnung - keinen künstlichen Aufbläher
        adjusted_days = int(days)

        def parse_df(payload: Dict[str, Any]) -> Optional[pd.DataFrame]:
            prices = (payload or {}).get("prices", []) or []

            total_prices = len(prices)
            missing_ts = 0
            missing_price_obj = 0
            missing_value = 0
            parse_errors = 0

            if not prices:
                self.logger.warning(f"⚠️ PARSE_REPORT: epic={epic} no prices returned")
                return None

            def _px(d: Any) -> float:
                if not isinstance(d, dict):
                    return 0.0
                v = d.get("bid")
                if v is None:
                    v = d.get("ask")
                if v is None:
                    v = d.get("ofr")
                if v is None:
                    v = d.get("mid")
                try:
                    return float(v)
                except Exception:
                    return 0.0

            rows = []

            for p in prices:
                try:
                    ts = p.get("snapshotTimeUTC") or p.get("snapshotTime")
                    if not ts:
                        missing_ts += 1
                        continue

                    open_price = p.get("openPrice")
                    high_price = p.get("highPrice")
                    low_price = p.get("lowPrice")
                    close_price = p.get("closePrice")

                    if not all([open_price, high_price, low_price, close_price]):
                        missing_price_obj += 1
                        continue

                    o = _px(open_price)
                    h = _px(high_price)
                    l = _px(low_price)
                    c = _px(close_price)

                    if o == 0 and h == 0 and l == 0 and c == 0:
                        missing_value += 1

                    rows.append(
                        {
                            "timestamp": pd.to_datetime(ts),
                            "open": o,
                            "high": h,
                            "low": l,
                            "close": c,
                            "volume": int(p.get("lastTradedVolume", 0) or 0),
                        }
                    )

                except Exception:
                    parse_errors += 1
                    continue

            if not rows:
                self.logger.warning(
                    f"⚠️ PARSE_REPORT: epic={epic} total={total_prices} "
                    f"missing_ts={missing_ts} missing_price_obj={missing_price_obj} "
                    f"missing_value={missing_value} parse_errors={parse_errors} "
                    f"→ NO VALID ROWS"
                )
                return None

            df = pd.DataFrame(rows)
            df.set_index("timestamp", inplace=True)
            df.sort_index(inplace=True)

            close_min = float(df["close"].min())
            close_max = float(df["close"].max())
            nunique = int(df["close"].nunique())

            # Nur warnen wenn Datenverlust signifikant (>5% Zeilen verloren)
            _loss = (missing_ts + missing_price_obj + missing_value + parse_errors)
            _log_fn = self.logger.warning if (_loss > max(1, total_prices * 0.05)) else self.logger.info
            _log_fn(
                f"📊 PARSE_REPORT: epic={epic} total_api={total_prices} "
                f"valid_rows={len(df)} missing_ts={missing_ts} "
                f"missing_price_obj={missing_price_obj} "
                f"zero_ohlc={missing_value} parse_errors={parse_errors} "
                f"close_min={close_min} close_max={close_max} nunique={nunique}"
            )

            return df

        # --- Try #1: range variants (date-only first, then datetime) ---
        # from_dt/to_dt (aus fetch_candles) übersteuern die days-Berechnung,
        # damit Zoom auf historische Bereiche den richtigen Zeitraum trifft.
        if from_dt is not None and to_dt is not None:
            end_utc   = to_dt.replace(microsecond=0)
            start_utc = from_dt.replace(microsecond=0)
        elif from_dt is not None:
            end_utc   = datetime.utcnow().replace(microsecond=0)
            start_utc = from_dt.replace(microsecond=0)
        else:
            end_utc   = datetime.utcnow().replace(microsecond=0)
            start_utc = (end_utc - timedelta(days=int(adjusted_days))).replace(microsecond=0)

        params_range_date_only = {
            "resolution": resolution,
            "max": int(max_points),
            "from": start_utc.strftime("%Y-%m-%d"),
            "to": end_utc.strftime("%Y-%m-%d"),
        }

        params_range_datetime = {
            "resolution": resolution,
            "max": int(max_points),
            "from": _fmt_capital_datetime_utc(start_utc),
            "to": _fmt_capital_datetime_utc(end_utc),
        }

        range_attempts = [
            ("date-only", params_range_date_only),
            ("datetime", params_range_datetime),
        ]

        df = None
        r = None

        for label, params_try in range_attempts:
            try:
                self.logger.debug("📡 prices(%s) epic=%s params=%s", label, epic, params_try)
                r = self._session.get(url, headers=self._auth_headers(), params=params_try, timeout=30)
                self.logger.debug("HTTP prices(%s) status=%s len=%s epic=%s", label, r.status_code, len(r.text or ""), epic)

                # Session abgelaufen → automatisch neu anmelden (Capital gibt 401 oder 403)
                if r.status_code in (401, 403):
                    self.logger.warning("⚠️ Session abgelaufen (%s) – versuche Re-Login...", r.status_code)
                    if self._create_session():
                        r = self._session.get(url, headers=self._auth_headers(), params=params_try, timeout=30)
                        self.logger.debug("HTTP nach Re-Login: status=%s", r.status_code)
                    else:
                        self.logger.error("❌ Re-Login fehlgeschlagen")
                        break

                if r.status_code == 200:
                    df = parse_df(r.json() or {})
                    if df is not None and len(df) > 0:
                        return df

                body = (r.text or "")
                if r.status_code == 400 and "error.invalid.daterange" in body:
                    self.logger.warning("⚠️ prices(%s) invalid.daterange → try next variant", label)
                    continue

                break

            except Exception as e:
                self.logger.error("❌ prices(%s) request error: %s", label, e)
                break

        # Fallback for invalid daterange or empty data
        if allow_fallback_without_range:
            # Fallback-Strategien mit max <= 1000
            fallback_strategies = [
                {"resolution": resolution, "max": max_points},      # max_points ist bereits <=1000
                {"resolution": resolution, "max": 1000},           # safe default
            ]
            
            for idx, params_fb in enumerate(fallback_strategies):
                try:
                    self.logger.info("⚠️ Fallback Versuch %d: epic=%s params=%s", idx+1, epic, params_fb)
                    r2 = self._session.get(url, headers=self._auth_headers(), params=params_fb, timeout=30)
                    self.logger.debug("HTTP fallback status=%s len=%s epic=%s", r2.status_code, len(r2.text or ""), epic)
                except Exception as e:
                    self.logger.error("❌ fallback request %d error: %s", idx+1, e)
                    continue

                if r2.status_code in (401, 403):
                    self.logger.warning("⚠️ Session abgelaufen (%s) im Fallback – Re-Login...", r2.status_code)
                    if self._create_session():
                        r2 = self._session.get(url, headers=self._auth_headers(), params=params_fb, timeout=30)
                    else:
                        self.logger.error("❌ Re-Login fehlgeschlagen (Fallback)")
                        break

                if r2.status_code == 200:
                    try:
                        df_fb = parse_df(r2.json() or {})
                        if df_fb is not None and len(df_fb) > 0:
                            return df_fb
                    except Exception as e:
                        self.logger.error("❌ fallback parse %d error: %s", idx+1, e)
                        continue
                else:
                    self.logger.debug("HTTP fallback body head: %s", (r2.text or "")[:300])

            self.logger.error(f"❌ Alle Fallback-Versuche fehlgeschlagen für {epic}")
            return None

        self.logger.error("❌ prices error: %s %s", r.status_code, (r.text or "")[:400])
        return None

    # ---------------- live streaming ----------------
    def start_live_stream(self, epics: Optional[List[str]] = None) -> bool:
        # WS_LIFECYCLE_GUARD_V1: stop previous websocket before creating a new one
        try:
            if getattr(self, 'ws', None) is not None:
                self.stop_live_stream()
        except Exception:
            pass
        if not self.cst or not self.x_security_token:
            self.logger.error("❌ Missing session tokens")
            return False

        if self.ws:
            # already running
            return True

        self.ws = CapitalWebSocket(
            self.cst, self.x_security_token, self.api_key, self.stream_endpoint,
            token_refresh_callback=self._refresh_ws_tokens,  # FIX: keeps tokens fresh on reconnect
        )
        self.ws.price_updated.connect(self._on_ws_quote)
        self.ws.connection_status.connect(self._on_ws_status)
        self.ws.error.connect(self._on_ws_error)

        self.ws.start()

        if epics:
            for e in epics:
                self.ws.subscribe(e)

        return True

    def start_live_watchlist_stream(self, epics=None, on_price_update=None) -> bool:  # FIX_DUP_START_LIVE_STREAM_V1
        if on_price_update is not None:
            if not hasattr(self, "price_callbacks"):
                self.price_callbacks = []
            self.price_callbacks.append(on_price_update)
        # FIX: übergebene epics verwenden wenn vorhanden, sonst Default-Watchlist auflösen
        if not epics:
            epics = self.resolve_default_watchlist_epics()
            self.logger.info("✅ Watchlist EPICs (%d): %s", len(epics), epics)
        else:
            self.logger.info("✅ Custom EPICs (%d): %s", len(epics), epics)
        return self.start_live_stream(epics)

    def _refresh_ws_tokens(self) -> Optional[Tuple[str, str]]:
        """
        Called by CapitalWebSocket before every (re)connect.
        Re-logs in if needed and returns fresh (cst, x_security_token).
        """
        # Try a lightweight session ping first (GET /api/v1/session)
        try:
            url = f"{self.base_url}/api/v1/session"
            r = self._session.get(url, headers=self._auth_headers(), timeout=10)
            if r.status_code == 200:
                # Tokens still valid — Capital may rotate them in response headers
                new_cst = r.headers.get("CST") or self.cst
                new_tok = r.headers.get("X-SECURITY-TOKEN") or self.x_security_token
                self.cst = new_cst
                self.x_security_token = new_tok
                self.logger.info("🔑 Session still valid, tokens refreshed")
                return (self.cst, self.x_security_token)
        except Exception as e:
            self.logger.warning("⚠️ Session ping failed: %s – will re-login", e)

        # Full re-login
        if self._create_session():
            self.logger.info("🔑 Re-login successful, new tokens obtained")
            return (self.cst, self.x_security_token)

        self.logger.error("❌ Re-login failed in _refresh_ws_tokens")
        return None

    def stop_live_stream(self) -> None:
        # STOP_WS_ROBUST_V1
        ws = getattr(self, 'ws', None)
        if ws is None:
            return
        try:
            # best-effort disconnect signals (avoid callbacks after stop)
            try:
                ws.price_updated.disconnect()
            except Exception:
                pass
            try:
                ws.connection_status.disconnect()
            except Exception:
                pass
            try:
                ws.error.disconnect()
            except Exception:
                pass
        except Exception:
            pass
        try:
            ws.stop()
        except Exception:
            pass
        try:
            ws.deleteLater()
        except Exception:
            pass
        self.ws = None
        # FIX: removed dead code (self.ws was already None, second stop() never ran)

    def poll_price_updates(self, max_items: int = 200) -> None:
        """
        Kompatibilitäts-Methode für MainWindow._poll_capital_prices().
        Live-Quotes kommen direkt via WebSocket-Signal (_on_ws_quote),
        kein manuelles Polling nötig.
        """
        pass

    def subscribe_live(self, epic_or_query: str) -> bool:
        if not self.ws:
            return False
        epic = self.resolve_epic(epic_or_query, prefer_types=["CURRENCIES", "COMMODITIES", "INDICES"]) or epic_or_query
        self.ws.subscribe(epic)
        return True

    def unsubscribe_live(self, epic_or_query: str) -> bool:
        if not self.ws:
            return False
        epic = self.resolve_epic(epic_or_query, prefer_types=["CURRENCIES", "COMMODITIES", "INDICES"]) or epic_or_query
        self.ws.unsubscribe(epic)
        return True

    # ---------------- ws event handlers ----------------
    def _on_ws_quote(self, epic: str, bid: float, offer: float, timestamp: datetime) -> None:
        q = Quote(epic=epic, bid=bid, offer=offer, timestamp=timestamp)
        self.live_price_cache[epic] = q
        self.live_quote.emit(epic, bid, offer, timestamp)

    def _on_ws_status(self, connected: bool) -> None:
        self.ws_connected.emit(connected)
        if connected:
            self.logger.info("🌐 Live-Stream verbunden")
        else:
            self.logger.warning("🌐 Live-Stream getrennt")

    def _on_ws_error(self, msg: str) -> None:
        self.ws_error.emit(msg)
        self.logger.error("🌐 WS Fehler: %s", msg)

    # ==================================================================
    # ACCOUNT — Kontostand, Equity, verfügbare Margin
    # ==================================================================

    def get_account_info(self) -> Optional[Dict[str, Any]]:
        """GET /api/v1/accounts — Balance, Equity, freie Margin."""
        try:
            url  = f"{self.base_url}/api/v1/accounts"
            resp = requests.get(url, headers=self._auth_headers(), timeout=10)
            resp.raise_for_status()
            accounts = resp.json().get("accounts", [])
            if not accounts:
                return None
            acc = next((a for a in accounts if a.get("preferred")), accounts[0])
            bal = acc.get("balance", {})
            return {
                "account_id":   acc.get("accountId",   ""),
                "account_name": acc.get("accountName", ""),
                "balance":      float(bal.get("balance",   0)),
                "deposit":      float(bal.get("deposit",   0)),
                "pnl":          float(bal.get("pnl",       0)),
                "available":    float(bal.get("available", 0)),
            }
        except Exception as e:
            self.logger.error("get_account_info fehlgeschlagen: %s", e)
            return None

    def get_account_equity(self) -> Optional[Dict[str, Any]]:
        """
        Berechnet vollständige Konto-Übersicht:
        Balance, Equity, Margin (verwendet), Free Margin, Margin %.
        """
        info      = self.get_account_info()
        positions = self.get_positions()
        if info is None:
            return None

        balance    = info.get("balance",   0.0)
        available  = info.get("available", 0.0)
        daily_pnl  = info.get("pnl",       0.0)

        # Unrealisierter P&L aller Positionen
        unrealised = sum(
            float(p.get("position", {}).get("unrealisedPnl", 0))
            for p in (positions or [])
        )
        equity = balance + unrealised

        # Margin = Equity - Free Margin (available = freie Margin bei Capital.com)
        # Capital.com "available" = freie Margin die noch für neue Trades nutzbar ist
        margin_used = max(0.0, equity - available)
        margin_pct  = (margin_used / equity * 100.0) if equity > 0 else 0.0

        return {
            "balance":      balance,
            "equity":       equity,
            "unrealised":   unrealised,
            "available":    available,
            "margin":       margin_used,
            "free_margin":  available,
            "margin_pct":   margin_pct,
            "daily_pnl":    daily_pnl,
        }

    def get_account_preferences(self) -> Optional[Dict[str, Any]]:
        """
        GET /api/v1/accounts/preferences
        Gibt Leverage-Einstellungen und Hedging-Modus zurück.
        """
        try:
            url  = f"{self.base_url}/api/v1/accounts/preferences"
            resp = requests.get(url, headers=self._auth_headers(), timeout=10)
            resp.raise_for_status()
            data = resp.json()
            return {
                "hedging_mode": data.get("hedgingMode", False),
                "leverages":    data.get("leverages",   []),
            }
        except Exception as e:
            self.logger.error("get_account_preferences fehlgeschlagen: %s", e)
            return None

    def calculate_required_margin(self, epic: str, size: float,
                                   direction: str = "BUY") -> Optional[float]:
        """
        Berechnet die benötigte Margin für eine neue Position.
        Formel: Margin = (Preis × Lots × ContractSize) / Leverage
        Gibt benötigte Margin in USD zurück oder None bei Fehler.
        """
        try:
            # Aktuellen Preis holen
            url  = f"{self.base_url}/api/v1/markets/{epic}"
            resp = requests.get(url, headers=self._auth_headers(), timeout=10)
            resp.raise_for_status()
            market = resp.json()

            instrument   = market.get("instrument",   {})
            dealing_rule = market.get("dealingRules", {})
            snapshot     = market.get("snapshot",     {})

            # Preis
            price = float(snapshot.get("bid", 0) if direction == "SELL"
                          else snapshot.get("offer", 0))
            if price <= 0:
                return None

            # Lot-Größe (contractSize)
            contract_size = float(instrument.get("lotSize", 1))

            # Leverage
            margin_factor = float(dealing_rule.get("marginFactor", {}).get("value", 1))
            if margin_factor <= 0:
                margin_factor = 0.01  # 1% default

            required = price * size * contract_size * margin_factor
            return round(required, 2)

        except Exception as e:
            self.logger.error("calculate_required_margin fehlgeschlagen: %s", e)
            return None

    # ==================================================================
    # POSITIONEN — abrufen / schließen / ändern
    # ==================================================================

    def get_positions(self) -> Optional[List[Dict[str, Any]]]:
        """GET /api/v1/positions — alle offenen Positionen."""
        try:
            url  = f"{self.base_url}/api/v1/positions"
            resp = requests.get(url, headers=self._auth_headers(), timeout=10)
            resp.raise_for_status()
            return resp.json().get("positions", [])
        except Exception as e:
            self.logger.error("get_positions fehlgeschlagen: %s", e)
            return None

    def close_position(self, deal_id: str) -> bool:
        """DELETE /api/v1/positions/{dealId} — Position schließen."""
        try:
            url  = f"{self.base_url}/api/v1/positions/{deal_id}"
            resp = requests.delete(url, headers=self._auth_headers(), timeout=10)
            resp.raise_for_status()
            ref = resp.json().get("dealReference", "")
            self.logger.info("✅ Position geschlossen: dealRef=%s", ref)
            return True
        except Exception as e:
            self.logger.error("close_position fehlgeschlagen: %s", e)
            return False

    def update_position(self, deal_id: str,
                        stop_level: Optional[float] = None,
                        profit_level: Optional[float] = None) -> bool:
        """PUT /api/v1/positions/{dealId} — SL/TP ändern."""
        body: Dict[str, Any] = {}
        if stop_level   is not None:
            body["stopLevel"]   = stop_level
        if profit_level is not None:
            body["profitLevel"] = profit_level
        if not body:
            return False
        try:
            url  = f"{self.base_url}/api/v1/positions/{deal_id}"
            resp = requests.put(
                url, headers=self._auth_headers(), json=body, timeout=10)
            resp.raise_for_status()
            self.logger.info("✅ Position geändert: %s → %s", deal_id, body)
            return True
        except Exception as e:
            self.logger.error("update_position fehlgeschlagen: %s", e)
            return False

    # ==================================================================
    # ORDERS — aufgeben / löschen
    # ==================================================================

    def place_order(self, order: Dict[str, Any]) -> Optional[str]:
        """
        POST /api/v1/positions  (Market-Order)
        POST /api/v1/workingorders  (Limit/Stop-Order)

        order = {
            'side':        'buy' | 'sell',
            'symbol':      'EURUSD',
            'size':        0.10,
            'sl':          float | None,
            'tp':          float | None,
            'order_type':  'market' | 'limit' | 'stop',
            'limit_price': float | None,
        }
        Gibt dealReference zurück oder None bei Fehler.
        """
        try:
            epic = self.resolve_epic(order["symbol"])
            if not epic:
                self.logger.error("place_order: Epic nicht gefunden für %s",
                                  order["symbol"])
                return None

            direction  = order["side"].upper()
            size       = float(order["size"])
            order_type = order.get("order_type", "market").lower()

            body: Dict[str, Any] = {
                "epic":      epic,
                "direction": direction,
                "size":      str(size),
            }
            if order.get("sl"):
                body["stopLevel"]   = float(order["sl"])
            if order.get("tp"):
                body["profitLevel"] = float(order["tp"])

            if order_type == "market":
                url = f"{self.base_url}/api/v1/positions"
            else:
                url = f"{self.base_url}/api/v1/workingorders"
                body["level"]        = float(order.get("limit_price", 0))
                body["type"]         = "LIMIT" if order_type == "limit" else "STOP"
                body["goodTillTime"] = "GTC"

            resp = requests.post(
                url, headers=self._auth_headers(), json=body, timeout=10)
            resp.raise_for_status()
            deal_ref = resp.json().get("dealReference", "")
            self.logger.info("✅ Order: %s %s %s → dealRef=%s",
                             direction, size, epic, deal_ref)
            return deal_ref
        except Exception as e:
            self.logger.error("place_order fehlgeschlagen: %s", e)
            return None

    def confirm_order(self, deal_reference: str) -> Optional[Dict[str, Any]]:
        """GET /api/v1/confirms/{dealReference} — Order-Status prüfen."""
        try:
            url  = f"{self.base_url}/api/v1/confirms/{deal_reference}"
            resp = requests.get(url, headers=self._auth_headers(), timeout=10)
            resp.raise_for_status()
            return resp.json()
        except Exception as e:
            self.logger.error("confirm_order fehlgeschlagen: %s", e)
            return None

    # ==================================================================
    # WORKING ORDERS — Pending Orders
    # ==================================================================

    def get_working_orders(self) -> Optional[List[Dict[str, Any]]]:
        """GET /api/v1/workingorders — alle Pending Orders."""
        try:
            url  = f"{self.base_url}/api/v1/workingorders"
            resp = requests.get(url, headers=self._auth_headers(), timeout=10)
            resp.raise_for_status()
            return resp.json().get("workingOrders", [])
        except Exception as e:
            self.logger.error("get_working_orders fehlgeschlagen: %s", e)
            return None

    def delete_working_order(self, deal_id: str) -> bool:
        """DELETE /api/v1/workingorders/{dealId} — Pending Order löschen."""
        try:
            url  = f"{self.base_url}/api/v1/workingorders/{deal_id}"
            resp = requests.delete(url, headers=self._auth_headers(), timeout=10)
            resp.raise_for_status()
            self.logger.info("✅ Working Order gelöscht: %s", deal_id)
            return True
        except Exception as e:
            self.logger.error("delete_working_order fehlgeschlagen: %s", e)
            return False

    # ==================================================================
    # TRADE HISTORY
    # ==================================================================

    def get_trade_history(self, max_results: int = 50) -> Optional[List[Dict[str, Any]]]:
        """GET /api/v1/history/activity — abgeschlossene Trades."""
        try:
            url    = f"{self.base_url}/api/v1/history/activity"
            params = {"lastPeriod": 86400, "pageSize": max_results}
            resp   = requests.get(
                url, headers=self._auth_headers(), params=params, timeout=10)
            resp.raise_for_status()
            return resp.json().get("activities", [])
        except Exception as e:
            self.logger.error("get_trade_history fehlgeschlagen: %s", e)
            return None

    def get_daily_stats(self) -> Dict[str, Any]:
        """
        Berechnet Tages-Statistiken aus abgeschlossenen Trades:
        - trades_today:  Anzahl Trades heute
        - wins / losses: Gewinn- und Verlust-Trades
        - win_rate:      Gewinnquote in %
        - total_pnl:     Gesamt P&L heute ($)
        - total_pips:    Gesamt Pips heute
        - avg_win:       Durchschnittlicher Gewinn ($)
        - avg_loss:      Durchschnittlicher Verlust ($)
        - best_trade:    Bester Trade ($)
        - worst_trade:   Schlechtester Trade ($)
        - profit_factor: Brutto-Gewinn / Brutto-Verlust
        """
        empty = {
            "trades_today": 0, "wins": 0, "losses": 0,
            "win_rate": 0.0, "total_pnl": 0.0, "total_pips": 0.0,
            "avg_win": 0.0, "avg_loss": 0.0,
            "best_trade": 0.0, "worst_trade": 0.0, "profit_factor": 0.0,
        }
        try:
            activities = self.get_trade_history(max_results=200) or []

            # Nur POSITION_CLOSED Events von heute
            from datetime import datetime, timezone
            today = datetime.now(timezone.utc).date()
            closed = []
            for act in activities:
                if act.get("type") != "POSITION_CLOSED":
                    continue
                date_str = act.get("date", "")
                try:
                    act_date = datetime.fromisoformat(
                        date_str.replace("Z", "+00:00")).date()
                    if act_date != today:
                        continue
                except Exception:
                    continue
                details = act.get("details", {})
                pnl = float(details.get("profitAndLoss", 0))
                closed.append({
                    "pnl":        pnl,
                    "size":       float(details.get("size", 0)),
                    "open_level": float(details.get("openLevel",  0)),
                    "close_level":float(details.get("closeLevel", 0)),
                    "direction":  details.get("direction", ""),
                })

            if not closed:
                return empty

            wins   = [t for t in closed if t["pnl"] > 0]
            losses = [t for t in closed if t["pnl"] < 0]

            total_pnl    = sum(t["pnl"] for t in closed)
            gross_win    = sum(t["pnl"] for t in wins)
            gross_loss   = abs(sum(t["pnl"] for t in losses))
            profit_factor = (gross_win / gross_loss) if gross_loss > 0 else 0.0

            # Pips berechnen (vereinfacht: Preisdifferenz * 10000 für Forex)
            total_pips = 0.0
            for t in closed:
                diff = abs(t["close_level"] - t["open_level"])
                # Grobe Erkennung: Forex (< 10) vs. andere
                if t["open_level"] < 10:
                    total_pips += diff * 10000
                else:
                    total_pips += diff

            return {
                "trades_today":  len(closed),
                "wins":          len(wins),
                "losses":        len(losses),
                "win_rate":      len(wins) / len(closed) * 100 if closed else 0.0,
                "total_pnl":     total_pnl,
                "total_pips":    round(total_pips, 1),
                "avg_win":       gross_win   / len(wins)   if wins   else 0.0,
                "avg_loss":      gross_loss  / len(losses) if losses else 0.0,
                "best_trade":    max((t["pnl"] for t in closed), default=0.0),
                "worst_trade":   min((t["pnl"] for t in closed), default=0.0),
                "profit_factor": round(profit_factor, 2),
            }
        except Exception as e:
            self.logger.error("get_daily_stats fehlgeschlagen: %s", e)
            return empty


# ------------------------------------------------------------
# Hardcoded credentials — nur für eigenen PC, nicht committen!
# ------------------------------------------------------------
_CAPITAL_API_KEY  = "RnQCXyUsvJtYwIdC"       # <-- eintragen
_CAPITAL_LOGIN    = "Teghlat1990@hotmail.de"         # <-- eintragen
_CAPITAL_PASSWORD = "Achy123456!"       # <-- eintragen
_CAPITAL_DEMO     = False                       # Live-Account


# ------------------------------------------------------------
# Auto-Connect Singleton
# Beim ersten Import wird automatisch eine Verbindung hergestellt.
# Danach immer get_capital_provider() verwenden.
# ------------------------------------------------------------
_provider_instance: Optional[CapitalProvider] = None


def get_capital_provider() -> Optional[CapitalProvider]:
    """
    Gibt die globale CapitalProvider-Instanz zurück.
    Beim ersten Aufruf wird automatisch eine Session erstellt
    und der Live-Stream gestartet.

    Verwendung in main_window.py::

        from capital_provider import get_capital_provider
        provider = get_capital_provider()
        if provider:
            chart.market_data_provider = provider
    """
    global _provider_instance
    if _provider_instance is not None:
        return _provider_instance

    logger = logging.getLogger(__name__)

    if not _CAPITAL_API_KEY or _CAPITAL_API_KEY == "DEIN_API_KEY_HIER":
        logger.error("❌ Capital.com Credentials nicht eingetragen (capital_provider.py)")
        return None

    try:
        logger.info("🔌 Auto-Connect Capital.com (Live)…")
        _provider_instance = CapitalProvider(
            api_key=_CAPITAL_API_KEY,
            login=_CAPITAL_LOGIN,
            password=_CAPITAL_PASSWORD,
            demo=_CAPITAL_DEMO,
        )
        logger.info("✅ Capital.com verbunden")
    except Exception as e:
        logger.error("❌ Capital.com Auto-Connect fehlgeschlagen: %s", e)
        _provider_instance = None

    return _provider_instance


# ------------------------------------------------------------
# Optional quick local test
# ------------------------------------------------------------
if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    p = get_capital_provider()
    if p:
        df = p.get_historical_data("EURUSD", resolution="DAY", days=30, max_points=300)
        if df is not None and CAPITAL_DEBUG:
            print(df.tail())
        p.start_live_watchlist_stream()
        try:
            while True:
                time.sleep(2)
                if p.live_price_cache and CAPITAL_DEBUG:
                    for epic, q in list(p.live_price_cache.items())[:5]:
                        print(epic, q.bid, q.offer, q.timestamp)
        except KeyboardInterrupt:
            p.stop_live_stream()

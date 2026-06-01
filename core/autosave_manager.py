"""
core/autosave_manager.py
-------------------------
Kapselt den gesamten Auto-Save-Zyklus:
  - Periodisches Speichern (60 s Timer)
  - Laden beim Start
  - Einmaliges Speichern beim App-Close (Race-Condition-sicher)

Vorher: ~120 Zeilen in MainWindow (_load_autosave, _save_autosave,
        _save_autosave_once, closeEvent-Logik, Timer-Setup)
Jetzt:  Eigene Klasse — vollständig testbar ohne GUI-Kontext.

Verwendung in MainWindow:
    self._autosave = AutoSaveManager(self)
    self._autosave.start()          # Timer starten
    self._autosave.load()           # Beim Start laden
    self._autosave.save_once()      # Im closeEvent aufrufen
"""

from __future__ import annotations

import json
import logging
import os
from typing import TYPE_CHECKING

from PyQt6.QtCore import QTimer

if TYPE_CHECKING:
    from ui.protocols import MainWindowProtocol

_log = logging.getLogger(__name__)

_AUTOSAVE_PATH     = os.path.expanduser("~/.wavebasis_autosave.json")
_AUTOSAVE_TMP_PATH = _AUTOSAVE_PATH + ".tmp"   # atomic write: tmp → rename
_AUTOSAVE_VERSION  = 1
_AUTOSAVE_INTERVAL_MS = 60_000


class AutoSaveManager:
    """
    Verwaltet Laden, periodisches Speichern und einmaliges Speichern beim Close.

    MainWindow muss folgendes Interface erfüllen (MainWindowProtocol):
      - charts: list[ChartView]
      - tab_widget: QTabWidget
      - analytics_widget: QWidget | None
      - bottom_bar: BottomBar | None
      - _alert_ctrl: AlertController
      - _alert_engine: AlertEngine | None
      - _loading_autosave: bool   (Flag — wird von diesem Manager gesetzt)
      - create_new_chart(title: str) -> ChartView
      - set_status(msg: str) -> None
    """

    def __init__(self, main_window: "MainWindowProtocol") -> None:
        self._mw           = main_window
        self._already_saved = False

        self._timer = QTimer()
        self._timer.setInterval(_AUTOSAVE_INTERVAL_MS)
        self._timer.timeout.connect(self.save)

    # ------------------------------------------------------------------
    # Öffentliche API
    # ------------------------------------------------------------------
    def start(self) -> None:
        """Startet den periodischen Speicher-Timer."""
        self._timer.start()

    def stop(self) -> None:
        """Stoppt den Timer (z. B. während _load_autosave oder closeEvent)."""
        self._timer.stop()

    def load(self) -> None:
        """
        Lädt den letzten Auto-Save.
        Macht nichts wenn keine Datei existiert.
        """
        if not os.path.exists(_AUTOSAVE_PATH):
            return
        try:
            with open(_AUTOSAVE_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if data.get("version") != _AUTOSAVE_VERSION:
                return
            charts_data = data.get("charts", [])
            if not charts_data:
                return
            self._restore_charts(charts_data, data)
        except Exception as e:
            _log.warning("Auto-save laden fehlgeschlagen: %s", e)

    def save(self) -> None:
        """Speichert den aktuellen Zustand sofort."""
        mw = self._mw
        try:
            charts_data = []
            for c in mw.charts:
                cd = c.to_dict()
                cd["_tab_title"] = mw.tab_widget.tabText(
                    mw.tab_widget.indexOf(c))
                charts_data.append(cd)

            current_widget = mw.tab_widget.currentWidget()
            active_index = (
                mw.charts.index(current_widget)
                if current_widget in mw.charts else 0
            )
            data = {
                "version":      _AUTOSAVE_VERSION,
                "active_index": active_index,
                "charts":       charts_data,
                "alerts":       mw._alert_ctrl.to_list() if hasattr(mw._alert_ctrl, "to_list") else [],
            }
            # Atomic write: erst in .tmp schreiben, dann umbenennen.
            # Verhindert korrupte Autosave-Datei bei Absturz während des Schreibens.
            with open(_AUTOSAVE_TMP_PATH, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            os.replace(_AUTOSAVE_TMP_PATH, _AUTOSAVE_PATH)
            _log.debug("AutoSave OK: %d Chart(s) -> %s", len(charts_data), _AUTOSAVE_PATH)
        except Exception as e:
            _log.exception("AutoSave FEHLER: %s", e)

    def save_once(self) -> None:
        """
        Speichert genau einmal — sicher gegen Doppelaufruf durch
        closeEvent + aboutToQuit.
        """
        if self._already_saved:
            return
        self._already_saved = True
        self.save()

    @staticmethod
    def autosave_exists() -> bool:
        return os.path.exists(_AUTOSAVE_PATH)

    # ------------------------------------------------------------------
    # Intern
    # ------------------------------------------------------------------
    def _restore_charts(self, charts_data: list, data: dict) -> None:
        mw = self._mw

        # Analytics-Widget merken — getattr absichert gegen fehlendes Attribut
        # wenn PatternAnalyticsWidget nicht importiert werden konnte.
        # Alle festen (nicht schließbaren) Widgets merken — sie werden
        # nach dem Restore wieder eingehängt, nicht gelöscht.
        analytics_widget = getattr(mw, "analytics_widget", None)
        mtf_widget       = getattr(mw, "mtf_widget",       None)
        backtest_widget  = getattr(mw, "backtest_widget",  None)
        trading_widget   = getattr(mw, "trading_widget",   None)
        _fixed_widgets   = {w for w in (
            analytics_widget, mtf_widget, backtest_widget, trading_widget
        ) if w is not None}

        for i in range(mw.tab_widget.count() - 1, -1, -1):
            w = mw.tab_widget.widget(i)
            mw.tab_widget.removeTab(i)
            if w not in _fixed_widgets:
                w.deleteLater()
        mw.charts.clear()

        # Timer stoppen: kein Save während des Ladens
        self.stop()

        # Charts wiederherstellen
        mw._loading_autosave = True
        try:
            for cd in charts_data:
                sym   = cd.get("symbol", "UNKNOWN").upper()
                title = cd.get("_tab_title") or sym
                chart = mw.create_new_chart(title)
                chart.from_dict(cd)
                idx = mw.tab_widget.indexOf(chart)
                if idx >= 0:
                    mw.tab_widget.setTabText(idx, title)
                if mw.bottom_bar:
                    real_sym = getattr(chart, "symbol", sym)
                    real_tf  = getattr(chart, "timeframe", "")
                    mw.bottom_bar.add_pair(
                        real_sym, make_active=False, timeframe=real_tf)
        finally:
            mw._loading_autosave = False

        # Timer wieder starten
        self.start()

        # Aktiven Tab setzen
        active = data.get("active_index", 0)
        if 0 <= active < len(mw.charts):
            chart_idx = mw.tab_widget.indexOf(mw.charts[active])
            if chart_idx >= 0:
                mw.tab_widget.setCurrentIndex(chart_idx)
        elif mw.charts:
            mw.tab_widget.setCurrentIndex(
                mw.tab_widget.indexOf(mw.charts[0]))

        # Feste Tabs wieder ans Ende hängen (Reihenfolge beibehalten)
        _fixed_tabs = [
            (analytics_widget, "📊 Pattern Analytics"),
            (mtf_widget,       "🕐 Multi-TF"),
            (backtest_widget,  "📈 Backtest"),
            (trading_widget,   "💼 Trading"),
        ]
        for widget, label in _fixed_tabs:
            if widget is not None:
                idx = mw.tab_widget.addTab(widget, label)
                mw.tab_widget.tabBar().setTabButton(
                    idx,
                    mw.tab_widget.tabBar().ButtonPosition.RightSide,
                    None,
                )

        mw.set_status(f"Auto-save geladen: {len(charts_data)} Chart(s)")

        # Alerts wiederherstellen
        alerts_data = data.get("alerts", [])
        if alerts_data:
            if hasattr(mw._alert_ctrl, "from_list"):
                mw._alert_ctrl.from_list(alerts_data)
            if mw._alert_engine and hasattr(mw._alert_engine, "get_active_alerts"):
                active_count = len(mw._alert_engine.get_active_alerts())
                if active_count:
                    mw.set_status(
                        f"Auto-save geladen: {len(charts_data)} Chart(s), "
                        f"{active_count} aktive Alerts"
                    )

"""
Hauptfenster – WaveBasis Pro
-----------------------------
MainWindow ist jetzt ein schlanker Koordinator (~250 Zeilen).
Die eigentliche Logik lebt in dedizierten Klassen:

  Komposition (eigener Zustand):
    self._provider_ctrl  → controllers/provider_controller.py
    self._alert_ctrl     → controllers/alert_controller.py
    self._export_ctrl    → controllers/export_controller.py
    self._chart_mgr      → controllers/chart_manager.py     (NEU)
    self._autosave       → core/autosave_manager.py         (NEU)

  Mixin (reine Setup-Methoden, kein Zustand):
    MenuMixin            → ui/menu_mixin.py                  (NEU)

  Extrahierte Widgets:
    EigenschaftenPanel   → ui/eigenschaften_panel_widget.py  (NEU)
    ensure_fallback_icons→ ui/icon_utils.py                  (NEU)
"""

from __future__ import annotations

import os
import logging

_log = logging.getLogger(__name__)

from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QTabWidget, QStatusBar, QLabel,
)
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QKeySequence

try:
    from core.chart_view import ChartView
except ImportError:
    raise ImportError("core/chart_view.py fehlt — App kann nicht starten.")

try:
    from ui.toolbar import Toolbar
except ImportError:
    raise ImportError("ui/toolbar.py fehlt — App kann nicht starten.")

try:
    from ui.icon_utils import ensure_fallback_icons
except ImportError:
    def ensure_fallback_icons(): pass  # type: ignore[misc]

try:
    from ui.menu_mixin import MenuMixin
except ImportError:
    raise ImportError("ui/menu_mixin.py fehlt — App kann nicht starten.")

try:
    from controllers.provider_controller import ProviderController
except ImportError:
    raise ImportError("controllers/provider_controller.py fehlt — App kann nicht starten.")

try:
    from controllers.alert_controller import AlertController
except ImportError:
    raise ImportError("controllers/alert_controller.py fehlt — App kann nicht starten.")

try:
    from controllers.export_controller import ExportController
except ImportError:
    raise ImportError("controllers/export_controller.py fehlt — App kann nicht starten.")

try:
    from controllers.chart_manager import ChartManager
except ImportError:
    raise ImportError("controllers/chart_manager.py fehlt — App kann nicht starten.")

try:
    from core.autosave_manager import AutoSaveManager
except ImportError:
    raise ImportError("core/autosave_manager.py fehlt — App kann nicht starten.")

# ---------------------------------------------------------------------------
# Optionale UI-Module
# ---------------------------------------------------------------------------
def _try_import(module: str, names: list):
    """Importiert Namen aus einem Modul; gibt None-Tuple zurück wenn nicht verfügbar."""
    try:
        mod = __import__(module, fromlist=names)
        return tuple(getattr(mod, n, None) for n in names)
    except ImportError:
        return tuple(None for _ in names)

(ChartGridWidget,)          = _try_import("ui.chart_grid",        ["ChartGridWidget"])
(PropertiesPanel,)          = _try_import("ui.properties_panel",  ["PropertiesPanel"])
(WatchlistPanel,)           = _try_import("ui.watchlist_panel",   ["WatchlistPanel"])
(ThemeManager,)             = _try_import("core.theme",           ["ThemeManager"])
(StatsPanel,)               = _try_import("ui.stats_panel",       ["StatsPanel"])
(PatternAnalyticsWidget,)   = _try_import("ui.pattern_analytics", ["PatternAnalyticsWidget"])
(MTFWidget,)                = _try_import("ui.mtf_widget",        ["MTFWidget"])
(BacktestWidget,)           = _try_import("ui.backtest_widget",   ["BacktestWidget"])
(TradingPanel,)             = _try_import("ui.trading_panel",     ["TradingPanel"])
(BottomBar,)                = _try_import("ui.bottom_bar",        ["BottomBar"])
(OrderPanel,)               = _try_import("ui.order_panel",       ["OrderPanel"])
(GadgetsDock,)              = _try_import("ui.gadgets_dock",      ["GadgetsDock"])
BottomMenu, ToolContextMenu = _try_import("ui.bottom_menu",       ["BottomMenu", "ToolContextMenu"])
(ObjectSidePanel,)          = _try_import("ui.side_panel",        ["ObjectSidePanel"])

try:
    from undo import UndoManager
except ImportError:
    class UndoManager:
        pass

try:
    from core.wave_tools import WaveTools
except ImportError:
    class WaveTools:  # type: ignore[no-redef]
        def __init__(self, chart=None):
            self.wave_animation_enabled = False
            self.wave_intensity = 0.5
            self.wave_speed     = 1.0
            self.wave_color     = None

try:
    from ui.eigenschaften_panel_widget import EigenschaftenPanel
except ImportError:
    raise ImportError("ui/eigenschaften_panel_widget.py fehlt — App kann nicht starten.")


# ---------------------------------------------------------------------------
# MainWindow
# ---------------------------------------------------------------------------
class MainWindow(MenuMixin, QMainWindow):
    """
    Hauptfenster — reiner Koordinator.
    Initialisiert alle Manager/Controller und verdrahtet deren Signals.
    Enthält keine Business-Logik mehr.
    """

    def __init__(self) -> None:
        super().__init__()
        ensure_fallback_icons()

        self.setWindowTitle("WaveBasis Pro")
        self.setMinimumSize(800, 600)
        self.resize(1200, 800)

        # ------------------------------------------------------------------
        # Interne Flags
        # ------------------------------------------------------------------
        self._loading_autosave = False
        self._grid_mode        = False   # Muss VOR tab_widget gesetzt werden

        # ------------------------------------------------------------------
        # Zustand
        # ------------------------------------------------------------------
        self.charts:        list[ChartView] = []
        self.chart_counter: int             = 1
        self._eigenschaften_panel: EigenschaftenPanel | None = None

        # Rückwärtskompatible Properties
        self.market_data_provider = None
        self.capital_provider     = None

        # ------------------------------------------------------------------
        # Controller (Komposition)
        # ------------------------------------------------------------------
        self._provider_ctrl = ProviderController(self)
        self._alert_ctrl    = AlertController(self)
        self._export_ctrl   = ExportController(self)

        # ------------------------------------------------------------------
        # Undo-Manager
        # ------------------------------------------------------------------
        self.undo_manager = UndoManager()

        # ------------------------------------------------------------------
        # UI aufbauen
        # ------------------------------------------------------------------
        self._build_ui()

        # ------------------------------------------------------------------
        # ChartManager — nach _build_ui, braucht tab_widget / toolbar
        # ------------------------------------------------------------------
        self._chart_mgr = ChartManager(self)

        # Tab-Signals erst jetzt verbinden — _chart_mgr muss existieren,
        # weil addTab() in _build_ui bereits currentChanged auslösen kann.
        self.tab_widget.tabCloseRequested.connect(self._on_tab_close_requested)
        self.tab_widget.currentChanged.connect(self._on_current_tab_changed)

        # Grad-Sync: Toolbar → SidePanel (Gegenrichtung SidePanel→Toolbar in _build_ui)
        if self.side_panel is not None:
            self.toolbar.degree_changed.connect(self.side_panel._set_combo_degree)

        # Chart-Grid-Signal ebenfalls erst hier verbinden — _chart_mgr muss existieren
        # (Bug: connect in _build_ui führte zu AttributeError wenn Signal sofort feuert).
        if self.chart_grid is not None:
            self.chart_grid.active_chart_changed.connect(
                self._chart_mgr_on_grid_activated)

        # ------------------------------------------------------------------
        # Menüs (via MenuMixin)
        # ------------------------------------------------------------------
        self.setup_all_menus()

        # ------------------------------------------------------------------
        # Provider initialisieren
        # ------------------------------------------------------------------
        self._provider_ctrl.init_oanda()
        self.market_data_provider = self._provider_ctrl.market_data_provider

        # Theme beim Start
        if ThemeManager:
            ThemeManager.apply(QApplication.instance(), "dark")

        # Alert-Engine-Referenz
        self._alert_engine = self._alert_ctrl.engine

        # ------------------------------------------------------------------
        # AutoSaveManager
        # ------------------------------------------------------------------
        self._autosave = AutoSaveManager(self)
        self._autosave.start()
        # Kein aboutToQuit-Connect nötig — closeEvent ruft save_once() bereits auf.
        # Ein doppelter Connect würde save_once() zweimal auslösen und könnte
        # die Autosave-Datei korrumpieren wenn beide Aufrufe überlappen.

        # ------------------------------------------------------------------
        # Startup: Charts laden oder leer starten
        # ------------------------------------------------------------------
        if AutoSaveManager.autosave_exists():
            self._autosave.load()
        else:
            self.create_new_chart("Chart 1")

        # Auto-Connect Capital.com (gespeicherte Credentials)
        QTimer.singleShot(500, self._provider_ctrl.auto_connect_capital)
        # Side-Panel initial mit dem ersten Chart synchronisieren
        if self.side_panel is not None:
            QTimer.singleShot(150, self._sync_side_panel)

    # ------------------------------------------------------------------
    # UI aufbauen
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        """Erstellt das zentrale Widget-Layout."""
        # Statusleiste
        self.status_label = QLabel("")
        self.status_label.setMinimumHeight(18)
        self.status_label.setStyleSheet("color: #aaa; font-size: 11px;")
        self.setStatusBar(QStatusBar())
        self.statusBar().addPermanentWidget(self.status_label)

        # Zentrales Widget
        central     = QWidget()
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)
        self.setCentralWidget(central)

        # Toolbar
        self.toolbar = Toolbar(self)
        main_layout.addWidget(self.toolbar)

        # Optional: Bottom Menu
        if BottomMenu:
            self.bottom_menu = BottomMenu(self)
            self.bottom_menu.tool_selected.connect(self.on_bottom_menu_tool_selected)
            self.bottom_menu.hide()
            self.context_menu = ToolContextMenu(self)
            self.context_menu.hide()
        else:
            self.bottom_menu  = None
            self.context_menu = None

        # Mittlerer Bereich: Chart (links) + Order-Panel (rechts)
        content_widget = QWidget()
        content_layout = QHBoxLayout(content_widget)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)

        # Tab-Widget — Navigation über BottomBar, Tabs versteckt
        # Signals (tabCloseRequested, currentChanged) werden erst in __init__
        # nach ChartManager-Erstellung verbunden — siehe _connect_tab_signals().
        self.tab_widget = QTabWidget()
        self.tab_widget.setTabsClosable(True)
        self.tab_widget.tabBar().hide()
        content_layout.addWidget(self.tab_widget, stretch=1)

        # Order-Panel rechts
        if OrderPanel:
            self.order_panel = OrderPanel()
            self.order_panel.order_submitted.connect(self._on_order_submitted)
            self.order_panel.closed.connect(self.order_panel.hide)
            self.order_panel.hide()
            content_layout.addWidget(self.order_panel)
        else:
            self.order_panel = None

        main_layout.addWidget(content_widget, stretch=1)

        # BottomBar
        if BottomBar:
            self.bottom_bar = BottomBar(self)
            main_layout.addWidget(self.bottom_bar)
            self.bottom_bar.timeframe_changed.connect(self._on_timeframe_changed)
            self.bottom_bar.pair_selected.connect(self._on_symbol_changed)
            self.bottom_bar.pair_closed.connect(self._on_bottom_bar_pair_closed)
            self.bottom_bar.indicator_toggled.connect(self._on_bottom_bar_indicator)
            self.bottom_bar.new_chart_requested.connect(self.on_new_chart)
            if hasattr(self.bottom_bar, "trading_requested"):
                self.bottom_bar.trading_requested.connect(self._on_trading_requested)
            if hasattr(self.bottom_bar, "goto_present_requested"):
                self.bottom_bar.goto_present_requested.connect(
                    self.on_scroll_to_current)
        else:
            self.bottom_bar = None

        # Pattern Analytics Tab (nicht schließbar)
        if PatternAnalyticsWidget:
            self.analytics_widget = PatternAnalyticsWidget()
            self.analytics_widget.set_main_window(self)
            analytics_idx = self.tab_widget.addTab(
                self.analytics_widget, "📊 Pattern Analytics")
            self.tab_widget.tabBar().setTabButton(
                analytics_idx,
                self.tab_widget.tabBar().ButtonPosition.RightSide,
                None,
            )
        else:
            self.analytics_widget = None

        # Multi-Timeframe Tab (nicht schließbar)
        if MTFWidget:
            self.mtf_widget = MTFWidget()
            self.mtf_widget.set_main_window(self)
            mtf_idx = self.tab_widget.addTab(self.mtf_widget, "🕐 Multi-TF")
            self.tab_widget.tabBar().setTabButton(
                mtf_idx,
                self.tab_widget.tabBar().ButtonPosition.RightSide,
                None,
            )
        else:
            self.mtf_widget = None

        # Backtest Tab (nicht schließbar)
        if BacktestWidget:
            self.backtest_widget = BacktestWidget()
            self.backtest_widget.set_main_window(self)
            bt_idx = self.tab_widget.addTab(self.backtest_widget, "📈 Backtest")
            self.tab_widget.tabBar().setTabButton(
                bt_idx,
                self.tab_widget.tabBar().ButtonPosition.RightSide,
                None,
            )
        else:
            self.backtest_widget = None

        # Trading Panel Tab
        if TradingPanel:
            self.trading_widget = TradingPanel(self)
            self.trading_widget.order_submitted.connect(self._on_trading_order_submitted)
            self.trading_widget.close_position.connect(self._on_trading_close_position)
            self.trading_widget.risk_settings_changed.connect(self._on_trading_risk_settings)
            tr_idx = self.tab_widget.addTab(self.trading_widget, "💼 Trading")
            self.tab_widget.tabBar().setTabButton(
                tr_idx,
                self.tab_widget.tabBar().ButtonPosition.RightSide,
                None,
            )
        else:
            self.trading_widget = None

        # Chart-Grid
        if ChartGridWidget:
            self.chart_grid = ChartGridWidget(self)
            # Signal wird erst nach ChartManager-Erstellung verbunden (siehe __init__).
            self.chart_grid.hide()
            main_layout.addWidget(self.chart_grid)
        else:
            self.chart_grid = None

        # Dock-Widgets
        if GadgetsDock:
            self.gadgets_dock = GadgetsDock("Gadgets", self)
            self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea,
                               self.gadgets_dock)
            self.gadgets_dock.hide()
        else:
            self.gadgets_dock = None

        if PropertiesPanel:
            self.properties_panel = PropertiesPanel(self)
            self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea,
                               self.properties_panel)
            self.properties_panel.hide()
        else:
            self.properties_panel = None

        if WatchlistPanel:
            self.watchlist_panel = WatchlistPanel(self)
            self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea,
                               self.watchlist_panel)
            self.watchlist_panel.symbol_clicked.connect(
                self.on_watchlist_symbol_clicked)
            self.watchlist_panel.hide()
        else:
            self.watchlist_panel = None

        if StatsPanel:
            self.stats_panel = StatsPanel(self)
            self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea,
                               self.stats_panel)
            self.stats_panel.hide()
        else:
            self.stats_panel = None

        # ── Objekt-Baum (Side-Panel) ───────────────────────────────────
        if ObjectSidePanel:
            from PyQt6.QtWidgets import QDockWidget
            self.side_panel       = ObjectSidePanel(self)
            self._side_panel_dock = QDockWidget("📋 Objekt-Baum", self)
            self._side_panel_dock.setObjectName("side_panel_dock")
            self._side_panel_dock.setWidget(self.side_panel)
            self._side_panel_dock.setMinimumWidth(210)
            self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea,
                               self._side_panel_dock)
            self._side_panel_dock.hide()   # standardmäßig versteckt
            # Grad-Sync: SidePanel → Toolbar
            self.side_panel.degree_changed.connect(
                lambda did: self.toolbar.set_degree(did)
            )
        else:
            self.side_panel       = None
            self._side_panel_dock = None

    # ------------------------------------------------------------------
    # Tab-Event-Weiterleitungen → ChartManager
    # ------------------------------------------------------------------
    def _on_tab_close_requested(self, index: int) -> None:
        self._chart_mgr.on_close_chart(index)

    def _on_current_tab_changed(self, index: int) -> None:
        self._chart_mgr.on_tab_changed(index)
        if self.side_panel is not None:
            self.side_panel.set_chart(self.current_chart())

    def _chart_mgr_on_grid_activated(self, chart) -> None:
        """Zwischenschicht: ChartGrid-Signal → ChartManager (erst nach __init__ verfügbar)."""
        self._chart_mgr.on_grid_chart_activated(chart)

    # ------------------------------------------------------------------
    # Chart-Erstellung (öffentlich — wird von AutoSaveManager gerufen)
    # ------------------------------------------------------------------
    def create_new_chart(self, title: str) -> ChartView:
        return self._chart_mgr.create_new_chart(title)

    def on_new_chart(self) -> None:
        self.create_new_chart(f"Chart {self.chart_counter}")

    def on_save(self) -> None:
        self._autosave.save_once()
        self.set_status("💾 Gespeichert")

    def on_load(self) -> None:
        if AutoSaveManager.autosave_exists():
            self._autosave.load()
            self.set_status("📂 Geladen")

    # ------------------------------------------------------------------
    # Navigation / Symbol / Timeframe — Weiterleitungen → ChartManager
    # ------------------------------------------------------------------
    def _on_symbol_changed(self, symbol: str) -> None:
        self._chart_mgr.on_symbol_changed(symbol)

    def _on_timeframe_changed(self, tf: str) -> None:
        self._chart_mgr.on_timeframe_changed(tf)

    def _on_bottom_bar_pair_closed(self, symbol: str) -> None:
        self._chart_mgr.on_pair_closed(symbol)

    def _on_bottom_bar_indicator(self, ind: str) -> None:
        self.toggle_indicator(ind)

    def on_watchlist_symbol_clicked(self, symbol: str) -> None:
        chart = self.current_chart()
        if not chart:
            return
        chart.symbol = symbol
        chart.load_candles_for_range(chart.timeframe, reason="watchlist click")
        self.toolbar.symbol_combo.blockSignals(True)
        self.toolbar.symbol_combo.setCurrentText(symbol)
        self.toolbar.symbol_combo.blockSignals(False)
        self.set_status(f"📈 {symbol} geladen")

    def on_scroll_to_current(self) -> None:
        chart = self.current_chart()
        if chart:
            chart.scroll_to_current()

    # ------------------------------------------------------------------
    # Eigenschaften-Panel
    # ------------------------------------------------------------------
    def on_eigenschaften_toggle(self, checked: bool) -> None:
        if checked:
            self._show_eigenschaften_panel()
        elif self._eigenschaften_panel:
            self._eigenschaften_panel.hide()
            # Fibo-Projektionen ausblenden
            chart = self.current_chart()
            if chart:
                for obj in chart.objects:
                    if obj.kind.startswith("ew_"):
                        obj.extra.pop('show_fibo_projections', None)
                chart.cache.invalidate_objects()
                chart.update()

    def on_properties_panel_toggle(self, checked: bool) -> None:
        """Togglet das Wellen-Eigenschaften-Panel (rechtes Dock)."""
        if self.properties_panel:
            self.properties_panel.setVisible(checked)

    def _show_eigenschaften_panel(self) -> None:
        chart = self.current_chart()
        if not chart:
            return
        if not self._eigenschaften_panel:
            # Parent=self damit Qt das Panel NICHT löscht wenn Chart wechselt
            self._eigenschaften_panel = EigenschaftenPanel(self)

        # Selektiertes EW-Objekt ermitteln und Flag setzen
        sel_obj = None
        if chart.selected_object_id:
            sel_obj = next(
                (o for o in chart.objects if o.id == chart.selected_object_id), None)
        if sel_obj and sel_obj.kind.startswith("ew_"):
            sel_obj.extra['show_fibo_projections'] = True
            chart.cache.invalidate_objects()
            chart.update()
            self._eigenschaften_panel.show_over(chart, ew_obj=sel_obj)
        else:
            self._eigenschaften_panel.show_over(chart)

    def _update_eigenschaften_panel(self, chart: ChartView) -> None:
        if self._eigenschaften_panel:
            self._eigenschaften_panel.update_from_chart(chart)

    # ------------------------------------------------------------------
    # Selection / Properties-Panel
    # ------------------------------------------------------------------
    def _on_selection_changed(self, obj) -> None:
        self.update_undo_actions()
        chart = self.current_chart()
        if self.properties_panel:
            if obj is None:
                self.properties_panel.clear()
            else:
                self.properties_panel.set_object(obj, chart)
                # Kein auto-show — Panel öffnet sich nur über Eigenschaften-Button
        # Side-Panel: Auswahl im Tree synchronisieren
        if self.side_panel is not None:
            self.side_panel._on_chart_selection_changed(obj)

    # ------------------------------------------------------------------
    # Zoom-Sync
    # ------------------------------------------------------------------
    def _on_zoom_selection_requested(self, active: bool) -> None:
        chart = self.current_chart()
        if chart and chart.zoom_mode != active:
            chart.toggle_zoom_mode()

    def _sync_zoom_button_to_chart(self, chart: ChartView) -> None:
        active = chart.zoom_mode
        if self.bottom_bar is not None:
            self.bottom_bar.set_zoom_mode(active)
        self.toolbar.set_zoom_mode(active)

    # ------------------------------------------------------------------
    # Live-Data — Weiterleitungen → ChartManager
    # ------------------------------------------------------------------
    def start_live_data(self) -> None:
        self._chart_mgr.start_live_data()

    def stop_live_data(self) -> None:
        self._chart_mgr.stop_live_data()

    # ------------------------------------------------------------------
    # Alert-Weiterleitungen (Toolbar / Shortcuts)
    # ------------------------------------------------------------------
    def on_new_alert(self) -> None:
        self._alert_ctrl.create_alert()

    def on_open_alert_manager(self) -> None:
        self._alert_ctrl.open_manager()

    def on_clear_triggered_alerts(self) -> None:
        self._alert_ctrl.clear_triggered()

    # ------------------------------------------------------------------
    # Undo / Redo / Edit — Weiterleitungen → ChartManager
    # ------------------------------------------------------------------
    def on_undo(self) -> None:
        self._chart_mgr.on_undo()

    def on_redo(self) -> None:
        self._chart_mgr.on_redo()

    def update_undo_actions(self) -> None:
        self._chart_mgr.update_undo_actions()

    def on_copy(self) -> None:
        self._chart_mgr.on_copy()

    def on_paste(self) -> None:
        self._chart_mgr.on_paste()

    def on_delete(self) -> None:
        self._chart_mgr.on_delete()

    # ------------------------------------------------------------------
    # Tool / Indikatoren
    # ------------------------------------------------------------------
    def set_tool(self, tool_name: str) -> None:
        chart = self.current_chart()
        if chart:
            chart.set_tool(tool_name)
            self.set_status(f"🔧 Tool: {tool_name}")

    def toggle_indicator(self, indicator_name: str) -> None:
        chart = self.current_chart()
        if chart:
            chart.toggle_indicator(indicator_name)

    def on_wave_toggle(self, checked: bool) -> None:
        chart = self.current_chart()
        if chart:
            chart.toggle_wave_animation(checked)

    def on_bottom_menu_tool_selected(self, tool_id: str) -> None:
        self.set_tool(tool_id)

    # ------------------------------------------------------------------
    # Keyboard
    # ------------------------------------------------------------------
    def keyPressEvent(self, event) -> None:
        from ui.shortcuts_dialog import ShortcutsDialog
        if event.text() == "?" and ShortcutsDialog:
            self.on_show_shortcuts()
            return
        super().keyPressEvent(event)

    # ------------------------------------------------------------------
    # Order
    # ------------------------------------------------------------------
    def _on_order_submitted(self, direction: str, size: float) -> None:
        chart  = self.current_chart()
        symbol = getattr(chart, "symbol", "?") if chart else "?"
        self.set_status(
            f"{'🟢 Kauf' if direction == 'buy' else '🔴 Verkauf'}: "
            f"{symbol}  Größe: {size:,.0f}"
        )

    # ------------------------------------------------------------------
    # Close
    # ------------------------------------------------------------------
    def closeEvent(self, event) -> None:
        # Zuerst speichern — bevor irgendwas schiefgehen kann
        self._autosave.save_once()
        self._autosave.stop()
        try:
            self._provider_ctrl.stop()
        except Exception as e:
            _log.warning("closeEvent: _provider_ctrl.stop() fehlgeschlagen: %s", e)
        for chart in self.charts:
            try:
                chart.stop_all_timers()
            except Exception as e:
                _log.warning("closeEvent: chart.stop_all_timers() fehlgeschlagen: %s", e)
        super().closeEvent(event)

    # ------------------------------------------------------------------
    # Utilities
    # ------------------------------------------------------------------
    def current_chart(self) -> ChartView | None:
        """Gibt den aktiven Chart zurück — Grid- oder Tab-Modus."""
        if self._grid_mode and self.chart_grid:
            return self.chart_grid.active_chart
        w = self.tab_widget.currentWidget()
        return w if isinstance(w, ChartView) else None

    def _sync_side_panel(self) -> None:
        """Side-Panel mit aktivem Chart synchronisieren (z.B. nach AutoSave-Load)."""
        if self.side_panel is not None:
            self.side_panel.set_chart(self.current_chart())

    def set_status(self, msg: str) -> None:
        self.status_label.setText(msg)

    # ------------------------------------------------------------------
    # Trading Panel Handler
    # ------------------------------------------------------------------
    def _on_trading_requested(self) -> None:
        """BottomBar '💼 Trading' Button → Tab einblenden/ausblenden."""
        if not self.trading_widget:
            return
        idx = self.tab_widget.indexOf(self.trading_widget)
        if idx < 0:
            return
        if self.tab_widget.currentIndex() == idx:
            # Schon aktiv → zurück zum letzten Chart-Tab
            if hasattr(self, "_last_chart_tab_idx"):
                self.tab_widget.setCurrentIndex(self._last_chart_tab_idx)
            if self.bottom_bar:
                self.bottom_bar.set_trading_active(False)
        else:
            self._last_chart_tab_idx = self.tab_widget.currentIndex()
            self.tab_widget.setCurrentIndex(idx)
            if self.bottom_bar:
                self.bottom_bar.set_trading_active(True)

    def _on_trading_order_submitted(self, order: dict) -> None:
        """Order an CapitalProvider weiterleiten."""
        _log.info("Trading: Order submitted: %s", order)
        try:
            provider = self._provider_ctrl.provider if hasattr(self, "_provider_ctrl") else None
            if provider and hasattr(provider, "place_order"):
                provider.place_order(order)
            else:
                self.set_status(f"⚠ Kein Provider verbunden — Order nicht gesendet: {order}")
        except Exception as e:
            _log.error("Trading: Order fehlgeschlagen: %s", e)
            self.set_status(f"❌ Order fehlgeschlagen: {e}")

    def _on_trading_close_position(self, position_id: str) -> None:
        """Position schließen."""
        _log.info("Trading: Position schließen: %s", position_id)
        try:
            provider = self._provider_ctrl.provider if hasattr(self, "_provider_ctrl") else None
            if provider and hasattr(provider, "close_position"):
                provider.close_position(position_id)
            else:
                self.set_status(f"⚠ Kein Provider — Position nicht geschlossen: {position_id}")
        except Exception as e:
            _log.error("Trading: Position schließen fehlgeschlagen: %s", e)
            self.set_status(f"❌ Position schließen fehlgeschlagen: {e}")

    def _on_trading_risk_settings(self, settings: dict) -> None:
        """Risiko-Einstellungen speichern."""
        _log.info("Trading: Risiko-Einstellungen: %s", settings)
        # Einstellungen in QSettings persistieren
        try:
            from PyQt6.QtCore import QSettings
            s = QSettings("WaveBasis", "WaveBasisPro")
            s.setValue("trading/risk_pct",   settings.get("risk_pct", 1.0))
            s.setValue("trading/max_pos",    settings.get("max_pos", 3))
            s.setValue("trading/daily_loss", settings.get("daily_loss", 3.0))
            self.set_status("✅ Risiko-Einstellungen gespeichert")
        except Exception as e:
            _log.warning("Risiko-Einstellungen konnten nicht gespeichert werden: %s", e)
            self.set_status(f"⚠ Risiko-Einstellungen konnten nicht gespeichert werden: {e}")

    def update_trading_panel(self, bid: float = 0, ask: float = 0,
                              positions: list = None, account: dict = None) -> None:
        """
        Von ProviderController aufrufen bei Live-Updates:
            self.main_window.update_trading_panel(
                bid=quote.bid, ask=quote.ask,
                positions=open_positions,
                account=account_data
            )
        """
        if not self.trading_widget:
            return
        if bid or ask:
            self.trading_widget.update_prices(bid, ask)
        if positions is not None:
            self.trading_widget.update_positions(positions)
        if account is not None:
            self.trading_widget.update_account(account)

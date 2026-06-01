"""
ui/menu_mixin.py
-----------------
Mixin für alle Menü-Aufbau-Methoden von MainWindow.

Kein eigener Zustand — nur Setup-Seiteneffekte auf self (MainWindow).
Erbt von object, wird in die MRO von MainWindow eingereiht:

    class MainWindow(MenuMixin, QMainWindow): ...

Vorher: ~200 Zeilen in MainWindow (_setup_provider_menu,
        _setup_indicators_menu, _setup_view_menu, _setup_layout_menu,
        _setup_undo_menu, on_show_shortcuts, _show_analytics_tab,
        _set_theme, _set_chart_layout)

Alle Methoden setzen ausschließlich voraus, dass self ein vollständiges
MainWindow ist (toolbar, tab_widget, analytics_widget, etc. sind bereits
initialisiert wenn setup_all_menus() aufgerufen wird).
"""

from __future__ import annotations

from functools import partial

from PyQt6.QtGui import QAction, QKeySequence
from PyQt6.QtWidgets import QApplication

try:
    from core.theme import ThemeManager
except ImportError:
    ThemeManager = None

try:
    from ui.shortcuts_dialog import ShortcutsDialog
except ImportError:
    ShortcutsDialog = None

try:
    from ui.pattern_analytics import PatternAnalyticsWidget
except ImportError:
    PatternAnalyticsWidget = None


class MenuMixin:
    """
    Reine Menü-Setup-Methoden.  Kein __init__, kein eigener Zustand.
    Nutzt ausschließlich self.menuBar() und andere bereits initialisierte
    MainWindow-Attribute.
    """

    def setup_all_menus(self) -> None:
        """Baut alle Menüs auf — einmalig im MainWindow.__init__ aufrufen."""
        self._setup_provider_menu()
        self._alert_ctrl.setup_menu(self.menuBar())
        self._setup_indicators_menu()
        self._setup_layout_menu()
        self._export_ctrl.setup_menu(self.menuBar())
        self._setup_undo_menu()
        self._setup_view_menu()

    # ------------------------------------------------------------------
    # Datenquelle-Menü
    # ------------------------------------------------------------------
    def _setup_provider_menu(self) -> None:
        menu = self.menuBar().addMenu("Datenquelle")

        act = QAction("Capital.com", self)
        act.triggered.connect(self._provider_ctrl.connect_capital)
        menu.addAction(act)

        menu.addSeparator()

        start_act = QAction("Live-Data Starten", self)
        start_act.setShortcut("F5")
        start_act.triggered.connect(self.start_live_data)
        menu.addAction(start_act)

        stop_act = QAction("Live-Data Stoppen", self)
        stop_act.setShortcut("F6")
        stop_act.triggered.connect(self.stop_live_data)
        menu.addAction(stop_act)

    # ------------------------------------------------------------------
    # Indikatoren-Menü
    # ------------------------------------------------------------------
    def _setup_indicators_menu(self) -> None:
        menu = self.menuBar().addMenu("Indikatoren")
        self._indicator_actions: dict[str, QAction] = {}

        for ind_name in ("RSI", "Volume", "SMA20", "EMA20"):
            act = QAction(ind_name, self, checkable=True)
            act.setChecked(False)
            act.triggered.connect(partial(self.toggle_indicator, ind_name))
            menu.addAction(act)
            self._indicator_actions[ind_name] = act

        menu.addSeparator()

        act_gadgets = QAction("Gadgets", self, checkable=True)
        act_gadgets.setChecked(False)
        act_gadgets.triggered.connect(
            lambda checked: self.gadgets_dock.setVisible(checked)
            if self.gadgets_dock else None
        )
        menu.addAction(act_gadgets)

    # ------------------------------------------------------------------
    # Ansicht-Menü
    # ------------------------------------------------------------------
    def _setup_view_menu(self) -> None:
        menu = self.menuBar().addMenu("Ansicht")

        self._theme_dark_act  = QAction("🌙  Dark Theme",  self, checkable=True)
        self._theme_light_act = QAction("☀️  Light Theme", self, checkable=True)
        self._theme_dark_act.setChecked(True)
        self._theme_dark_act.triggered.connect(lambda: self._set_theme("dark"))
        self._theme_light_act.triggered.connect(lambda: self._set_theme("light"))
        menu.addAction(self._theme_dark_act)
        menu.addAction(self._theme_light_act)

        menu.addSeparator()

        act_watch = QAction("📋  Watchlist", self, checkable=True)
        act_watch.setChecked(True)
        act_watch.triggered.connect(
            lambda checked: self.watchlist_panel.setVisible(checked)
            if self.watchlist_panel else None
        )
        menu.addAction(act_watch)

        act_props = QAction("🔧  Properties", self, checkable=True)
        act_props.setChecked(False)
        act_props.triggered.connect(
            lambda checked: self.properties_panel.setVisible(checked)
            if self.properties_panel else None
        )
        menu.addAction(act_props)

        act_stats = QAction("📊  Wellen-Statistik", self, checkable=True)
        act_stats.setChecked(False)
        act_stats.triggered.connect(
            lambda checked: self.stats_panel.setVisible(checked)
            if self.stats_panel else None
        )
        menu.addAction(act_stats)

        act_analytics = QAction("🗂  Pattern Analytics", self)
        act_analytics.setShortcut("Ctrl+Shift+P")
        act_analytics.triggered.connect(self._show_analytics_tab)
        menu.addAction(act_analytics)

        menu.addSeparator()

        act_shortcuts = QAction("⌨️  Keyboard-Shortcuts  (?)", self)
        act_shortcuts.setShortcut("Ctrl+Shift+?")
        act_shortcuts.triggered.connect(self.on_show_shortcuts)
        menu.addAction(act_shortcuts)

    # ------------------------------------------------------------------
    # Layout-Menü
    # ------------------------------------------------------------------
    def _setup_layout_menu(self) -> None:
        menu = self.menuBar().addMenu("Layout")

        act_tabs = QAction("📋  Tabs (Standard)", self)
        act_tabs.triggered.connect(lambda: self._chart_mgr.set_layout("tabs"))
        menu.addAction(act_tabs)

        menu.addSeparator()

        for label, name in [
            ("1x1  Einzelchart",   "1x1"),
            ("1x2  Nebeneinander", "1x2"),
            ("2x1  Übereinander",  "2x1"),
            ("2x2  Vier Charts",   "2x2"),
        ]:
            act = QAction(label, self)
            act.triggered.connect(partial(self._chart_mgr.set_layout, name))
            menu.addAction(act)

        menu.addSeparator()

        act_add = QAction("➕  Neuen Chart hinzufügen", self)
        act_add.setShortcut("Ctrl+T")
        act_add.triggered.connect(self.on_new_chart)
        menu.addAction(act_add)

    # ------------------------------------------------------------------
    # Bearbeiten-Menü (Undo/Redo/Edit)
    # ------------------------------------------------------------------
    def _setup_undo_menu(self) -> None:
        menu = self.menuBar().addMenu("&Bearbeiten")

        self.undo_action = QAction("&Undo", self)
        self.undo_action.setShortcut("Ctrl+Z")
        self.undo_action.triggered.connect(self.on_undo)
        self.undo_action.setEnabled(False)
        menu.addAction(self.undo_action)

        self.redo_action = QAction("&Redo", self)
        self.redo_action.setShortcut("Ctrl+Y")
        self.redo_action.triggered.connect(self.on_redo)
        self.redo_action.setEnabled(False)
        menu.addAction(self.redo_action)

        menu.addSeparator()

        copy_act = QAction("&Kopieren", self)
        copy_act.setShortcut("Ctrl+C")
        copy_act.triggered.connect(self.on_copy)
        menu.addAction(copy_act)

        paste_act = QAction("&Einfügen", self)
        paste_act.setShortcut("Ctrl+V")
        paste_act.triggered.connect(self.on_paste)
        menu.addAction(paste_act)

        menu.addSeparator()

        del_act = QAction("&Löschen", self)
        del_act.setShortcut("Del")
        del_act.triggered.connect(self.on_delete)
        menu.addAction(del_act)

    # ------------------------------------------------------------------
    # Menü-Aktionen (Helpers die vom Menü aufgerufen werden)
    # ------------------------------------------------------------------
    def on_show_shortcuts(self) -> None:
        if ShortcutsDialog:
            ShortcutsDialog(parent=self).show()

    def _show_analytics_tab(self) -> None:
        """Springt zum Pattern Analytics Tab."""
        if not self.analytics_widget:
            return
        for i in range(self.tab_widget.count()):
            if self.tab_widget.widget(i) is self.analytics_widget:
                self.tab_widget.setCurrentIndex(i)
                self.analytics_widget.refresh()
                return

    def _set_theme(self, theme_id: str) -> None:
        if ThemeManager is None:
            return
        ThemeManager.apply(QApplication.instance(), theme_id)
        self._theme_dark_act.setChecked(theme_id == "dark")
        self._theme_light_act.setChecked(theme_id == "light")
        for chart in self.charts:
            chart.cache.invalidate_all()
            chart.update()
        self.set_status(
            f"{'🌙 Dark' if theme_id == 'dark' else '☀️ Light'} Theme aktiviert")

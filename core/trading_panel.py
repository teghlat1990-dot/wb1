"""
ui/trading_panel.py — Trading Panel für WaveBasis Pro

Wird als eigener Tab im tab_widget angezeigt, aufrufbar über den
"💼 Trading"-Button in der BottomBar.

Drei Bereiche nebeneinander:
  ┌─────────────────┬──────────────────────┬─────────────────┐
  │  Order aufgeben │  Offene Positionen   │  Konto & Risiko │
  └─────────────────┴──────────────────────┴─────────────────┘

DESIGN-REGEL:
  ✓  Nur UI — kommuniziert über Signale mit CapitalProvider
  ✓  Kein direkter API-Zugriff
  ✗  Keine Chart-Logik, kein Rendering
"""

from __future__ import annotations

import logging
from typing import Optional, List, Dict, Any

from PyQt6.QtWidgets import (
    QWidget, QHBoxLayout, QVBoxLayout, QGridLayout,
    QLabel, QPushButton, QLineEdit, QDoubleSpinBox,
    QComboBox, QFrame, QTableWidget, QTableWidgetItem,
    QHeaderView, QSizePolicy, QScrollArea, QSpinBox,
    QTabWidget,
)
from PyQt6.QtCore import Qt, pyqtSignal, QTimer
from PyQt6.QtGui import QColor, QFont

_log = logging.getLogger(__name__)

# ── Farben ──────────────────────────────────────────────────────────────────
BG          = "#131722"
PANEL_BG    = "#1a1e2e"
BORDER      = "#2a2e39"
TEXT        = "#9ca3b0"
TEXT_BRIGHT = "#d1d4dc"
GREEN       = "#26a69a"
RED         = "#ef5350"
GOLD        = "#f0b90b"
BLUE        = "#2962ff"
INPUT_BG    = "#0f1421"


def _label(text: str, color: str = TEXT, bold: bool = False, size: int = 11) -> QLabel:
    lbl = QLabel(text)
    w   = "bold" if bold else "normal"
    lbl.setStyleSheet(f"color:{color};font-size:{size}px;font-weight:{w};background:transparent;")
    return lbl


def _sep_h() -> QFrame:
    f = QFrame()
    f.setFrameShape(QFrame.Shape.HLine)
    f.setFixedHeight(1)
    f.setStyleSheet(f"background:{BORDER};")
    return f


def _sep_v() -> QFrame:
    f = QFrame()
    f.setFrameShape(QFrame.Shape.VLine)
    f.setFixedWidth(1)
    f.setStyleSheet(f"background:{BORDER};")
    return f


def _panel(title: str) -> tuple[QWidget, QVBoxLayout]:
    """Erstellt einen Panel-Container mit Titel."""
    w   = QWidget()
    lay = QVBoxLayout(w)
    lay.setContentsMargins(10, 8, 10, 8)
    lay.setSpacing(6)
    w.setStyleSheet(f"background:{PANEL_BG};border-right:1px solid {BORDER};")

    lbl = QLabel(title)
    lbl.setStyleSheet(
        f"color:{TEXT};font-size:10px;font-weight:bold;letter-spacing:1px;"
        f"text-transform:uppercase;background:transparent;"
        f"border-bottom:1px solid {BORDER};padding-bottom:4px;"
    )
    lay.addWidget(lbl)
    return w, lay


# ── Order-Formular ───────────────────────────────────────────────────────────
class OrderPanel(QWidget):
    """
    Linkes Panel: Order aufgeben.
    Signale:
        order_submitted(dict)  — {'side': 'buy'|'sell', 'size': float,
                                   'sl': float|None, 'tp': float|None,
                                   'order_type': 'market'|'limit',
                                   'limit_price': float|None}
    """
    order_submitted = pyqtSignal(dict)
    order_confirmed = pyqtSignal(dict)   # {"status": "ok"|"rejected", "msg": str, "deal_id": str}

    def __init__(self, parent=None):
        super().__init__(parent)
        self._symbol  = "EURUSD"
        self._bid     = 0.0
        self._ask     = 0.0
        self._pip_val = 10.0   # USD pro Pip bei 1 Lot Standard

        panel, lay = _panel("ORDER AUFGEBEN")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(panel)

        # Symbol-Anzeige
        self._sym_lbl = _label("EURUSD", TEXT_BRIGHT, bold=True, size=14)
        lay.addWidget(self._sym_lbl)

        # BUY / SELL Preise
        price_row = QHBoxLayout()
        price_row.setSpacing(4)

        self._buy_btn = QPushButton("BUY\n—")
        self._buy_btn.setFixedHeight(48)
        self._buy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._buy_btn.setStyleSheet(
            f"QPushButton{{background:#1a3a1a;color:{GREEN};border:1px solid {GREEN};"
            f"border-radius:4px;font-size:12px;font-weight:bold;}}"
            f"QPushButton:hover{{background:#1f4a1f;}}"
            f"QPushButton:pressed{{background:#0f2a0f;}}"
        )
        self._buy_btn.clicked.connect(lambda: self._submit("buy"))

        self._sell_btn = QPushButton("SELL\n—")
        self._sell_btn.setFixedHeight(48)
        self._sell_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._sell_btn.setStyleSheet(
            f"QPushButton{{background:#3a1a1a;color:{RED};border:1px solid {RED};"
            f"border-radius:4px;font-size:12px;font-weight:bold;}}"
            f"QPushButton:hover{{background:#4a1f1f;}}"
            f"QPushButton:pressed{{background:#2a0f0f;}}"
        )
        self._sell_btn.clicked.connect(lambda: self._submit("sell"))

        price_row.addWidget(self._sell_btn)
        price_row.addWidget(self._buy_btn)
        lay.addLayout(price_row)

        lay.addWidget(_sep_h())

        # Order-Typ
        lay.addWidget(_label("Order-Typ"))
        self._order_type = QComboBox()
        self._order_type.addItems(["Market", "Limit", "Stop"])
        self._order_type.setStyleSheet(
            f"QComboBox{{background:{INPUT_BG};color:{TEXT_BRIGHT};border:1px solid {BORDER};"
            f"border-radius:3px;padding:3px 6px;font-size:11px;}}"
            f"QComboBox::drop-down{{border:none;}}"
            f"QComboBox QAbstractItemView{{background:{INPUT_BG};color:{TEXT_BRIGHT};border:1px solid {BORDER};}}"
        )
        self._order_type.currentTextChanged.connect(self._on_order_type_changed)
        lay.addWidget(self._order_type)

        # Limit-Preis (nur bei Limit/Stop)
        self._limit_row = QWidget()
        limit_lay = QVBoxLayout(self._limit_row)
        limit_lay.setContentsMargins(0, 0, 0, 0)
        limit_lay.setSpacing(2)
        limit_lay.addWidget(_label("Limit-Preis"))
        self._limit_price = QDoubleSpinBox()
        self._limit_price.setDecimals(5)
        self._limit_price.setRange(0.0, 999999.0)
        self._limit_price.setStyleSheet(self._spin_style())
        limit_lay.addWidget(self._limit_price)
        self._limit_row.hide()
        lay.addWidget(self._limit_row)

        # Lotgröße
        lay.addWidget(_label("Größe (Lots)"))
        self._size = QDoubleSpinBox()
        self._size.setDecimals(2)
        self._size.setRange(0.01, 100.0)
        self._size.setSingleStep(0.01)
        self._size.setValue(0.10)
        self._size.setStyleSheet(self._spin_style())
        self._size.valueChanged.connect(self._update_risk_display)
        lay.addWidget(self._size)

        # SL / TP
        sl_tp_grid = QGridLayout()
        sl_tp_grid.setSpacing(4)
        sl_tp_grid.addWidget(_label(f"Stop Loss", RED), 0, 0)
        sl_tp_grid.addWidget(_label(f"Take Profit", GREEN), 0, 1)

        self._sl = QDoubleSpinBox()
        self._sl.setDecimals(5)
        self._sl.setRange(0.0, 999999.0)
        self._sl.setStyleSheet(self._spin_style())
        self._sl.valueChanged.connect(self._update_risk_display)

        self._tp = QDoubleSpinBox()
        self._tp.setDecimals(5)
        self._tp.setRange(0.0, 999999.0)
        self._tp.setStyleSheet(self._spin_style())

        sl_tp_grid.addWidget(self._sl, 1, 0)
        sl_tp_grid.addWidget(self._tp, 1, 1)
        lay.addLayout(sl_tp_grid)

        # Risiko-Anzeige
        self._risk_lbl = _label("Risiko: —", GOLD)
        lay.addWidget(self._risk_lbl)
        self._rr_lbl = _label("R:R  —", TEXT)
        lay.addWidget(self._rr_lbl)

        # Status-Label für Order-Feedback
        self._status_lbl = QLabel("")
        self._status_lbl.setWordWrap(True)
        self._status_lbl.setStyleSheet(
            "font-size:11px;background:transparent;color:transparent;padding:3px 0;"
        )
        lay.addWidget(self._status_lbl)

        lay.addStretch()

    def _spin_style(self) -> str:
        return (
            f"QDoubleSpinBox{{background:{INPUT_BG};color:{TEXT_BRIGHT};"
            f"border:1px solid {BORDER};border-radius:3px;padding:3px 6px;"
            f"font-size:11px;}}"
            f"QDoubleSpinBox::up-button,QDoubleSpinBox::down-button{{"
            f"background:{PANEL_BG};border:none;width:14px;}}"
        )

    def _on_order_type_changed(self, t: str):
        self._limit_row.setVisible(t in ("Limit", "Stop"))

    def _update_risk_display(self):
        """Berechnet und zeigt Risiko in Pips und USD."""
        sl_val   = self._sl.value()
        size     = self._size.value()
        tp_val   = self._tp.value()

        if sl_val > 0 and self._ask > 0:
            sl_pips = abs(self._ask - sl_val) * 10000
            risk_usd = sl_pips * self._pip_val * size
            self._risk_lbl.setText(f"Risiko: {sl_pips:.1f} Pips · ${risk_usd:.2f}")
            if tp_val > 0:
                tp_pips = abs(tp_val - self._ask) * 10000
                rr = tp_pips / sl_pips if sl_pips > 0 else 0
                color = GREEN if rr >= 2 else (GOLD if rr >= 1 else RED)
                self._rr_lbl.setStyleSheet(f"color:{color};font-size:11px;background:transparent;")
                self._rr_lbl.setText(f"R:R  1 : {rr:.2f}")
            else:
                self._rr_lbl.setText("R:R  —")
        else:
            self._risk_lbl.setText("Risiko: —")
            self._rr_lbl.setText("R:R  —")

    def _submit(self, side: str):
        order = {
            "side":        side,
            "symbol":      self._symbol,
            "size":        self._size.value(),
            "sl":          self._sl.value() if self._sl.value() > 0 else None,
            "tp":          self._tp.value() if self._tp.value() > 0 else None,
            "order_type":  self._order_type.currentText().lower(),
            "limit_price": self._limit_price.value() if not self._limit_row.isHidden() else None,
        }
        self._set_buttons_pending(True)
        self._show_status("⏳ Order wird gesendet…", "#f0b90b")
        self.order_submitted.emit(order)

    def _set_buttons_pending(self, pending: bool) -> None:
        self._buy_btn.setEnabled(not pending)
        self._sell_btn.setEnabled(not pending)

    def _show_status(self, msg: str, color: str) -> None:
        self._status_lbl.setText(msg)
        self._status_lbl.setStyleSheet(
            f"font-size:11px;background:transparent;color:{color};padding:3px 0;"
        )
        from PyQt6.QtCore import QTimer
        QTimer.singleShot(5000, lambda: self._status_lbl.setText(""))

    def show_order_result(self, result: dict) -> None:
        """Wird von MainWindow nach confirm_order() aufgerufen."""
        self._set_buttons_pending(False)
        status = result.get("status", "")
        if status == "ok":
            deal_id = result.get("deal_id", "")
            self._show_status(f"✅ Ausgeführt  {deal_id}", "#26a69a")
        elif status == "rejected":
            reason = result.get("reason", result.get("msg", "Unbekannt"))
            self._show_status(f"❌ Abgelehnt: {reason}", "#ef5350")
        else:
            self._show_status(f"⚠ {result.get('msg', '')}", "#f0b90b")

    # ── Öffentliche API ──────────────────────────────────────────────
    def update_prices(self, bid: float, ask: float):
        self._bid = bid
        self._ask = ask
        self._buy_btn.setText(f"BUY\n{ask:.5f}")
        self._sell_btn.setText(f"SELL\n{bid:.5f}")
        self._update_risk_display()

    def set_symbol(self, symbol: str):
        self._symbol = symbol
        self._sym_lbl.setText(symbol)

    def prefill_sl_tp(self, sl: float, tp: float):
        """Wird von Chart aufgerufen wenn SL/TP-Linie gezogen wird."""
        if sl > 0:
            self._sl.setValue(sl)
        if tp > 0:
            self._tp.setValue(tp)


# ── Positionen-Tabelle ───────────────────────────────────────────────────────
class PositionsPanel(QWidget):
    """
    Mittleres Panel: Offene Positionen + pending Orders.
    Signale:
        close_requested(str)   — Position-ID schließen
        modify_requested(dict) — SL/TP ändern
    """
    close_requested  = pyqtSignal(str)
    modify_requested = pyqtSignal(dict)

    COLS = ["Symbol", "Richtung", "Lots", "Einstieg", "Aktuell", "SL", "TP", "P&L", ""]

    def __init__(self, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        tabs = QTabWidget()
        tabs.setStyleSheet(
            f"QTabWidget::pane{{border:none;background:{PANEL_BG};}}"
            f"QTabBar::tab{{background:{BG};color:{TEXT};padding:5px 12px;"
            f"font-size:11px;border:none;border-bottom:2px solid transparent;}}"
            f"QTabBar::tab:selected{{color:{TEXT_BRIGHT};border-bottom:2px solid {BLUE};}}"
            f"QTabBar::tab:hover{{color:{TEXT_BRIGHT};}}"
        )

        # Tab 1: Positionen
        self._pos_table = self._make_table(self.COLS)
        tabs.addTab(self._pos_table, "Positionen")

        # Tab 2: Pending Orders
        order_cols = ["Symbol", "Typ", "Lots", "Limit-Preis", "SL", "TP", ""]
        self._ord_table = self._make_table(order_cols)
        tabs.addTab(self._ord_table, "Orders")

        # Tab 3: Trade-Historie
        hist_cols = ["Symbol", "Richtung", "Lots", "Einstieg", "Ausstieg", "P&L", "Datum"]
        self._hist_table = self._make_table(hist_cols)
        tabs.addTab(self._hist_table, "Historie")

        outer.addWidget(tabs)
        self._tabs = tabs

    def _make_table(self, cols: list) -> QTableWidget:
        t = QTableWidget(0, len(cols))
        t.setHorizontalHeaderLabels(cols)
        t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        t.verticalHeader().setVisible(False)
        t.setShowGrid(False)
        t.setAlternatingRowColors(True)
        t.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        t.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        t.setStyleSheet(
            f"QTableWidget{{background:{PANEL_BG};color:{TEXT_BRIGHT};"
            f"border:none;font-size:11px;gridline-color:{BORDER};}}"
            f"QTableWidget::item{{padding:4px 6px;border-bottom:1px solid {BORDER};}}"
            f"QTableWidget::item:selected{{background:#1e2a3a;color:#fff;}}"
            f"QHeaderView::section{{background:{BG};color:{TEXT};"
            f"font-size:10px;font-weight:bold;padding:4px 6px;"
            f"border:none;border-bottom:1px solid {BORDER};}}"
            f"QTableWidget{{alternate-background-color:#161b28;}}"
        )
        return t

    def _cell(self, text: str, color: str = TEXT_BRIGHT, align=Qt.AlignmentFlag.AlignLeft) -> QTableWidgetItem:
        item = QTableWidgetItem(text)
        item.setForeground(QColor(color))
        item.setTextAlignment(align | Qt.AlignmentFlag.AlignVCenter)
        return item

    # ── Öffentliche API ──────────────────────────────────────────────
    def update_positions(self, positions: List[Dict[str, Any]]):
        """positions: Liste von Dicts mit keys: id, symbol, side, size,
                      entry_price, current_price, sl, tp, pnl"""
        t = self._pos_table
        t.setRowCount(0)
        for pos in positions:
            row = t.rowCount()
            t.insertRow(row)
            pnl    = pos.get("pnl", 0.0)
            pnl_c  = GREEN if pnl >= 0 else RED
            side   = pos.get("side", "").upper()
            side_c = GREEN if side == "BUY" else RED

            t.setItem(row, 0, self._cell(pos.get("symbol", "")))
            t.setItem(row, 1, self._cell(f"{'▲' if side=='BUY' else '▼'} {side}", side_c))
            t.setItem(row, 2, self._cell(f"{pos.get('size', 0):.2f}", align=Qt.AlignmentFlag.AlignRight))
            t.setItem(row, 3, self._cell(f"{pos.get('entry_price', 0):.5f}", align=Qt.AlignmentFlag.AlignRight))
            t.setItem(row, 4, self._cell(f"{pos.get('current_price', 0):.5f}", align=Qt.AlignmentFlag.AlignRight))
            t.setItem(row, 5, self._cell(f"{pos.get('sl', 0):.5f}" if pos.get("sl") else "—", RED, Qt.AlignmentFlag.AlignRight))
            t.setItem(row, 6, self._cell(f"{pos.get('tp', 0):.5f}" if pos.get("tp") else "—", GREEN, Qt.AlignmentFlag.AlignRight))
            t.setItem(row, 7, self._cell(f"{'+'if pnl>=0 else ''}{pnl:.2f} $", pnl_c, Qt.AlignmentFlag.AlignRight))

            # Schließen-Button
            close_btn = QPushButton("✕")
            close_btn.setFixedSize(22, 22)
            close_btn.setStyleSheet(
                f"QPushButton{{background:transparent;color:{RED};border:none;font-size:13px;}}"
                f"QPushButton:hover{{background:#3a1a1a;border-radius:3px;}}"
            )
            pos_id = pos.get("id", "")
            close_btn.clicked.connect(lambda _, pid=pos_id: self.close_requested.emit(pid))
            t.setCellWidget(row, 8, close_btn)
            t.setRowHeight(row, 28)

    def update_history(self, trades: List[Dict[str, Any]]):
        t = self._hist_table
        t.setRowCount(0)
        for tr in trades:
            row = t.rowCount()
            t.insertRow(row)
            pnl   = tr.get("pnl", 0.0)
            pnl_c = GREEN if pnl >= 0 else RED
            side  = tr.get("side", "").upper()
            side_c = GREEN if side == "BUY" else RED
            t.setItem(row, 0, self._cell(tr.get("symbol", "")))
            t.setItem(row, 1, self._cell(f"{'▲' if side=='BUY' else '▼'} {side}", side_c))
            t.setItem(row, 2, self._cell(f"{tr.get('size',0):.2f}", align=Qt.AlignmentFlag.AlignRight))
            t.setItem(row, 3, self._cell(f"{tr.get('entry_price',0):.5f}", align=Qt.AlignmentFlag.AlignRight))
            t.setItem(row, 4, self._cell(f"{tr.get('exit_price',0):.5f}", align=Qt.AlignmentFlag.AlignRight))
            t.setItem(row, 5, self._cell(f"{'+'if pnl>=0 else ''}{pnl:.2f} $", pnl_c, Qt.AlignmentFlag.AlignRight))
            t.setItem(row, 6, self._cell(tr.get("date", ""), TEXT))
            t.setRowHeight(row, 26)


# ── Konto & Risiko ───────────────────────────────────────────────────────────
class AccountPanel(QWidget):
    """
    Rechtes Panel: Konto-Übersicht + Risiko-Einstellungen.
    """
    risk_settings_changed = pyqtSignal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        panel, lay = _panel("KONTO & RISIKO")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(panel)

        # ── Konto-Metriken ────────────────────────────────────────────
        metrics = [
            ("Balance",     "—",   TEXT_BRIGHT),
            ("Equity",      "—",   TEXT_BRIGHT),
            ("Margin",      "—",   TEXT),
            ("Free Margin", "—",   TEXT),
            ("Margin %",    "—",   TEXT),
            ("Tages P&L",   "—",   TEXT_BRIGHT),
        ]
        self._metric_labels: Dict[str, QLabel] = {}
        grid = QGridLayout()
        grid.setSpacing(4)
        for i, (name, val, color) in enumerate(metrics):
            grid.addWidget(_label(name, TEXT, size=10), i, 0)
            v = _label(val, color, bold=True, size=12)
            self._metric_labels[name] = v
            grid.addWidget(v, i, 1, alignment=Qt.AlignmentFlag.AlignRight)
        lay.addLayout(grid)

        lay.addWidget(_sep_h())

        # ── Risiko-Einstellungen ──────────────────────────────────────
        lay.addWidget(_label("RISIKO-EINSTELLUNGEN", TEXT, bold=True, size=10))

        risk_grid = QGridLayout()
        risk_grid.setSpacing(4)

        risk_grid.addWidget(_label("Max. Risiko / Trade (%)", TEXT, size=10), 0, 0)
        self._risk_pct = QDoubleSpinBox()
        self._risk_pct.setRange(0.1, 10.0)
        self._risk_pct.setSingleStep(0.1)
        self._risk_pct.setValue(1.0)
        self._risk_pct.setSuffix(" %")
        self._risk_pct.setStyleSheet(self._spin_style())
        risk_grid.addWidget(self._risk_pct, 0, 1)

        risk_grid.addWidget(_label("Max. offene Positionen", TEXT, size=10), 1, 0)
        self._max_pos = QSpinBox()
        self._max_pos.setRange(1, 20)
        self._max_pos.setValue(3)
        self._max_pos.setStyleSheet(self._spin_style())
        risk_grid.addWidget(self._max_pos, 1, 1)

        risk_grid.addWidget(_label("Tages-Verlustlimit (%)", TEXT, size=10), 2, 0)
        self._daily_loss = QDoubleSpinBox()
        self._daily_loss.setRange(0.0, 20.0)
        self._daily_loss.setSingleStep(0.5)
        self._daily_loss.setValue(3.0)
        self._daily_loss.setSuffix(" %")
        self._daily_loss.setStyleSheet(self._spin_style())
        risk_grid.addWidget(self._daily_loss, 2, 1)

        lay.addLayout(risk_grid)

        apply_btn = QPushButton("Einstellungen übernehmen")
        apply_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        apply_btn.setStyleSheet(
            f"QPushButton{{background:{BLUE};color:#fff;border:none;"
            f"border-radius:4px;padding:6px 10px;font-size:11px;font-weight:bold;}}"
            f"QPushButton:hover{{background:#3a72ff;}}"
        )
        apply_btn.clicked.connect(self._emit_risk_settings)
        lay.addWidget(apply_btn)

        lay.addWidget(_sep_h())

        # ── Lotgrößen-Rechner ─────────────────────────────────────────
        lay.addWidget(_label("LOTGRÖSSEN-RECHNER", TEXT, bold=True, size=10))

        calc_grid = QGridLayout()
        calc_grid.setSpacing(4)

        calc_grid.addWidget(_label("Kontobalance ($)", TEXT, size=10), 0, 0)
        self._calc_balance = QDoubleSpinBox()
        self._calc_balance.setRange(0, 10_000_000)
        self._calc_balance.setValue(10000)
        self._calc_balance.setStyleSheet(self._spin_style())
        calc_grid.addWidget(self._calc_balance, 0, 1)

        calc_grid.addWidget(_label("Risiko (%)", TEXT, size=10), 1, 0)
        self._calc_risk = QDoubleSpinBox()
        self._calc_risk.setRange(0.1, 10.0)
        self._calc_risk.setValue(1.0)
        self._calc_risk.setSuffix(" %")
        self._calc_risk.setStyleSheet(self._spin_style())
        calc_grid.addWidget(self._calc_risk, 1, 1)

        calc_grid.addWidget(_label("Stop Loss (Pips)", TEXT, size=10), 2, 0)
        self._calc_sl_pips = QDoubleSpinBox()
        self._calc_sl_pips.setRange(1, 1000)
        self._calc_sl_pips.setValue(20)
        self._calc_sl_pips.setStyleSheet(self._spin_style())
        calc_grid.addWidget(self._calc_sl_pips, 2, 1)

        lay.addLayout(calc_grid)

        calc_btn = QPushButton("Lotgröße berechnen")
        calc_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        calc_btn.setStyleSheet(
            f"QPushButton{{background:{PANEL_BG};color:{TEXT_BRIGHT};"
            f"border:1px solid {BORDER};border-radius:4px;padding:5px 10px;font-size:11px;}}"
            f"QPushButton:hover{{background:#242a3e;}}"
        )
        calc_btn.clicked.connect(self._calculate_lot)
        lay.addWidget(calc_btn)

        self._calc_result = _label("Ergebnis: —", GOLD, bold=True, size=12)
        lay.addWidget(self._calc_result)

        lay.addStretch()

    def _spin_style(self) -> str:
        return (
            f"QDoubleSpinBox,QSpinBox{{background:{INPUT_BG};color:{TEXT_BRIGHT};"
            f"border:1px solid {BORDER};border-radius:3px;padding:3px 6px;font-size:11px;}}"
            f"QDoubleSpinBox::up-button,QDoubleSpinBox::down-button,"
            f"QSpinBox::up-button,QSpinBox::down-button{{"
            f"background:{PANEL_BG};border:none;width:14px;}}"
        )

    def _emit_risk_settings(self):
        self.risk_settings_changed.emit({
            "risk_pct":   self._risk_pct.value(),
            "max_pos":    self._max_pos.value(),
            "daily_loss": self._daily_loss.value(),
        })

    def _calculate_lot(self):
        balance  = self._calc_balance.value()
        risk_pct = self._calc_risk.value() / 100.0
        sl_pips  = self._calc_sl_pips.value()
        if sl_pips <= 0:
            return
        risk_usd = balance * risk_pct
        # Standardformel: 1 Lot = 10 $ pro Pip (EURUSD)
        lot_size = risk_usd / (sl_pips * 10.0)
        self._calc_result.setText(f"Lotgröße: {lot_size:.2f} Lots  (${risk_usd:.2f} Risiko)")

    # ── Öffentliche API ──────────────────────────────────────────────
    def update_account(self, data: Dict[str, Any]):
        """
        data: {'balance': float, 'equity': float, 'margin': float,
               'free_margin': float, 'margin_pct': float, 'daily_pnl': float}
        """
        mapping = {
            "Balance":     ("balance",     "$"),
            "Equity":      ("equity",      "$"),
            "Margin":      ("margin",      "$"),
            "Free Margin": ("free_margin", "$"),
            "Margin %":    ("margin_pct",  "%"),
            "Tages P&L":   ("daily_pnl",   "$"),
        }
        for display_name, (key, unit) in mapping.items():
            lbl = self._metric_labels.get(display_name)
            if not lbl:
                continue
            val = data.get(key, None)
            if val is None:
                lbl.setText("—")
                continue
            if unit == "$":
                txt = f"${val:,.2f}"
            else:
                txt = f"{val:.1f}%"
            color = TEXT_BRIGHT
            if display_name == "Tages P&L":
                color = GREEN if val >= 0 else RED
                txt = f"{'+'if val>=0 else ''}{txt}"
            elif display_name == "Equity":
                bal = data.get("balance", 0)
                color = GREEN if val >= bal else RED
            lbl.setText(txt)
            lbl.setStyleSheet(f"color:{color};font-size:12px;font-weight:bold;background:transparent;")

        # Lotgrößen-Rechner: Balance auto-füllen
        if "balance" in data:
            self._calc_balance.setValue(data["balance"])


# ── Haupt-Widget ─────────────────────────────────────────────────────────────
class TradingPanel(QWidget):
    """
    Vollständiges Trading-Panel.
    Wird als Tab im MainWindow tab_widget hinzugefügt.

    Externe Schnittstellen:
        order_submitted(dict)       — weiterleiten an CapitalProvider
        close_position(str)         — Position-ID schließen
        risk_settings_changed(dict) — Risiko-Einstellungen speichern

    Update-Methoden (von MainWindow aufrufen):
        update_prices(bid, ask)
        update_positions(list)
        update_account(dict)
        set_symbol(str)
        prefill_sl_tp(sl, tp)
    """

    order_submitted       = pyqtSignal(dict)
    close_position        = pyqtSignal(str)
    risk_settings_changed = pyqtSignal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet(f"background:{BG};")

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Linkes Panel: Order (feste Breite)
        self._order_panel = OrderPanel()
        self._order_panel.setFixedWidth(220)
        self._order_panel.order_submitted.connect(self.order_submitted)
        root.addWidget(self._order_panel)

        root.addWidget(_sep_v())

        # Mittleres Panel: Positionen (flexibel)
        self._positions_panel = PositionsPanel()
        self._positions_panel.close_requested.connect(self.close_position)
        root.addWidget(self._positions_panel, stretch=1)

        root.addWidget(_sep_v())

        # Rechtes Panel: Konto (feste Breite)
        self._account_panel = AccountPanel()
        self._account_panel.setFixedWidth(260)
        self._account_panel.risk_settings_changed.connect(self.risk_settings_changed)
        root.addWidget(self._account_panel)

    # ── Öffentliche API ──────────────────────────────────────────────
    def update_prices(self, bid: float, ask: float):
        self._order_panel.update_prices(bid, ask)

    def update_positions(self, positions: list):
        self._positions_panel.update_positions(positions)

    def update_history(self, trades: list):
        self._positions_panel.update_history(trades)

    def update_account(self, data: dict):
        self._account_panel.update_account(data)

    def set_symbol(self, symbol: str):
        self._order_panel.set_symbol(symbol)

    def prefill_sl_tp(self, sl: float, tp: float):
        self._order_panel.prefill_sl_tp(sl, tp)

    def show_order_result(self, result: dict) -> None:
        """Order-Bestätigungs-Ergebnis ans OrderPanel weiterleiten."""
        self._order_panel.show_order_result(result)

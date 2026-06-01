#!/usr/bin/env python3
"""
WaveBasis Pro - Hauptprogramm
"""

import sys
import logging
import faulthandler
import signal

logging.basicConfig(
    filename="wavebasis_error.log",
    level=logging.DEBUG,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)

# faulthandler: SIGUSR1 existiert nur auf Unix – auf Windows überspringen
try:
    faulthandler.register(signal.SIGUSR1)
except (AttributeError, OSError):
    pass  # Windows hat kein SIGUSR1

from PyQt6.QtWidgets import QApplication
from ui.main_window import MainWindow


def load_stylesheet(app: QApplication) -> None:
    """Lädt ui/style.qss und wendet sie auf die gesamte App an."""
    try:
        with open("ui/style.qss", "r", encoding="utf-8") as f:
            style = f.read()
        app.setStyleSheet(style)
        print("Successfully loaded Dark-Slate Theme.")
    except FileNotFoundError:
        print("Warning: ui/style.qss not found. Using default style.")
    except Exception as exc:
        logging.warning("Stylesheet konnte nicht geladen werden: %s", exc)


def main():
    try:
        app = QApplication(sys.argv)
        app.setApplicationName("WaveBasis Pro")

        load_stylesheet(app)

        window = MainWindow()
        window.show()

        sys.exit(app.exec())
    except Exception:
        logging.exception("Unerwarteter Fehler beim Start")
        raise

if __name__ == "__main__":
    main()

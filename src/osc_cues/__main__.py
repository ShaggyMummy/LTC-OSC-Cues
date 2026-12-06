"""`python -m osc_cues`"""

from __future__ import annotations

import sys


def main() -> None:
    from PySide6.QtWidgets import QApplication

    from osc_cues.ui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName("OSC-Cues")
    app.setOrganizationName("OSC-Cues")
    app.setStyle("Fusion")
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()

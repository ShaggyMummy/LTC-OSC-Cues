"""`python -m osc_cues`"""

from __future__ import annotations

import sys


def main() -> None:
    from PySide6.QtWidgets import QApplication

    from osc_cues.ui.main_window import MainWindow

    # Do not set QT_QPA_PLATFORM here. Qt 6 uses Wayland when the session is
    # Wayland and X11 (xcb) otherwise. Override it in the environment only
    # when a compositor misbehaves.
    app = QApplication(sys.argv)
    app.setApplicationName("OSC-Cues")
    app.setOrganizationName("OSC-Cues")
    app.setStyle("Fusion")
    window = MainWindow()
    window.runtime.log("info", f"Qt platform {app.platformName()}")
    window.show()
    if "--check" in sys.argv:
        # Headless launch check (QT_QPA_PLATFORM=offscreen). Build the window
        # and exit without waiting for the operator.
        app.processEvents()
        window._dirty = False
        window.close()
        sys.exit(0)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()

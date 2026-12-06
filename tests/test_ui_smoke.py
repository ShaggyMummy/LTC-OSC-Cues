"""The window comes up, and the generator fires a cue through the real UI timer."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from osc_cues.ui.main_window import MainWindow


def test_generator_play_fires_a_cue() -> None:
    app = QApplication.instance() or QApplication([])
    window = MainWindow()
    window.show()
    QTest.qWait(50)
    window.generator_box.setChecked(True)
    before = len(window.runtime.show.cues)
    window.add_button.click()
    assert len(window.runtime.show.cues) == before + 1
    window.play_button.click()
    QTest.qWait(250)
    assert window.tc_label.text() not in ("", "--:--:--:--")
    assert "Tick error" not in window.status_label.text()
    assert window.pill.text() in ("LOCKED", "FREEWHEEL", "HOLD", "STOPPED")
    assert any("FIRE" in line for line in window.runtime.messages), window.runtime.messages[-5:]
    window.panic_button.click()
    assert any("PANIC" in line or "EJECT" in line for line in window.runtime.messages)
    # The panic must not immediately re-fire that same cue on the next tick.
    fires = [line for line in window.runtime.messages if "FIRE" in line]
    QTest.qWait(150)
    fires_after = [line for line in window.runtime.messages if "FIRE" in line]
    assert fires_after == fires
    window._dirty = False
    window.close()
    app.processEvents()

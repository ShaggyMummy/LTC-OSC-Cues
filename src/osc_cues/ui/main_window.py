"""Operator window.

The timecode, the cue that owns the playhead, and the log stay visible.
Targets, eject messages, and the rehearsal generator live on tabs so they
are there when the show is being built and out of the way when it is running.
"""

from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtGui import QAction, QColor, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QSplitter,
    QStatusBar,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from osc_cues.audio import AudioInput, InputDevice
from osc_cues.generator import TimecodeGenerator
from osc_cues.ltc import DecodedFrame
from osc_cues.model import Cue, EjectMessage, OscArg, Target, default_show, format_args, new_id, parse_args
from osc_cues.oscio import OscReceiver
from osc_cues.runtime import Runtime
from osc_cues.showfile import export_cues_csv, import_cues_csv, load_show, save_show
from osc_cues.timecode import Rate, Timecode, parse_timecode
from osc_cues.ui.widgets import THEME, LevelMeter, StatusPill

COL_ON = 0
COL_START = 1
COL_END = 2
COL_LABEL = 3
COL_TARGET = 4
COL_ADDRESS = 5
COL_ARGS = 6
COL_RETRY = 7
COL_STATUS = 8
COL_FIRE = 9

_IDLE = QColor("#14171c")
_ACTIVE = QColor("#3a3014")
_PENDING = QColor("#3d3418")
_CONFIRMED = QColor("#16321f")
_SENT = QColor("#1a3048")
_FAILED = QColor("#4a1c1c")


def app_dir() -> Path:
    path = Path.home() / ".osc-cues"
    path.mkdir(parents=True, exist_ok=True)
    return path


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("OSC-Cues")
        self.resize(1240, 860)
        self.setStyleSheet(THEME)

        self.runtime = Runtime(default_show())
        self.audio = AudioInput()
        self.receiver = OscReceiver()
        self.generator = TimecodeGenerator(Rate.F30)
        self.settings_store = QSettings("OSC-Cues", "OSC-Cues")
        self.path: Path | None = None
        self._dirty = False
        self._loading = False
        self._log_shown = 0
        self._gen_last: int | None = None
        self._log_file = (app_dir() / "osc-cues.log").open("a", encoding="utf-8")

        self._build_ui()
        self._build_menu()
        self._fill_from_show()
        self._restore_session()

        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self._tick)
        self.timer.start()
        self.autosave_timer = QTimer(self)
        self.autosave_timer.setInterval(20_000)
        self.autosave_timer.timeout.connect(self._autosave)
        self.autosave_timer.start()
        self._restart_receiver()

    # --- construction -------------------------------------------------

    def _build_ui(self) -> None:
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(8)

        header = QHBoxLayout()
        self.tc_label = QLabel("--:--:--:--")
        self.tc_label.setObjectName("timecode")
        header.addWidget(self.tc_label, 1)
        side = QVBoxLayout()
        self.pill = StatusPill("NO LOCK")
        self.pill.set_state("NO LOCK", "#2a2a2a", "#9a9a9a")
        self.fps_label = QLabel("fps —")
        self.fps_label.setObjectName("meta")
        self.dir_label = QLabel("")
        self.dir_label.setObjectName("meta")
        self.raw_label = QLabel("")
        self.raw_label.setObjectName("hint")
        side.addWidget(self.pill)
        side.addWidget(self.fps_label)
        side.addWidget(self.dir_label)
        side.addWidget(self.raw_label)
        header.addLayout(side)
        layout.addLayout(header)

        self.banner = QLabel("")
        self.banner.setObjectName("banner")
        self.banner.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.banner.hide()
        layout.addWidget(self.banner)

        io = QHBoxLayout()
        self.device_combo = QComboBox()
        self.device_combo.setMinimumWidth(280)
        self.channel_combo = QComboBox()
        self.channel_combo.setMinimumWidth(70)
        refresh = QPushButton("Refresh")
        refresh.clicked.connect(self._refresh_devices)
        self.meter = LevelMeter()
        self.level_label = QLabel("level —")
        self.level_label.setObjectName("hint")
        io.addWidget(QLabel("Input"))
        io.addWidget(self.device_combo, 1)
        io.addWidget(QLabel("Ch"))
        io.addWidget(self.channel_combo)
        io.addWidget(refresh)
        io.addWidget(self.meter)
        io.addWidget(self.level_label)
        layout.addLayout(io)
        self.device_combo.currentIndexChanged.connect(self._device_changed)
        self.channel_combo.currentIndexChanged.connect(self._channel_changed)

        self.active_label = QLabel("ACTIVE  —")
        self.active_label.setObjectName("meta")
        self.next_label = QLabel("NEXT  —")
        self.next_label.setObjectName("meta")
        self.go_button = QPushButton("GO")
        self.go_button.setObjectName("go")
        self.go_button.setToolTip("Fire the next cue (Ctrl+Enter)")
        self.go_button.setShortcut(QKeySequence("Ctrl+Return"))
        self.go_button.clicked.connect(self._go)
        self.panic_button = QPushButton("EJECT / PANIC")
        self.panic_button.setObjectName("panic")
        self.panic_button.setToolTip("Send the eject list now. The current range does not re-fire until you leave it or relocate.")
        self.panic_button.clicked.connect(self._panic)
        self.eject_enabled = QCheckBox("Eject clips when timecode is lost")
        self.eject_enabled.toggled.connect(self._settings_changed)
        go_row = QHBoxLayout()
        go_row.addWidget(self.active_label, 1)
        go_row.addWidget(self.next_label, 1)
        go_row.addWidget(self.go_button)
        go_row.addWidget(self.panic_button)
        go_row.addWidget(self.eject_enabled)
        layout.addLayout(go_row)

        self.table = QTableWidget(0, 10)
        self.table.setHorizontalHeaderLabels(
            ["On", "Start", "End", "Label", "Target", "OSC address", "Arguments", "Retries", "Status", ""]
        )
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.verticalHeader().setVisible(True)
        self.table.horizontalHeader().setSectionResizeMode(COL_LABEL, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(COL_ADDRESS, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(COL_ARGS, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(COL_ON, 36)
        self.table.setColumnWidth(COL_START, 110)
        self.table.setColumnWidth(COL_END, 110)
        self.table.setColumnWidth(COL_FIRE, 64)
        self.table.itemChanged.connect(self._cue_item_changed)
        args_header = self.table.horizontalHeaderItem(COL_ARGS)
        end_header = self.table.horizontalHeaderItem(COL_END)
        if args_header is not None:
            args_header.setToolTip('int:1; float:0.5; string:"hello"; bool:true')
        if end_header is not None:
            end_header.setToolTip(
                "Shown range end. Clear the cell to use the show window (default 15 minutes)."
            )

        buttons = QHBoxLayout()
        for text, slot in (
            ("Add", self._add_cue),
            ("Remove", self._remove_cues),
            ("Duplicate", self._duplicate_cue),
            ("Up", self._move_cue_up),
            ("Down", self._move_cue_down),
            ("Sort by time", self._sort_cues),
        ):
            button = QPushButton(text)
            button.clicked.connect(slot)
            buttons.addWidget(button)
            if text == "Add":
                self.add_button = button
        buttons.addStretch(1)
        hint = QLabel('Arguments: int:1; float:0.5; string:"go"; bool:true')
        hint.setObjectName("hint")
        buttons.addWidget(hint)

        cue_page = QWidget()
        cue_layout = QVBoxLayout(cue_page)
        cue_layout.setContentsMargins(0, 0, 0, 0)
        cue_layout.addLayout(buttons)
        cue_layout.addWidget(self.table)

        self.tabs = QTabWidget()
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(1000)
        self.tabs.addTab(self.log, "Log")
        self.tabs.addTab(self._build_targets_tab(), "Targets")
        self.tabs.addTab(self._build_timing_tab(), "Timing && eject")
        self.tabs.addTab(self._build_generator_tab(), "Generator")

        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.addWidget(cue_page)
        splitter.addWidget(self.tabs)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        layout.addWidget(splitter, 1)
        self.splitter = splitter

        status = QStatusBar()
        self.setStatusBar(status)
        self.status_label = QLabel("Ready")
        status.addWidget(self.status_label, 1)

    def _build_targets_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.target_table = QTableWidget(0, 5)
        self.target_table.setHorizontalHeaderLabels(["Name", "Host", "Port", "Confirm", ""])
        confirm_header = self.target_table.horizontalHeaderItem(3)
        if confirm_header is not None:
            confirm_header.setToolTip(
                "Expect an OSC echo. On for Resolume. Off for Protokol and other listen-only targets."
            )
        self.target_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.target_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.target_table.itemChanged.connect(self._target_item_changed)
        layout.addWidget(self.target_table)
        row = QHBoxLayout()
        add = QPushButton("Add target")
        remove = QPushButton("Remove target")
        add.clicked.connect(self._add_target)
        remove.clicked.connect(self._remove_target)
        row.addWidget(add)
        row.addWidget(remove)
        row.addStretch(1)
        note = QLabel(
            "Confirm waits for an echo (Resolume). Leave it off for Protokol. "
            "Test sends /osc-cues/test. Resolume's default input is 127.0.0.1:7000."
        )
        note.setObjectName("hint")
        row.addWidget(note)
        layout.addLayout(row)
        return page

    def _build_timing_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        form_host = QWidget()
        form = QFormLayout(form_host)
        self.offset_edit = QLineEdit()
        self.offset_edit.setPlaceholderText("00:00:00:00 or -00:00:01:00")
        self.offset_edit.editingFinished.connect(self._settings_changed)
        self.window_edit = QLineEdit()
        self.window_edit.setToolTip("How long a cue stays active when it has no end of its own. Not a fixed show length.")
        self.window_edit.editingFinished.connect(self._settings_changed)
        self.fps_combo = QComboBox()
        for rate in (Rate.F24, Rate.F25, Rate.F2997DF, Rate.F30):
            self.fps_combo.addItem(rate.label, rate.value)
        self.fps_combo.currentIndexChanged.connect(self._nominal_fps_changed)
        self.freewheel_spin = self._ms_spin(0, 10_000)
        self.loss_spin = self._ms_spin(100, 60_000)
        self.confirm_spin = self._ms_spin(50, 10_000)
        self.retry_spin = QSpinBox()
        self.retry_spin.setRange(0, 10)
        self.jump_spin = QSpinBox()
        self.jump_spin.setRange(0, 100)
        self.port_spin = QSpinBox()
        self.port_spin.setRange(1, 65535)
        for spin in (self.freewheel_spin, self.loss_spin, self.confirm_spin, self.retry_spin, self.jump_spin):
            spin.valueChanged.connect(self._settings_changed)
        self.port_spin.valueChanged.connect(self._port_changed)
        form.addRow("Timecode offset", self.offset_edit)
        form.addRow("Default cue window", self.window_edit)
        form.addRow("Show fps (before lock / generator)", self.fps_combo)
        form.addRow("Freewheel (ms)", self.freewheel_spin)
        form.addRow("Timecode-loss eject (ms)", self.loss_spin)
        form.addRow("Confirm timeout (ms)", self.confirm_spin)
        form.addRow("Default retries", self.retry_spin)
        form.addRow("Jump tolerance (frames)", self.jump_spin)
        form.addRow("OSC receive port", self.port_spin)
        layout.addWidget(form_host)

        eject_box = QGroupBox("Eject messages (sent once on timecode loss, and by Panic)")
        eject_layout = QVBoxLayout(eject_box)
        self.eject_table = QTableWidget(0, 3)
        self.eject_table.setHorizontalHeaderLabels(["Target", "OSC address", "Arguments"])
        self.eject_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.eject_table.itemChanged.connect(self._eject_item_changed)
        eject_layout.addWidget(self.eject_table)
        row = QHBoxLayout()
        add = QPushButton("Add eject")
        remove = QPushButton("Remove eject")
        add.clicked.connect(self._add_eject)
        remove.clicked.connect(self._remove_eject)
        row.addWidget(add)
        row.addWidget(remove)
        row.addStretch(1)
        eject_layout.addLayout(row)
        layout.addWidget(eject_box, 1)
        return page

    def _build_generator_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.generator_box = QCheckBox("Run the internal generator (ignore the audio input)")
        self.generator_box.toggled.connect(self._generator_toggled)
        layout.addWidget(self.generator_box)
        row = QHBoxLayout()
        self.gen_fps = QComboBox()
        for rate in (Rate.F24, Rate.F25, Rate.F2997DF, Rate.F30):
            self.gen_fps.addItem(rate.label, rate.value)
        self.gen_fps.currentIndexChanged.connect(self._generator_rate_changed)
        self.gen_tc = QLineEdit("01:00:00:00")
        self.locate_button = QPushButton("Locate")
        self.play_button = QPushButton("Play")
        self.stop_button = QPushButton("Stop")
        self.reverse_box = QCheckBox("Reverse")
        self.locate_button.clicked.connect(self._generator_locate)
        self.play_button.clicked.connect(self._generator_play)
        self.stop_button.clicked.connect(self._generator_stop)
        self.reverse_box.toggled.connect(self._generator_reverse)
        row.addWidget(QLabel("fps"))
        row.addWidget(self.gen_fps)
        row.addWidget(QLabel("Timecode"))
        row.addWidget(self.gen_tc)
        row.addWidget(self.locate_button)
        row.addWidget(self.play_button)
        row.addWidget(self.stop_button)
        row.addWidget(self.reverse_box)
        row.addStretch(1)
        layout.addLayout(row)
        note = QLabel(
            "Locate or play sends the cue whose range contains the generator, "
            "the same way locking onto a tape mid-song does. "
            "A WAV of real LTC can be made with: python -m osc_cues.ltc.encode -o ltc.wav"
        )
        note.setWordWrap(True)
        note.setObjectName("hint")
        layout.addWidget(note)
        layout.addStretch(1)
        return page

    def _build_menu(self) -> None:
        file_menu = self.menuBar().addMenu("File")
        new_action = QAction("New", self)
        new_action.setShortcut(QKeySequence.StandardKey.New)
        new_action.triggered.connect(self._new_show)
        open_action = QAction("Open…", self)
        open_action.setShortcut(QKeySequence.StandardKey.Open)
        open_action.triggered.connect(self._open_show)
        save_action = QAction("Save", self)
        save_action.setShortcut(QKeySequence.StandardKey.Save)
        save_action.triggered.connect(self._save)
        save_as = QAction("Save As…", self)
        save_as.setShortcut(QKeySequence.StandardKey.SaveAs)
        save_as.triggered.connect(self._save_as)
        imp = QAction("Import cue CSV…", self)
        imp.triggered.connect(self._import_csv)
        exp = QAction("Export cue CSV…", self)
        exp.triggered.connect(self._export_csv)
        quit_action = QAction("Quit", self)
        quit_action.setShortcut(QKeySequence.StandardKey.Quit)
        quit_action.triggered.connect(self.close)
        file_menu.addAction(new_action)
        file_menu.addAction(open_action)
        file_menu.addAction(save_action)
        file_menu.addAction(save_as)
        file_menu.addSeparator()
        file_menu.addAction(imp)
        file_menu.addAction(exp)
        file_menu.addSeparator()
        self.recent_menu = file_menu.addMenu("Recent")
        file_menu.addSeparator()
        file_menu.addAction(quit_action)
        self._rebuild_recent_menu()

    def _ms_spin(self, low: int, high: int) -> QSpinBox:
        spin = QSpinBox()
        spin.setRange(low, high)
        spin.setSingleStep(50)
        return spin

    # --- show binding -------------------------------------------------

    def _nominal_rate(self) -> Rate:
        value = self.fps_combo.currentData()
        try:
            return Rate.parse(str(value or "30"))
        except ValueError:
            return Rate.F30

    def _display_rate(self) -> Rate:
        tc = self.runtime.clock.timecode
        if tc is not None:
            return tc.rate
        return self._nominal_rate()

    def _mark_dirty(self) -> None:
        if not self._loading:
            self._dirty = True
            self._retitle()

    def _retitle(self) -> None:
        name = self.path.name if self.path else "untitled"
        star = "*" if self._dirty else ""
        self.setWindowTitle(f"{star}{name} — OSC-Cues")

    def _fill_from_show(self) -> None:
        self._loading = True
        show = self.runtime.show
        settings = show.settings
        self.offset_edit.setText(settings.timecode_offset)
        self.window_edit.setText(settings.default_window)
        self._set_combo_value(self.fps_combo, settings.nominal_fps)
        self._set_combo_value(self.gen_fps, settings.nominal_fps)
        self.freewheel_spin.setValue(settings.freewheel_ms)
        self.loss_spin.setValue(settings.loss_timeout_ms)
        self.confirm_spin.setValue(settings.confirm_timeout_ms)
        self.retry_spin.setValue(settings.default_retry_count)
        self.jump_spin.setValue(settings.jump_tolerance_frames)
        self.port_spin.setValue(settings.osc_input_port)
        self.eject_enabled.setChecked(settings.eject_enabled)
        self._rebuild_targets()
        self._rebuild_ejects()
        self._rebuild_cues()
        self._loading = False
        self._retitle()

    def _set_combo_value(self, combo: QComboBox, value: str) -> None:
        for index in range(combo.count()):
            if combo.itemData(index) == value or combo.itemText(index) == value:
                combo.setCurrentIndex(index)
                return

    def _read_settings(self) -> None:
        if self._loading:
            return
        settings = self.runtime.show.settings
        settings.timecode_offset = self.offset_edit.text().strip() or "00:00:00:00"
        window = self.window_edit.text().strip() or "00:15:00:00"
        try:
            parse_timecode(window, self._nominal_rate())
            settings.default_window = window
        except ValueError:
            self.status_label.setText(f"Window {window!r} is not a timecode; keeping {settings.default_window}")
        settings.nominal_fps = str(self.fps_combo.currentData() or "30")
        settings.freewheel_ms = self.freewheel_spin.value()
        settings.loss_timeout_ms = self.loss_spin.value()
        if settings.loss_timeout_ms <= settings.freewheel_ms:
            settings.loss_timeout_ms = settings.freewheel_ms + 50
            self.loss_spin.blockSignals(True)
            self.loss_spin.setValue(settings.loss_timeout_ms)
            self.loss_spin.blockSignals(False)
        settings.confirm_timeout_ms = self.confirm_spin.value()
        settings.default_retry_count = self.retry_spin.value()
        settings.jump_tolerance_frames = self.jump_spin.value()
        settings.osc_input_port = self.port_spin.value()
        settings.eject_enabled = self.eject_enabled.isChecked()
        settings.audio_channel = max(0, self.channel_combo.currentIndex())
        device = self.device_combo.currentData()
        settings.audio_device = device.name if isinstance(device, InputDevice) else None
        self.runtime.apply_settings(settings)
        self.runtime.engine.default_window = settings.default_window

    def _settings_changed(self) -> None:
        if self._loading:
            return
        self._read_settings()
        self._mark_dirty()

    def _nominal_fps_changed(self) -> None:
        if self._loading:
            return
        self._read_settings()
        rate = self._nominal_rate()
        self.generator.set_rate(rate)
        self._loading = True
        self._set_combo_value(self.gen_fps, rate.value)
        self._loading = False
        self._mark_dirty()

    def _port_changed(self) -> None:
        if self._loading:
            return
        self._read_settings()
        self._restart_receiver()
        self._mark_dirty()

    def _restart_receiver(self) -> None:
        error = self.receiver.start(self.runtime.show.settings.osc_input_port)
        if error:
            self.runtime.log("error", error)
            self.status_label.setText(error)
        else:
            self.status_label.setText(f"Listening for OSC echoes on port {self.receiver.port}")

    # --- targets, ejects, cues ----------------------------------------

    def _rebuild_targets(self) -> None:
        self._loading = True
        table = self.target_table
        table.blockSignals(True)
        table.setRowCount(0)
        for target in self.runtime.show.targets:
            row = table.rowCount()
            table.insertRow(row)
            table.setItem(row, 0, self._text_item(target.name))
            table.setItem(row, 1, self._text_item(target.host))
            port = self._text_item(str(target.port))
            table.setItem(row, 2, port)
            confirm = QTableWidgetItem()
            confirm.setFlags(
                Qt.ItemFlag.ItemIsUserCheckable
                | Qt.ItemFlag.ItemIsEnabled
                | Qt.ItemFlag.ItemIsSelectable
            )
            confirm.setCheckState(
                Qt.CheckState.Checked if target.expect_confirmation else Qt.CheckState.Unchecked
            )
            table.setItem(row, 3, confirm)
            button = QPushButton("Test")
            button.clicked.connect(lambda _=False, tid=target.id: self.runtime.test_target(tid))
            table.setCellWidget(row, 4, button)
        table.blockSignals(False)
        self._loading = False

    def _target_item_changed(self, item: QTableWidgetItem) -> None:
        if self._loading:
            return
        row = item.row()
        targets = self.runtime.show.targets
        if row >= len(targets):
            return
        target = targets[row]
        if item.column() == 0:
            target.name = item.text().strip() or target.name
        elif item.column() == 1:
            target.host = item.text().strip() or "127.0.0.1"
        elif item.column() == 2:
            try:
                target.port = int(item.text().strip())
            except ValueError:
                item.setText(str(target.port))
                return
        elif item.column() == 3:
            target.expect_confirmation = item.checkState() == Qt.CheckState.Checked
        self._refresh_target_combos()
        self._mark_dirty()

    def _add_target(self) -> None:
        self.runtime.show.targets.append(
            Target(id=new_id(), name="Target", host="127.0.0.1", port=8000, expect_confirmation=False)
        )
        self._rebuild_targets()
        self._refresh_target_combos()
        self._mark_dirty()

    def _remove_target(self) -> None:
        rows = sorted({index.row() for index in self.target_table.selectedIndexes()}, reverse=True)
        if not rows:
            return
        for row in rows:
            if 0 <= row < len(self.runtime.show.targets):
                del self.runtime.show.targets[row]
        self._rebuild_targets()
        self._rebuild_cues()
        self._rebuild_ejects()
        self._mark_dirty()

    def _rebuild_ejects(self) -> None:
        self._loading = True
        table = self.eject_table
        table.blockSignals(True)
        table.setRowCount(0)
        for message in self.runtime.show.settings.eject_messages:
            row = table.rowCount()
            table.insertRow(row)
            table.setCellWidget(row, 0, self._target_combo(message.target_id, self._eject_target_changed, message))
            table.setItem(row, 1, self._text_item(message.address))
            table.setItem(row, 2, self._text_item(format_args(message.args)))
        table.blockSignals(False)
        self._loading = False

    def _eject_target_changed(self, message: EjectMessage, combo: QComboBox) -> None:
        if self._loading:
            return
        message.target_id = str(combo.currentData() or "")
        self._mark_dirty()

    def _eject_item_changed(self, item: QTableWidgetItem) -> None:
        if self._loading:
            return
        row = item.row()
        messages = self.runtime.show.settings.eject_messages
        if row >= len(messages):
            return
        message = messages[row]
        if item.column() == 1:
            message.address = item.text().strip()
        elif item.column() == 2:
            try:
                message.args = parse_args(item.text())
                item.setBackground(QColor("#101318"))
            except ValueError as exc:
                item.setBackground(_FAILED)
                self.status_label.setText(str(exc))
                return
        self._mark_dirty()

    def _add_eject(self) -> None:
        target_id = self.runtime.show.targets[0].id if self.runtime.show.targets else ""
        self.runtime.show.settings.eject_messages.append(
            EjectMessage(target_id=target_id, address="/composition/layers/1/clear")
        )
        self._rebuild_ejects()
        self._mark_dirty()

    def _remove_eject(self) -> None:
        rows = sorted({index.row() for index in self.eject_table.selectedIndexes()}, reverse=True)
        for row in rows:
            messages = self.runtime.show.settings.eject_messages
            if 0 <= row < len(messages):
                del messages[row]
        self._rebuild_ejects()
        self._mark_dirty()

    def _rebuild_cues(self, select_id: str | None = None) -> None:
        self._loading = True
        table = self.table
        table.blockSignals(True)
        table.setRowCount(0)
        rate = self._display_rate()
        for cue in self.runtime.show.cues:
            row = table.rowCount()
            table.insertRow(row)
            enabled = QTableWidgetItem()
            enabled.setFlags(
                Qt.ItemFlag.ItemIsUserCheckable
                | Qt.ItemFlag.ItemIsEnabled
                | Qt.ItemFlag.ItemIsSelectable
            )
            enabled.setCheckState(
                Qt.CheckState.Checked if cue.enabled else Qt.CheckState.Unchecked
            )
            table.setItem(row, COL_ON, enabled)
            table.setItem(row, COL_START, self._text_item(cue.start))
            end_item = self._text_item(self.runtime.engine.end_text(cue, rate))
            if not cue.end and not cue.duration:
                end_item.setForeground(QColor("#8d97a5"))
            table.setItem(row, COL_END, end_item)
            table.setItem(row, COL_LABEL, self._text_item(cue.label))
            table.setCellWidget(row, COL_TARGET, self._target_combo(cue.target_id, self._cue_target_changed, cue))
            table.setItem(row, COL_ADDRESS, self._text_item(cue.address))
            table.setItem(row, COL_ARGS, self._text_item(format_args(cue.args)))
            retry = self._text_item("" if cue.retry_count is None else str(cue.retry_count))
            table.setItem(row, COL_RETRY, retry)
            status = QTableWidgetItem(self.runtime.confirm.state(cue.id))
            status.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            table.setItem(row, COL_STATUS, status)
            button = QPushButton("Fire")
            button.clicked.connect(lambda _=False, cid=cue.id: self._fire_cue(cid))
            table.setCellWidget(row, COL_FIRE, button)
            if cue.id == select_id:
                table.selectRow(row)
        table.blockSignals(False)
        self._loading = False

    def _text_item(self, text: str) -> QTableWidgetItem:
        item = QTableWidgetItem(text)
        item.setFlags(
            Qt.ItemFlag.ItemIsEditable
            | Qt.ItemFlag.ItemIsEnabled
            | Qt.ItemFlag.ItemIsSelectable
        )
        return item

    def _target_combo(self, target_id: str, callback, owner) -> QComboBox:
        combo = QComboBox()
        for target in self.runtime.show.targets:
            combo.addItem(target.name, target.id)
        index = combo.findData(target_id)
        combo.blockSignals(True)
        combo.setCurrentIndex(index if index >= 0 else -1)
        combo.blockSignals(False)
        combo.currentIndexChanged.connect(lambda _i, o=owner, box=combo: callback(o, box))
        return combo

    def _refresh_target_combos(self) -> None:
        self._loading = True
        for row, cue in enumerate(self.runtime.show.cues):
            widget = self.table.cellWidget(row, COL_TARGET)
            if isinstance(widget, QComboBox):
                self._refill_combo(widget, cue.target_id)
        for row, message in enumerate(self.runtime.show.settings.eject_messages):
            widget = self.eject_table.cellWidget(row, 0)
            if isinstance(widget, QComboBox):
                self._refill_combo(widget, message.target_id)
        self._loading = False

    def _refill_combo(self, combo: QComboBox, target_id: str) -> None:
        combo.blockSignals(True)
        combo.clear()
        for target in self.runtime.show.targets:
            combo.addItem(target.name, target.id)
        index = combo.findData(target_id)
        combo.setCurrentIndex(index if index >= 0 else -1)
        combo.blockSignals(False)

    def _cue_target_changed(self, cue: Cue, combo: QComboBox) -> None:
        if self._loading:
            return
        cue.target_id = str(combo.currentData() or "")
        self._mark_dirty()

    def _cue_item_changed(self, item: QTableWidgetItem) -> None:
        if self._loading:
            return
        row = item.row()
        cues = self.runtime.show.cues
        if row >= len(cues) or item.column() == COL_STATUS:
            return
        cue = cues[row]
        rate = self._display_rate()
        text = item.text().strip()
        column = item.column()
        if column == COL_ON:
            cue.enabled = item.checkState() == Qt.CheckState.Checked
        elif column == COL_START:
            try:
                cue.start = parse_timecode(text, rate).format()
            except ValueError as exc:
                item.setBackground(_FAILED)
                self.status_label.setText(str(exc))
                return
            self._rewrite_cell(item, cue.start)
            item.setBackground(_IDLE)
        elif column == COL_END:
            if not text:
                cue.end = None
                cue.duration = None
            else:
                try:
                    cue.end = parse_timecode(text, rate).format()
                    cue.duration = None
                except ValueError as exc:
                    item.setBackground(_FAILED)
                    self.status_label.setText(str(exc))
                    return
                self._rewrite_cell(item, cue.end or "")
                item.setBackground(_IDLE)
                item.setForeground(QColor("#e8e8e8"))
        elif column == COL_LABEL:
            cue.label = text
        elif column == COL_ADDRESS:
            cue.address = text
        elif column == COL_ARGS:
            try:
                cue.args = parse_args(text)
            except ValueError as exc:
                item.setBackground(_FAILED)
                self.status_label.setText(str(exc))
                return
            self._rewrite_cell(item, format_args(cue.args))
            item.setBackground(_IDLE)
        elif column == COL_RETRY:
            if not text:
                cue.retry_count = None
            else:
                try:
                    cue.retry_count = max(0, int(text))
                except ValueError:
                    item.setBackground(_FAILED)
                    return
                self._rewrite_cell(item, str(cue.retry_count))
        self._mark_dirty()

    def _rewrite_cell(self, item: QTableWidgetItem, text: str) -> None:
        """Replace cell text without re-entering the change handler."""
        if item.text() == text:
            return
        self._loading = True
        item.setText(text)
        self._loading = False

    def _add_cue(self) -> None:
        tc = self.runtime.clock.timecode
        start = tc.format() if tc is not None else "00:00:00:00"
        target_id = self.runtime.show.targets[0].id if self.runtime.show.targets else ""
        cue = Cue(
            id=new_id(),
            enabled=True,
            start=start,
            label="Cue",
            target_id=target_id,
            address="/composition/layers/1/clips/1/connect",
            args=[OscArg("int", 1)],
        )
        self.runtime.show.cues.append(cue)
        self._rebuild_cues(select_id=cue.id)
        self._mark_dirty()

    def _selected_rows(self) -> list[int]:
        return sorted({index.row() for index in self.table.selectedIndexes()})

    def _remove_cues(self) -> None:
        rows = self._selected_rows()
        if not rows:
            return
        for row in reversed(rows):
            if 0 <= row < len(self.runtime.show.cues):
                del self.runtime.show.cues[row]
        self._rebuild_cues()
        self._mark_dirty()

    def _duplicate_cue(self) -> None:
        rows = self._selected_rows()
        if not rows:
            return
        source = self.runtime.show.cues[rows[0]]
        copy = Cue(
            id=new_id(),
            enabled=source.enabled,
            start=source.start,
            end=source.end,
            duration=source.duration,
            label=source.label,
            target_id=source.target_id,
            address=source.address,
            args=[OscArg(arg.kind, arg.value) for arg in source.args],
            retry_count=source.retry_count,
        )
        self.runtime.show.cues.insert(rows[0] + 1, copy)
        self._rebuild_cues(select_id=copy.id)
        self._mark_dirty()

    def _move_cue(self, delta: int) -> None:
        rows = self._selected_rows()
        if len(rows) != 1:
            return
        row = rows[0]
        dest = row + delta
        cues = self.runtime.show.cues
        if dest < 0 or dest >= len(cues):
            return
        cues[row], cues[dest] = cues[dest], cues[row]
        self._rebuild_cues(select_id=cues[dest].id)
        self._mark_dirty()

    def _move_cue_up(self) -> None:
        self._move_cue(-1)

    def _move_cue_down(self) -> None:
        self._move_cue(1)

    def _sort_cues(self) -> None:
        rate = self._display_rate()

        def key(cue: Cue) -> tuple:
            try:
                return (parse_timecode(cue.start, rate).to_frame_index(), cue.label)
            except ValueError:
                return (10**12, cue.label)

        self.runtime.show.cues.sort(key=key)
        self._rebuild_cues()
        self._mark_dirty()

    def _fire_cue(self, cue_id: str) -> None:
        self.runtime.manual_fire(cue_id, time.monotonic())

    def _go(self) -> None:
        snap = self.runtime.snapshot(self._display_rate())
        if snap.next_id is None:
            self.runtime.log("warn", "GO with no next cue")
            return
        self.runtime.manual_fire(snap.next_id, time.monotonic())

    def _panic(self) -> None:
        self.runtime.panic(time.monotonic())

    # --- audio and generator ------------------------------------------

    def _refresh_devices(self) -> None:
        current = self.device_combo.currentData()
        current_name = current.name if isinstance(current, InputDevice) else self.runtime.show.settings.audio_device
        self.device_combo.blockSignals(True)
        self.device_combo.clear()
        if not self.audio.available():
            self.device_combo.addItem("PortAudio missing — see the log", None)
            if self.audio.error:
                self.runtime.log("error", self.audio.error)
                self.status_label.setText(self.audio.error)
        else:
            devices = self.audio.list_devices()
            if self.audio.error and not devices:
                self.device_combo.addItem("Audio input unavailable — see the log", None)
                self.runtime.log("error", self.audio.error)
                self.status_label.setText(self.audio.error)
            elif not devices:
                self.device_combo.addItem("No input devices", None)
            for device in devices:
                self.device_combo.addItem(device.label, device)
        self.device_combo.blockSignals(False)
        if current_name:
            for index in range(self.device_combo.count()):
                device = self.device_combo.itemData(index)
                if isinstance(device, InputDevice) and device.name == current_name:
                    self.device_combo.setCurrentIndex(index)
                    break
        self._fill_channels()
        if not self.generator_box.isChecked():
            self._start_audio()

    def _fill_channels(self) -> None:
        device = self.device_combo.currentData()
        count = device.channels if isinstance(device, InputDevice) else 0
        preferred = self.runtime.show.settings.audio_channel
        self.channel_combo.blockSignals(True)
        self.channel_combo.clear()
        for channel in range(count):
            self.channel_combo.addItem(str(channel + 1), channel)
        if count:
            self.channel_combo.setCurrentIndex(min(preferred, count - 1))
        self.channel_combo.blockSignals(False)

    def _device_changed(self) -> None:
        if self._loading:
            return
        self._fill_channels()
        self._apply_audio_choice()

    def _channel_changed(self) -> None:
        if self._loading:
            return
        self._apply_audio_choice()

    def _apply_audio_choice(self) -> None:
        self._read_settings()
        if not self.generator_box.isChecked():
            self._start_audio()
        self._mark_dirty()

    def _start_audio(self) -> None:
        device = self.device_combo.currentData()
        if not isinstance(device, InputDevice):
            self.audio.stop()
            return
        channel = self.channel_combo.currentData()
        if channel is None:
            channel = 0
        try:
            self.audio.start(device, int(channel), self.runtime.show.settings.sample_rate)
        except Exception as exc:
            self.runtime.log("error", f"Audio input: {exc}")
            self.status_label.setText(str(exc))
            return
        rate = self.audio.sample_rate or 0
        self.status_label.setText(f"Listening on {device.name} channel {int(channel) + 1} at {rate} Hz")

    def _generator_toggled(self, on: bool) -> None:
        if on:
            self.audio.stop()
            self.generator.set_rate(self._nominal_rate())
            self._gen_last = None
            self.status_label.setText("Generator armed. Locate or Play to run timecode.")
        else:
            self.generator.stop()
            self._gen_last = None
            self._start_audio()

    def _generator_rate_changed(self) -> None:
        if self._loading:
            return
        try:
            rate = Rate.parse(str(self.gen_fps.currentData()))
        except ValueError:
            return
        self.generator.set_rate(rate)
        self._gen_last = None
        self._loading = True
        self._set_combo_value(self.fps_combo, rate.value)
        self._loading = False
        self._read_settings()

    def _generator_locate(self) -> None:
        if not self.generator_box.isChecked():
            self.generator_box.setChecked(True)
        try:
            tc = parse_timecode(self.gen_tc.text().strip(), self.generator.rate)
        except ValueError as exc:
            self.status_label.setText(str(exc))
            return
        self.generator.locate(tc)
        now = time.monotonic()
        self.runtime.ingest(self.generator.timecode(), now, trusted=True)
        self._gen_last = self.generator.index
        if self.generator.playing:
            self.generator.play(now)

    def _generator_play(self) -> None:
        if not self.generator_box.isChecked():
            self.generator_box.setChecked(True)
        now = time.monotonic()
        self.generator.play(now)
        self.runtime.ingest(self.generator.timecode(), now, trusted=True)
        self._gen_last = self.generator.index

    def _generator_stop(self) -> None:
        self.generator.stop()
        self.runtime.hold(time.monotonic())

    def _generator_reverse(self, on: bool) -> None:
        self.generator.set_speed(-1.0 if on else 1.0, time.monotonic())

    def _run_generator(self, now: float) -> None:
        if not self.generator.playing:
            self.runtime.hold(now)
            return
        tc = self.generator.poll(now)
        if tc is None:
            return
        new_index = self.generator.index
        if self._gen_last is None:
            self.runtime.ingest(tc, now, trusted=True)
            self._gen_last = new_index
            return
        delta = new_index - self._gen_last
        if delta == 0:
            return
        span = abs(delta)
        # Walk frame-by-frame so a slightly late timer still crosses cue
        # boundaries. A long locate is a single jump.
        if 1 < span <= 90:
            step = 1 if delta > 0 else -1
            fps = self.generator.rate.nominal
            start_now = now - span / fps
            for offset in range(1, span + 1):
                index = self._gen_last + step * offset
                sample = Timecode.from_frame_index(index, self.generator.rate)
                self.runtime.ingest(sample, start_now + offset / fps, trusted=True)
        else:
            self.runtime.ingest(tc, now, trusted=True)
        self._gen_last = new_index

    # --- timer --------------------------------------------------------

    def _tick(self) -> None:
        try:
            self._tick_inner()
        except Exception as exc:
            self.status_label.setText(f"Tick error: {exc}")

    def _tick_inner(self) -> None:
        now = time.monotonic()
        self._meter_seen = False
        self._drain_audio(now)
        if not self._meter_seen and not self.generator_box.isChecked():
            self.meter.push(0.0)
        if self.generator_box.isChecked():
            self._run_generator(now)
        self._drain_osc(now)
        self.runtime.poll(now)
        self._paint(now)

    def _drain_audio(self, now: float) -> None:
        if self.generator_box.isChecked():
            # Drop decoded frames while rehearsing, but keep the meter quiet.
            while not self.audio.queue.empty():
                self.audio.queue.get()
            return
        while not self.audio.queue.empty():
            kind, payload = self.audio.queue.get()
            if kind == "level":
                self._meter_seen = True
                self.meter.push(float(payload))
                self.level_label.setText(f"level {float(payload):.2f}")
            elif kind == "frames":
                for frame in payload:
                    self._ingest_frame(frame, now)
            elif kind == "error":
                self.runtime.log("error", str(payload))

    def _ingest_frame(self, frame: DecodedFrame, now: float) -> None:
        tc = Timecode(frame.hours, frame.minutes, frame.seconds, frame.frames, frame.rate)
        self.runtime.ingest(tc, now, trusted=False, reverse=frame.reverse)

    def _drain_osc(self, now: float) -> None:
        while not self.receiver.queue.empty():
            _stamp, address, args = self.receiver.queue.get()
            self.runtime.receive_osc(address, args, now)

    def _paint(self, now: float) -> None:
        del now
        snap = self.runtime.snapshot(self._display_rate())
        self.tc_label.setText(snap.timecode.format() if snap.timecode else "--:--:--:--")
        self.fps_label.setText(snap.rate_label or "fps —")
        if snap.direction > 0:
            self.dir_label.setText("FORWARD")
        elif snap.direction < 0:
            self.dir_label.setText("REVERSE")
        elif snap.locked:
            self.dir_label.setText("STOPPED")
        else:
            self.dir_label.setText("")
        if (
            snap.raw_timecode
            and snap.timecode
            and snap.raw_timecode.format() != snap.timecode.format()
        ):
            self.raw_label.setText(f"LTC in {snap.raw_timecode.format()}")
        else:
            self.raw_label.setText("")
        self._paint_pill(snap)
        active = self._cue_by_id(snap.active_id)
        nxt = self._cue_by_id(snap.next_id)
        self.active_label.setText("ACTIVE  " + (self._cue_blurb(active) if active else "—"))
        self.next_label.setText("NEXT  " + (self._cue_blurb(nxt) if nxt else "—"))
        self._paint_rows(snap)
        self._paint_log()
        rx_count = len(self.runtime.rx_messages)
        if rx_count != getattr(self, "_rx_shown", 0) and self.runtime.rx_messages:
            self._rx_shown = rx_count
            address, args = self.runtime.rx_messages[-1]
            rendered = " ".join(repr(item) for item in args)
            self.status_label.setText(f"RX {address} {rendered}".rstrip())

    def _paint_pill(self, snap) -> None:
        if snap.lost and snap.ejected:
            text, bg, fg = "TC LOST - EJECTED", "#5a1010", "#ffd0d0"
            banner = "TC LOST - EJECTED"
        elif snap.lost:
            text, bg, fg = "TC LOST", "#3a1010", "#ff8a8a"
            banner = "TC LOST"
        elif snap.ejected:
            text, bg, fg = "EJECTED", "#5a1010", "#ffd0d0"
            banner = "EJECTED"
        elif snap.freewheeling:
            text, bg, fg = "FREEWHEEL", "#3a2e10", "#f0c14a"
            banner = ""
        elif snap.holding:
            text, bg, fg = "HOLD", "#3a2e10", "#f0c14a"
            banner = ""
        elif snap.locked:
            text, bg, fg = "LOCKED", "#14301c", "#3ddc78"
            banner = ""
        else:
            text, bg, fg = "NO LOCK", "#2a2a2a", "#b0b0b0"
            banner = ""
        self.pill.set_state(text, bg, fg)
        if banner:
            self.banner.setText(banner)
            self.banner.show()
        else:
            self.banner.hide()

    def _paint_rows(self, snap) -> None:
        if self.table.rowCount() != len(self.runtime.show.cues):
            self._rebuild_cues()
            return
        for row, cue in enumerate(self.runtime.show.cues):
            state = snap.status.get(cue.id, "idle")
            status_item = self.table.item(row, COL_STATUS)
            label = {
                "idle": "—",
                "pending": "pending",
                "confirmed": "confirmed",
                "sent": "sent",
                "unconfirmed": "UNCONFIRMED",
            }.get(state, state)
            if status_item is not None and status_item.text() != label:
                self.table.blockSignals(True)
                status_item.setText(label)
                self.table.blockSignals(False)
            if state == "unconfirmed":
                color = _FAILED
            elif state == "pending":
                color = _PENDING
            elif state == "sent":
                color = _SENT
            elif cue.id == snap.active_id:
                color = _ACTIVE
            elif state == "confirmed":
                color = _CONFIRMED
            else:
                color = _IDLE
            for column in (COL_LABEL, COL_START, COL_STATUS):
                item = self.table.item(row, column)
                if item is not None and item.background().color() != color:
                    item.setBackground(color)

    def _paint_log(self) -> None:
        messages = self.runtime.messages
        if len(messages) < self._log_shown:
            self.log.clear()
            self._log_shown = 0
        if len(messages) == self._log_shown:
            return
        fresh = messages[self._log_shown :]
        self.log.appendPlainText("\n".join(fresh))
        self._log_shown = len(messages)
        try:
            self._log_file.write("\n".join(fresh) + "\n")
            self._log_file.flush()
        except OSError:
            pass

    def _cue_by_id(self, cue_id: str | None) -> Cue | None:
        if not cue_id:
            return None
        for cue in self.runtime.show.cues:
            if cue.id == cue_id:
                return cue
        return None

    def _cue_blurb(self, cue: Cue) -> str:
        return f"{cue.start}  {cue.label or cue.address}"

    # --- files --------------------------------------------------------

    def _new_show(self) -> None:
        if not self._confirm_discard():
            return
        self.runtime.load_show(default_show(), time.monotonic())
        self.path = None
        self._dirty = False
        self._fill_from_show()
        self._restart_receiver()

    def _open_show(self) -> None:
        if not self._confirm_discard():
            return
        name, _ = QFileDialog.getOpenFileName(
            self, "Open show", str(self._start_dir()), "OSC-Cues show (*.json)"
        )
        if name:
            self._load_path(Path(name))

    def _load_path(self, path: Path) -> None:
        try:
            show = load_show(path)
        except (OSError, ValueError, KeyError) as exc:
            QMessageBox.warning(self, "Open show", str(exc))
            return
        self.runtime.load_show(show, time.monotonic())
        self.path = path
        self._dirty = False
        self._fill_from_show()
        self._restart_receiver()
        self._remember_recent(path)
        self._refresh_devices()
        self._dirty = False
        self._retitle()
        self.status_label.setText(f"Opened {path.name}")

    def _save(self) -> bool:
        if self.path is None:
            return self._save_as()
        return self._write(self.path)

    def _save_as(self) -> bool:
        name, _ = QFileDialog.getSaveFileName(
            self, "Save show", str(self._start_dir() / "show.json"), "OSC-Cues show (*.json)"
        )
        if not name:
            return False
        path = Path(name)
        if path.suffix.lower() != ".json":
            path = path.with_suffix(".json")
        return self._write(path)

    def _write(self, path: Path) -> bool:
        self._read_settings()
        try:
            save_show(path, self.runtime.show)
        except OSError as exc:
            QMessageBox.warning(self, "Save show", str(exc))
            return False
        self.path = path
        self._dirty = False
        self._retitle()
        self._remember_recent(path)
        self.status_label.setText(f"Saved {path.name}")
        return True

    def _import_csv(self) -> None:
        if self.runtime.show.cues:
            answer = QMessageBox.question(
                self,
                "Import cues",
                "Replace the current cue list with the CSV?",
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        name, _ = QFileDialog.getOpenFileName(
            self, "Import cues", str(self._start_dir()), "CSV (*.csv)"
        )
        if not name:
            return
        try:
            cues = import_cues_csv(name, self.runtime.show)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Import cues", str(exc))
            return
        self.runtime.show.cues[:] = cues
        self.runtime.engine.cues = self.runtime.show.cues
        self.runtime.engine.rearm()
        self._rebuild_cues()
        self._mark_dirty()
        self.status_label.setText(f"Imported {len(cues)} cues")

    def _export_csv(self) -> None:
        name, _ = QFileDialog.getSaveFileName(
            self, "Export cues", str(self._start_dir() / "cues.csv"), "CSV (*.csv)"
        )
        if not name:
            return
        path = Path(name)
        if path.suffix.lower() != ".csv":
            path = path.with_suffix(".csv")
        try:
            export_cues_csv(path, self.runtime.show)
        except OSError as exc:
            QMessageBox.warning(self, "Export cues", str(exc))
            return
        self.status_label.setText(f"Exported {path.name}")

    def _autosave(self) -> None:
        if not self._dirty:
            return
        self._read_settings()
        try:
            save_show(app_dir() / "autosave.json", self.runtime.show)
            if self.path is not None:
                save_show(self.path, self.runtime.show)
                self._dirty = False
                self._retitle()
                self.status_label.setText(f"Autosaved {self.path.name}")
        except OSError as exc:
            self.runtime.log("error", f"Autosave failed: {exc}")

    def _confirm_discard(self) -> bool:
        if not self._dirty:
            return True
        answer = QMessageBox.question(
            self,
            "Unsaved show",
            "Save changes to the current show?",
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
        )
        if answer == QMessageBox.StandardButton.Cancel:
            return False
        if answer == QMessageBox.StandardButton.Save:
            return self._save()
        return True

    def _start_dir(self) -> Path:
        if self.path is not None:
            return self.path.parent
        stored = self.settings_store.value("lastDir", "")
        if stored and Path(str(stored)).exists():
            return Path(str(stored))
        return Path.home()

    def _remember_recent(self, path: Path) -> None:
        recent = self._recent_paths()
        text = str(path)
        recent = [item for item in recent if item != text]
        recent.insert(0, text)
        self.settings_store.setValue("recent", recent[:8])
        self.settings_store.setValue("lastDir", str(path.parent))
        self.settings_store.setValue("lastShow", text)
        self._rebuild_recent_menu()

    def _recent_paths(self) -> list[str]:
        value = self.settings_store.value("recent", [])
        if isinstance(value, str):
            return [value] if value else []
        return [str(item) for item in value or []]

    def _rebuild_recent_menu(self) -> None:
        self.recent_menu.clear()
        paths = self._recent_paths()
        if not paths:
            empty = QAction("(none)", self)
            empty.setEnabled(False)
            self.recent_menu.addAction(empty)
            return
        for text in paths:
            action = QAction(text, self)
            action.triggered.connect(lambda _=False, p=text: self._open_recent(p))
            self.recent_menu.addAction(action)

    def _open_recent(self, text: str) -> None:
        if not self._confirm_discard():
            return
        self._load_path(Path(text))

    def _restore_session(self) -> None:
        geometry = self.settings_store.value("geometry")
        if geometry is not None:
            self.restoreGeometry(geometry)
        last = self.settings_store.value("lastShow", "")
        if last and Path(str(last)).exists():
            self._load_path(Path(str(last)))
        else:
            self._refresh_devices()
            # Choosing the first audio device is not a show edit.
            self._dirty = False
            self._retitle()

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt override
        if not self._confirm_discard():
            event.ignore()
            return
        self.settings_store.setValue("geometry", self.saveGeometry())
        self.audio.stop()
        self.receiver.stop()
        try:
            self._log_file.close()
        except OSError:
            pass
        event.accept()

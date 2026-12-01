"""Settings page."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
)

from config.settings import ALWAYS_BLOCKED_PROCESSES, HOTKEYS
from services.application import validate_new_storage
from services.capture_service import RecordingState
from ui.controller import Controller
from ui.widgets import Card, Page, ScrollBody, forget_thumbnails, label


class SettingsPage(Page):
    def __init__(self, controller: Controller) -> None:
        super().__init__("Settings", "Changes apply when you press Save.")
        self.controller = controller
        body = ScrollBody()
        self.layout_.addWidget(body, 1)

        appearance = self._section(body, "Appearance")
        self.theme = QComboBox()
        self.theme.addItem("Dark", "dark")
        self.theme.addItem("Light", "light")
        self.theme.setFixedWidth(240)
        appearance.addRow("Theme", self.theme)
        self.hotkey_enabled = QCheckBox("Open search from anywhere with a keyboard shortcut")
        appearance.addRow(self.hotkey_enabled)
        self.hotkey = QComboBox()
        self.hotkey.addItems(HOTKEYS)
        self.hotkey.setFixedWidth(240)
        self.hotkey_enabled.toggled.connect(self.hotkey.setEnabled)
        appearance.addRow("Shortcut", self.hotkey)

        capture = self._section(body, "Capture")
        self.interval = self._spin(capture, "Capture interval", 3, 600, " seconds")
        self.idle = self._spin(capture, "Pause after inactivity of", 30, 3600, " seconds")
        self.threshold = self._spin(
            capture, "Duplicate threshold", 1, 5000, " changed pixels",
        )
        self._hint(
            capture,
            "A screenshot is discarded when fewer pixels than this differ from a recent one. "
            "Lower keeps smaller edits; higher saves more space. A typed full stop changes "
            "about 5 pixels and a typed letter about 20–50.",
        )
        self.window_minutes = self._spin(capture, "Compare with frames from the last", 1, 240,
                                         " minutes")
        self.quality = self._spin(capture, "Screenshot quality (WebP)", 40, 100)
        self._hint(capture, "100 stores screenshots losslessly. Below 75, small text may blur.")
        self.auto_start = QCheckBox("Start recording automatically when GhostTrace opens")
        capture.addRow(self.auto_start)
        self.to_tray = QCheckBox("Closing the window keeps GhostTrace running in the system tray")
        capture.addRow(self.to_tray)
        self.changed_regions = QCheckBox("Read only the changed part of a screen when possible")
        capture.addRow(self.changed_regions)
        self._hint(capture, "Uses less processor time. Turn off to read every screenshot in full.")
        self.battery = QCheckBox("Delay text recognition while running on battery")
        capture.addRow(self.battery)
        self._hint(
            capture,
            "Delayed screenshots are not searchable or redacted until they are processed. "
            "Processing resumes on mains power, or when the waiting queue is nearly full.",
        )

        privacy = self._section(body, "Privacy")
        self.allowed = self._list_box(privacy, "Allowed applications")
        self._hint(
            privacy,
            "One per line as process.exe = Display name. Only these applications are captured.",
        )
        self.excluded = self._list_box(privacy, "Excluded applications")
        self._hint(
            privacy,
            "Process names that are never captured. Always blocked: "
            + ", ".join(sorted(ALWAYS_BLOCKED_PROCESSES))
            + ".",
        )
        self.titles = self._list_box(privacy, "Skip windows whose title contains")
        self.redact = QCheckBox("Redact detected passwords, keys, tokens and card numbers")
        privacy.addRow(self.redact)
        self._hint(
            privacy,
            "Redaction is best-effort and cannot detect every sensitive item. Screenshots "
            "waiting for text recognition are not yet redacted.",
        )
        self.encrypt = QCheckBox("Encrypt stored screenshots, text and search index")
        privacy.addRow(self.encrypt)
        self.encryption_state = label("", "muted", wrap=True)
        self.encryption_state.setMinimumWidth(360)
        privacy.addRow("", self.encryption_state)
        self._hint(
            privacy,
            "Applies the next time GhostTrace starts. The key is tied to your Windows "
            "account: if the account is lost or its password is reset by an administrator, "
            "the data cannot be recovered. Encryption does not protect against programs "
            "running as you.",
        )

        link = self._section(body, "Browser extension")
        self.link_enabled = QCheckBox("Accept page links from the GhostTrace browser extension")
        link.addRow(self.link_enabled)
        self._hint(
            link,
            "Optional. Lets you reopen a page from a memory and skips private tabs the "
            "extension reports. Listens on this computer only. See browser_extension/README.md.",
        )
        token_row = QHBoxLayout()
        self.token = QLineEdit()
        self.token.setReadOnly(True)
        self.token.setEchoMode(QLineEdit.EchoMode.Password)
        self.token.setPlaceholderText("Created when you enable the extension and press Save")
        self.copy_token = QPushButton("Copy pairing code")
        self.copy_token.clicked.connect(self._copy_token)
        token_row.addWidget(self.token, 1)
        token_row.addWidget(self.copy_token)
        link.addRow("Pairing code", token_row)
        self.port = self._spin(link, "Port", 1024, 65535)

        storage = self._section(body, "Storage")
        self.retention = self._spin(storage, "Delete memories older than", 0, 3650, " days")
        self.retention.setSpecialValueText("Never delete by age")
        self.max_storage = self._spin(storage, "Maximum storage", 0, 1_000_000, " MB")
        self.max_storage.setSpecialValueText("No limit")
        self._hint(storage, "When the limit is exceeded, the oldest memories are deleted.")
        self.compress = self._spin(storage, "Shrink screenshots older than", 0, 3650, " days")
        self.compress.setSpecialValueText("Never shrink")
        self._hint(
            storage,
            "Shrunk screenshots keep their text and stay searchable, but small print becomes "
            "harder to read. Pinned memories are never deleted or shrunk automatically.",
        )
        # A read-only box: a long path has no spaces at which a label could wrap.
        self.location = QLineEdit()
        self.location.setReadOnly(True)
        storage.addRow("Storage folder", self.location)
        self.move_note = label("Data will be moved when GhostTrace restarts.", "muted")
        storage.addRow("", self.move_note)
        change = QPushButton("Change folder…")
        change.clicked.connect(self._change_folder)
        storage.addRow("", change)

        actions = QHBoxLayout()
        save = QPushButton("Save")
        save.setObjectName("primary")
        save.clicked.connect(self._save)
        discard = QPushButton("Discard changes")
        discard.clicked.connect(self.refresh)
        self.saved = label("", "muted")
        actions.addWidget(save)
        actions.addWidget(discard)
        actions.addWidget(self.saved, 1)
        self.pause = QPushButton("Pause recording")
        self.pause.clicked.connect(lambda: controller.pause_recording())
        actions.addWidget(self.pause)
        reset = QPushButton("Reset settings")
        reset.clicked.connect(self._reset)
        actions.addWidget(reset)
        clear = QPushButton("Clear stored data…")
        clear.setObjectName("danger")
        clear.clicked.connect(self._clear)
        actions.addWidget(clear)
        self.layout_.addLayout(actions)

        controller.status_changed.connect(lambda status: self._update_pause())

    # -- construction helpers -----------------------------------------------

    def _section(self, body: ScrollBody, title: str) -> QFormLayout:
        card = Card()
        card.body.addWidget(label(title, "section"))
        form = QFormLayout()
        form.setHorizontalSpacing(18)
        form.setVerticalSpacing(10)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        card.body.addLayout(form)
        body.content.addWidget(card)
        return form

    def _spin(
        self, form: QFormLayout, name: str, low: int, high: int, suffix: str = ""
    ) -> QSpinBox:
        spin = QSpinBox()
        spin.setRange(low, high)
        spin.setSuffix(suffix)
        # The value is typed, or stepped with the arrow keys and mouse wheel; the style
        # sheet hides the arrow buttons.
        spin.setFixedWidth(240)
        spin.lineEdit().setTextMargins(8, 0, 0, 0)
        form.addRow(name, spin)
        return spin

    def _hint(self, form: QFormLayout, text: str) -> None:
        hint = label(text, "muted", wrap=True)
        hint.setMinimumWidth(360)
        form.addRow("", hint)

    def _list_box(self, form: QFormLayout, name: str) -> QPlainTextEdit:
        box = QPlainTextEdit()
        box.setFixedHeight(90)
        box.setTabChangesFocus(True)
        form.addRow(name, box)
        return box

    # -- data ---------------------------------------------------------------

    def refresh(self) -> None:
        settings = self.controller.app.settings.current
        self.theme.setCurrentIndex(self.theme.findData(settings.theme))
        self.interval.setValue(settings.capture_interval_seconds)
        self.idle.setValue(settings.idle_timeout_seconds)
        self.threshold.setValue(settings.dedup_min_changed_pixels)
        self.window_minutes.setValue(settings.dedup_window_minutes)
        self.quality.setValue(settings.screenshot_quality)
        self.auto_start.setChecked(settings.auto_start_recording)
        self.to_tray.setChecked(settings.minimize_to_tray)
        self.allowed.setPlainText(
            "\n".join(f"{process} = {name}" for process, name in settings.allowed_apps.items())
        )
        self.excluded.setPlainText("\n".join(settings.excluded_apps))
        self.titles.setPlainText("\n".join(settings.excluded_title_keywords))
        self.redact.setChecked(settings.redact_sensitive)
        self.hotkey_enabled.setChecked(settings.hotkey_enabled)
        self.hotkey.setEnabled(settings.hotkey_enabled)
        self.hotkey.setCurrentText(settings.hotkey)
        self.changed_regions.setChecked(settings.ocr_changed_regions)
        self.battery.setChecked(settings.delay_ocr_on_battery)
        self.compress.setValue(settings.compress_after_days)
        self.encrypt.setChecked(settings.encrypt_data)
        encrypted = self.controller.app.library.encrypted
        state = "Stored data is currently encrypted." if encrypted else (
            "Stored data is currently NOT encrypted."
        )
        if encrypted != settings.encrypt_data:
            state += " Exit GhostTrace from the tray menu and open it again to apply the change."
        self.encryption_state.setText(state)
        self.link_enabled.setChecked(settings.browser_link_enabled)
        self.token.setText(settings.browser_link_token)
        self.copy_token.setEnabled(bool(settings.browser_link_token))
        self.copy_token.setText("Copy pairing code")
        self.port.setValue(settings.browser_link_port)
        self.retention.setValue(settings.retention_days)
        self.max_storage.setValue(settings.max_storage_mb)
        self.location.setText(str(settings.data_dir))
        self.location.setCursorPosition(0)
        self.move_note.setVisible(bool(settings.previous_storage_dir))
        self.saved.setText("")
        self._update_pause()

    def _update_pause(self) -> None:
        self.pause.setEnabled(self.controller.status.state is RecordingState.RECORDING)

    def _save(self) -> None:
        allowed: dict[str, str] = {}
        for line in self.allowed.toPlainText().splitlines():
            process, _, name = line.partition("=")
            process = process.strip().lower()
            if not process:
                continue
            if not process.endswith(".exe"):
                QMessageBox.warning(
                    self, "Allowed applications",
                    f"“{process}” is not a process name. Use a name such as firefox.exe.",
                )
                return
            if process in ALWAYS_BLOCKED_PROCESSES:
                QMessageBox.warning(
                    self, "Allowed applications",
                    f"{process} handles sensitive data and is always blocked.",
                )
                return
            allowed[process] = name.strip() or process.removesuffix(".exe").title()
        settings = self.controller.app.settings.current
        new_limits = (self.retention.value(), self.max_storage.value())
        if self._tightens_limits(new_limits) and not self._confirm(
            "Apply storage limits",
            "The new retention or storage limit may permanently delete older memories now. "
            "Continue?",
        ):
            return
        if self.encrypt.isChecked() != settings.encrypt_data and not self._confirm(
            "Change encryption",
            (
                "Stored data will be encrypted the next time GhostTrace starts. The key is "
                "tied to your Windows account and cannot be recovered if the account is lost."
                if self.encrypt.isChecked()
                else "Stored data will be decrypted the next time GhostTrace starts."
            )
            + " Continue?",
        ):
            return
        settings.theme = self.theme.currentData()
        settings.hotkey_enabled = self.hotkey_enabled.isChecked()
        settings.hotkey = self.hotkey.currentText()
        settings.ocr_changed_regions = self.changed_regions.isChecked()
        settings.delay_ocr_on_battery = self.battery.isChecked()
        settings.compress_after_days = self.compress.value()
        settings.encrypt_data = self.encrypt.isChecked()
        settings.browser_link_enabled = self.link_enabled.isChecked()
        settings.browser_link_port = self.port.value()
        settings.capture_interval_seconds = self.interval.value()
        settings.idle_timeout_seconds = self.idle.value()
        settings.dedup_min_changed_pixels = self.threshold.value()
        settings.dedup_window_minutes = self.window_minutes.value()
        settings.screenshot_quality = self.quality.value()
        settings.auto_start_recording = self.auto_start.isChecked()
        settings.minimize_to_tray = self.to_tray.isChecked()
        settings.allowed_apps = allowed
        settings.excluded_apps = self.excluded.toPlainText().splitlines()
        settings.excluded_title_keywords = self.titles.toPlainText().splitlines()
        settings.redact_sensitive = self.redact.isChecked()
        settings.retention_days, settings.max_storage_mb = new_limits
        try:
            problem = self.controller.apply_settings()
        except OSError as error:
            QMessageBox.critical(self, "Settings", f"Settings could not be saved: {error}")
            return
        self.refresh()
        self.saved.setText("Saved")
        if problem:
            QMessageBox.warning(self, "Settings", problem)

    def _copy_token(self) -> None:
        QGuiApplication.clipboard().setText(self.controller.app.settings.current.browser_link_token)
        self.copy_token.setText("Copied")

    def _tightens_limits(self, new: tuple[int, int]) -> bool:
        settings = self.controller.app.settings.current
        old = (settings.retention_days, settings.max_storage_mb)
        has_data = self.controller.app.library.db.count_memories() > 0
        return has_data and any(n and (not o or n < o) for n, o in zip(new, old))

    def _confirm(self, title: str, text: str) -> bool:
        answer = QMessageBox.warning(
            self,
            title,
            text,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _change_folder(self) -> None:
        store = self.controller.app.settings
        current = self.controller.app.library.data_dir
        chosen = QFileDialog.getExistingDirectory(self, "Choose an empty storage folder")
        if not chosen:
            return
        if problem := validate_new_storage(current, Path(chosen)):
            QMessageBox.warning(self, "Storage folder", problem)
            return
        if str(Path(chosen)).startswith("\\\\") or "onedrive" in chosen.lower():
            if not self._confirm(
                "Synchronised or network folder",
                "This folder appears to be on a network or cloud-synchronised drive. Your "
                "screenshots could leave this computer. Use it anyway?",
            ):
                return
        store.current.previous_storage_dir = str(current)
        store.current.storage_dir = str(Path(chosen))
        store.save()
        self.refresh()
        QMessageBox.information(
            self,
            "Storage folder",
            "Exit GhostTrace from the tray menu and open it again to move your data.",
        )

    def _reset(self) -> None:
        if not self._confirm(
            "Reset settings",
            "Restore all settings to their defaults? The storage folder and encryption choice "
            "are kept. Default retention (30 days, 2 GB) will apply to stored memories.",
        ):
            return
        self.controller.app.settings.reset()
        self.controller.apply_settings()
        self.refresh()
        self.saved.setText("Settings reset")

    def _clear(self) -> None:
        if not self._confirm(
            "Clear stored data",
            "Permanently delete every screenshot, all extracted text, the search index and "
            "statistics? Recording will stop. This cannot be undone.",
        ):
            return
        self.saved.setText("Deleting…")

        def done(_: None) -> None:
            forget_thumbnails()
            self.saved.setText("All stored data was deleted")

        self.controller.clear_all(done)

"""Qt widgets for paths, staged progress and a scrollable conversion log."""
from collections import deque
from pathlib import Path

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QKeySequence, QTextCursor
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QLineEdit, QPlainTextEdit,
                               QProgressBar, QPushButton, QWidget)

from .artwork import IMAGE_EXTENSIONS
from .core import SUPPORTED_EXTS


class PathField(QWidget):
    def __init__(self, kind, hint=""):
        super().__init__()
        self.kind = kind
        self.edit = QLineEdit(placeholderText=hint)
        self.edit.setClearButtonEnabled(True)
        self.edit.setAcceptDrops(False)
        self.edit.setMinimumWidth(170)
        button = QPushButton("Обзор…")
        button.clicked.connect(self.browse)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.edit, 1)
        row.addWidget(button)
        self.setAcceptDrops(True)

    def text(self):
        return self.edit.text().strip()

    def set_path(self, path):
        self.edit.setText(str(Path(path)))
        self.edit.setCursorPosition(len(self.edit.text()))

    def browse(self):
        current = self.text()
        if self.kind == "folder":
            path = QFileDialog.getExistingDirectory(self, "Выберите папку", current)
        elif self.kind == "save":
            path, _ = QFileDialog.getSaveFileName(self, "Сохранить MKV", current, "Matroska (*.mkv)")
            if path and not Path(path).suffix:
                path += ".mkv"
        else:
            extensions = {"image": IMAGE_EXTENSIONS, "cue": (".cue",), "source": SUPPORTED_EXTS}
            patterns = " ".join("*" + ext for ext in extensions[self.kind])
            path, _ = QFileDialog.getOpenFileName(self, "Выберите файл", current,
                                                  f"Поддерживаемые файлы ({patterns});;Все файлы (*)")
        if path:
            self.set_path(path)

    def dragEnterEvent(self, event):
        urls = event.mimeData().urls()
        if len(urls) != 1 or not urls[0].isLocalFile():
            return
        path = Path(urls[0].toLocalFile())
        if ((self.kind == "folder" and path.is_dir()) or
                (self.kind == "source" and path.is_file()) or
                (self.kind == "save" and path.suffix.lower() == ".mkv") or
                (self.kind == "cue" and path.suffix.lower() == ".cue") or
                (self.kind == "image" and path.suffix.lower() in IMAGE_EXTENSIONS)):
            event.acceptProposedAction()

    def dropEvent(self, event):
        self.set_path(event.mimeData().urls()[0].toLocalFile())
        event.acceptProposedAction()


class ProgressBar(QProgressBar):
    """Keep both 100% endpoints visible even when FFmpeg starts immediately."""
    phaseChanged = Signal(str)

    def __init__(self):
        super().__init__()
        self.setRange(0, 1000)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.animation = QPropertyAnimation(self, b"value", self)
        self.animation.setDuration(220)
        self.animation.setEasingCurve(QEasingCurve.Type.OutQuad)
        self.hold = QTimer(self, singleShot=True, interval=350)
        self.hold.timeout.connect(self._advance)
        self.pending = deque()
        self.clear_progress()

    def clear_progress(self):
        self.hold.stop()
        self.pending.clear()
        self.animation.stop()
        self.setValue(0)
        self.setFormat("%p%")

    @Slot(str, object)
    def report(self, phase, percent):
        if self.hold.isActive():
            # A slow UI needs only the latest intermediate value per phase.
            if self.pending and self.pending[-1][1] not in (0, 100):
                self.pending.pop()
            self.pending.append((phase, percent))
            return
        self.phaseChanged.emit(phase)
        self.animation.stop()
        self.setFormat("—" if percent is None else "%p%")
        if not percent:
            self.setValue(0)
            return
        self.animation.setStartValue(self.value())
        self.animation.setEndValue(round(percent * 10))
        self.animation.start()
        if percent == 100:
            self.hold.start()

    def _advance(self):
        while self.pending and not self.hold.isActive():
            self.report(*self.pending.popleft())


class LogView(QPlainTextEdit):
    followChanged = Signal(bool)

    def __init__(self):
        super().__init__()
        self.setReadOnly(True)
        self.setPlaceholderText("Здесь появятся сообщения о ходе обработки")
        self.setMinimumHeight(80)
        self.follow = True
        bar = self.verticalScrollBar()
        bar.sliderPressed.connect(self.pause)
        bar.sliderReleased.connect(self.check_bottom)
        bar.actionTriggered.connect(self._scroll_action)
        self.selectionChanged.connect(self._selection_changed)

    def set_follow(self, follow):
        if self.follow != follow:
            self.follow = follow
            self.followChanged.emit(follow)
        if follow:
            bar = self.verticalScrollBar()
            bar.setValue(bar.maximum())

    def pause(self):
        self.set_follow(False)

    def _selection_changed(self):
        if self.textCursor().hasSelection():
            self.pause()

    def _scroll_action(self, _action):
        self.pause()
        QTimer.singleShot(0, self.check_bottom)

    def check_bottom(self):
        bar = self.verticalScrollBar()
        if not bar.isSliderDown():
            self.set_follow(bar.value() == bar.maximum() and not self.textCursor().hasSelection())

    def mousePressEvent(self, event):
        self.pause()
        super().mousePressEvent(event)

    def wheelEvent(self, event):
        super().wheelEvent(event)
        self.check_bottom()

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.StandardKey.MoveToEndOfDocument):
            self.moveCursor(QTextCursor.MoveOperation.End)
            self.set_follow(True)
            event.accept()
            return
        self.pause()
        super().keyPressEvent(event)
        if event.key() in (Qt.Key.Key_End, Qt.Key.Key_Down, Qt.Key.Key_PageDown):
            self.check_bottom()

    @Slot(str)
    def write_line(self, message):
        bar = self.verticalScrollBar()
        previous = bar.value()
        selected = self.textCursor()
        anchor, position = selected.anchor(), selected.position()
        # Use a separate cursor so that copying from the log keeps the selection.
        cursor = QTextCursor(self.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        if not self.document().isEmpty():
            cursor.insertBlock()
        cursor.insertText(message)
        if anchor != position and (selected.anchor(), selected.position()) != (anchor, position):
            selected.setPosition(anchor)
            selected.setPosition(position, QTextCursor.MoveMode.KeepAnchor)
            self.setTextCursor(selected)
        bar.setValue(bar.maximum() if self.follow else previous)

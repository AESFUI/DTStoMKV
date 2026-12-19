"""Qt Widgets front end. Only immutable requests and signals cross the thread boundary."""
import sys
import threading

from PySide6.QtCore import QThread, Qt, Signal, Slot
from PySide6.QtGui import QColor, QFontDatabase, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import (QApplication, QCheckBox, QFrame, QHBoxLayout, QLabel, QMainWindow,
                               QMessageBox, QPushButton, QScrollArea, QSplitter, QTabBar,
                               QVBoxLayout, QWidget)

from . import __version__
from .core import Cancelled, Converter
from .forms import ConversionForm, Defaults
from .jobs import Job, stream_info
from .widgets import LogView, ProgressBar


class Worker(QThread):
    message = Signal(str)
    progress = Signal(str, object)
    info = Signal(str, str)
    failed = Signal(str)

    def __init__(self, request: Job | str, parent):
        super().__init__(parent)
        self.request = request
        self.stop_event = threading.Event()
        self.result = ""

    def start_file(self, number, total):
        self.prefix = f"{number}/{total}  ·  " if self.request.batch else ""
        self.colors = self.request.options.video == "visual"

    def report(self, percent):
        phase = "Цвета треков" if self.colors else "Генерация MKV"
        self.progress.emit(self.prefix + phase, percent)
        if percent == 100:
            self.colors = False

    def run(self):
        try:
            engine = Converter(log=self.message.emit, stop_event=self.stop_event, on_progress=self.report)
            if isinstance(self.request, str):
                text = stream_info(engine.probe(self.request))
                self.info.emit(self.request, text)
                self.message.emit(text)
                self.result = "Анализ завершён"
            else:
                count, errors = self.request.run(engine, self.start_file)
                self.result = "Готово" if count else "Нет подходящих файлов"
                if errors:
                    self.result = f"Обработано: {count}  ·  Ошибок: {errors}"
        except Cancelled:
            self.result = "Остановлено"
            self.message.emit("Обработка остановлена пользователем.")
        except Exception as error:
            self.result = "Ошибка"
            self.message.emit(f"Ошибка: {error}")
            self.failed.emit(str(error))


def application_icon():
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#275ad6"))
    painter.drawRoundedRect(0, 0, 64, 64, 15, 15)
    painter.setBrush(Qt.GlobalColor.white)
    for x, height in enumerate((14, 28, 44, 22, 34, 14)):
        painter.drawRoundedRect(10 + x * 8, 32 - height // 2, 5, height, 2.5, 2.5)
    painter.end()
    return QIcon(pixmap)


class App(QMainWindow):
    def __init__(self):
        super().__init__()
        self.worker = None
        self.closing = False
        self.setWindowTitle(f"DTStoMKV {__version__} — Audio → MKV")
        self.setWindowIcon(application_icon())
        screen = self.screen().availableGeometry()
        self.resize(min(900, screen.width() - 30), min(880, screen.height() - 65))
        body = QWidget()
        self.setCentralWidget(body)
        outer = QVBoxLayout(body)
        outer.setContentsMargins(20, 14, 20, 16)
        outer.setSpacing(10)

        header = QHBoxLayout()
        icon = QLabel()
        icon.setPixmap(self.windowIcon().pixmap(32, 32))
        header.addWidget(icon)
        header.addWidget(QLabel("DTStoMKV", objectName="brand"))
        header.addWidget(QLabel(__version__, objectName="version"))
        header.addStretch()
        self.dark = QCheckBox("Тёмная тема")
        self.dark.setChecked(QApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark)
        self.dark.toggled.connect(self.apply_theme)
        header.addWidget(self.dark)
        outer.addLayout(header)

        self.tabs = QTabBar()
        self.tabs.setExpanding(False)
        self.tabs.setDrawBase(False)
        self.forms = [ConversionForm(mode) for mode in ("simple", "visual", "batch")]
        self.simple, self.visual, self.batch = self.forms
        for label in ("Один файл", "Визуализация по CUE", "Пакетная обработка"):
            self.tabs.addTab(label)
        outer.addWidget(self.tabs)
        settings = QWidget()
        column = QVBoxLayout(settings)
        column.setContentsMargins(0, 0, 5, 0)
        for form in self.forms:
            form.setObjectName("form")
            form.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
            column.addWidget(form)
        self.defaults = Defaults()
        column.addWidget(self.defaults)
        column.addStretch()
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setWidget(settings)
        scroll.setMinimumHeight(170)
        self.tabs.currentChanged.connect(self.switch_form)
        self.tabs.currentChanged.connect(lambda: scroll.verticalScrollBar().setValue(0))

        bottom = QWidget()
        controls = QVBoxLayout(bottom)
        controls.setContentsMargins(0, 4, 0, 0)
        actions = QHBoxLayout()
        self.info_button = QPushButton("Сведения о файле")
        self.info_button.clicked.connect(self.probe)
        self.status = QLabel("Готов к работе")
        actions.addWidget(self.status, 1)
        actions.addWidget(self.info_button)
        self.stop_button = QPushButton("Остановить")
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self.cancel)
        actions.addWidget(self.stop_button)
        self.start_button = QPushButton(objectName="start")
        self.start_button.clicked.connect(self.convert)
        actions.addWidget(self.start_button)
        controls.addLayout(actions)
        self.progress = ProgressBar()
        self.progress.phaseChanged.connect(self.show_phase)
        controls.addWidget(self.progress)
        log_header = QHBoxLayout()
        log_header.addWidget(QLabel("Журнал", objectName="caption"))
        log_header.addStretch()
        self.follow = QCheckBox("Автопрокрутка")
        self.follow.setChecked(True)
        log_header.addWidget(self.follow)
        controls.addLayout(log_header)
        self.log = LogView()
        self.log.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.follow.toggled.connect(self.log.set_follow)
        self.log.followChanged.connect(self.follow.setChecked)
        controls.addWidget(self.log)
        self.info = QLabel()
        self.info.setTextFormat(Qt.TextFormat.PlainText)
        self.info.setWordWrap(True)
        self.info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.simple.layout().insertWidget(1, self.info)
        self.info.hide()
        self.simple.source.edit.textChanged.connect(self.info.hide)
        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(scroll)
        split.addWidget(bottom)
        split.setChildrenCollapsible(False)
        split.setSizes([545, 220])
        outer.addWidget(split)
        self.switch_form(0)
        self.apply_theme(self.dark.isChecked())

    def switch_form(self, index):
        for i, form in enumerate(self.forms):
            form.setVisible(i == index)
        self.info_button.setVisible(index == 0)
        self.start_button.setText(("Конвертировать", "Создать MKV", "Запустить пакет")[index])

    def apply_theme(self, dark):
        bg, panel, text, line, muted, accent = (
            ("#151b25", "#202a39", "#edf2fb", "#394658", "#adbed3", "#92baff") if dark else
            ("#f3f6fb", "#ffffff", "#19263b", "#cdd7e6", "#50617a", "#2052be"))
        palette = QPalette()
        for role, color in (("Window", bg), ("Base", panel), ("Button", panel),
                            ("WindowText", text), ("Text", text), ("ButtonText", text),
                            ("PlaceholderText", muted), ("Highlight", "#285bd4"), ("HighlightedText", "white")):
            palette.setColor(getattr(QPalette.ColorRole, role), QColor(color))
        for role in (QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText, QPalette.ColorRole.WindowText):
            palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(muted))
        QApplication.setPalette(palette)
        self.setStyleSheet(f"""
            QMainWindow, QScrollArea {{ background: {bg}; }}
            QLabel, QLineEdit, QComboBox, QPlainTextEdit, QCheckBox, QPushButton {{ color: {text}; }}
            QLabel#brand {{ font-size: 19px; font-weight: 700; }}
            QLabel#version, QLabel#caption {{ color: {muted}; font-weight: 600; }}
            QTabBar::tab {{ padding: 8px 16px; color: {muted}; border-bottom: 3px solid transparent; }}
            QTabBar::tab:selected {{ color: {accent}; border-bottom-color: {accent}; font-weight: 600; }}
            #form, QGroupBox, QPlainTextEdit {{ background: {panel}; border: 1px solid {line}; border-radius: 9px; }}
            QGroupBox {{ margin-top: 9px; padding: 13px 9px 6px; }}
            QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 5px; color: {accent}; }}
            QLineEdit, QComboBox, QPushButton {{ border: 1px solid {line}; border-radius: 5px;
                background: {panel}; padding: 6px 9px; min-height: 17px; }}
            QComboBox QLineEdit {{ border: none; padding: 0; }}
            QComboBox::drop-down {{ border: 0; width: 24px; }}
            QComboBox::down-arrow {{ image: none; }}
            QLineEdit:disabled, QComboBox:disabled, QPushButton:disabled {{ background: {bg}; color: {muted}; }}
            QLineEdit:focus, QComboBox:focus, QPushButton:hover:enabled {{ border-color: {accent}; }}
            QPushButton#start:enabled {{ background: #275ad6; border-color: #275ad6; color: white; font-weight: 600; }}
            QPushButton#start:hover:enabled {{ background: #1748b7; }}
            QPushButton:pressed:enabled {{ background: {line}; }}
            QPlainTextEdit {{ padding: 6px; }}
            QProgressBar {{ background: {line}; border-radius: 5px; min-height: 22px;
                color: {text}; font-weight: 600; text-align: center; }}
            QProgressBar::chunk {{ background: {"#2857a4" if dark else "#8dbbff"}; border-radius: 5px; }}
        """)

    def convert(self):
        if self.worker:
            return
        try:
            job = self.forms[self.tabs.currentIndex()].snapshot(self.defaults)
        except ValueError as error:
            QMessageBox.warning(self, "Параметры", str(error))
            return
        self.progress.clear_progress()
        self.launch(job)

    def probe(self):
        source = self.simple.source.text()
        if source and not self.worker:
            self.launch(source)

    def launch(self, request):
        self.log.clear()
        self.log.set_follow(True)
        self.status.setText("Анализ…")
        self.start_button.setEnabled(False)
        self.info_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.worker = Worker(request, self)
        self.worker.message.connect(self.log.write_line)
        self.worker.progress.connect(self.progress.report)
        self.worker.info.connect(self.show_info)
        self.worker.failed.connect(self.show_error)
        self.worker.finished.connect(self.finish)
        self.worker.start()

    @Slot(str)
    def show_phase(self, phase):
        if self.worker and not self.worker.stop_event.is_set():
            self.status.setText(phase)

    @Slot(str, str)
    def show_info(self, source, text):
        if self.simple.source.text() == source:
            self.info.setText(text)
            self.info.show()

    @Slot(str)
    def show_error(self, text):
        if not self.closing:
            QMessageBox.warning(self, "Ошибка", text)

    @Slot()
    def finish(self):
        self.worker.wait()
        self.status.setText(self.worker.result)
        self.worker.deleteLater()
        self.worker = None
        self.stop_button.setEnabled(False)
        self.start_button.setEnabled(True)
        self.info_button.setEnabled(True)
        if self.closing:
            self.close()

    def cancel(self):
        if self.worker:
            self.worker.stop_event.set()
            self.stop_button.setEnabled(False)
            self.status.setText("Остановка…")

    def closeEvent(self, event):
        if self.worker:
            self.closing = True
            self.cancel()
            event.ignore()
        else:
            event.accept()


def main():
    app = QApplication(sys.argv[:1])
    app.setApplicationName("DTStoMKV")
    app.setApplicationVersion(__version__)
    app.setStyle("Fusion")
    window = App()
    window.show()
    return app.exec()

"""Conversion forms shared by the three Qt tabs."""
from pathlib import Path

from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QGridLayout, QGroupBox,
                               QLabel, QLineEdit, QVBoxLayout, QWidget)

from .artwork import LAYOUTS
from .core import Options, default_output
from .jobs import Job
from .widgets import PathField


class ComboBox(QComboBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(self.palette().text().color(), 1.5))
        x, y = self.width() - 13, self.height() // 2
        painter.drawLine(x - 4, y - 2, x, y + 2)
        painter.drawLine(x, y + 2, x + 4, y - 2)
        painter.end()

    def wheelEvent(self, event):
        # Scrolling the settings panel must not change a codec or sample rate.
        event.ignore()


def choices(values, default=None):
    box = ComboBox()
    if isinstance(values, dict):
        for key, label in values.items():
            box.addItem(label, key)
    else:
        box.addItems(values)
    if default:
        box.setCurrentText(default)
    return box


def checked(text):
    box = QCheckBox(text)
    box.setChecked(True)
    return box


class Defaults(QGroupBox):
    def __init__(self):
        super().__init__("Общие настройки")
        self.bitrate = choices(["192k", "384k", "448k", "640k"], "448k")
        self.channels = choices({6: "5.1", 8: "7.1"})
        self.copy_ac3 = checked("Копировать исходный AC3 без перекодирования")
        self.normalize = checked("Назначать каналы, недостающие — тишина")
        self.normalize.setToolTip("Моно и стерео сохраняются. Для остальных раскладок применяется выбранный предел.")
        self.normalize.toggled.connect(self.channels.setEnabled)
        self.overwrite = QCheckBox("Перезаписывать существующие файлы")
        grid = QGridLayout(self)
        grid.addWidget(self.copy_ac3, 0, 0)
        grid.addWidget(self.normalize, 1, 0)
        grid.addWidget(self.overwrite, 2, 0)
        grid.addWidget(QLabel("Битрейт AC3"), 0, 1)
        grid.addWidget(self.bitrate, 0, 2)
        grid.addWidget(QLabel("Максимум каналов"), 1, 1)
        grid.addWidget(self.channels, 1, 2)
        grid.setColumnStretch(0, 1)

    def values(self):
        return dict(bitrate=self.bitrate.currentText(), max_channels=self.channels.currentData(),
                    normalize_channels=self.normalize.isChecked(), copy_ac3=self.copy_ac3.isChecked(),
                    overwrite=self.overwrite.isChecked())


class ConversionForm(QWidget):
    def __init__(self, mode):
        super().__init__()
        self.mode = mode
        self.batch = mode == "batch"
        self.last_source = ""
        self.source = PathField("folder" if self.batch else "source", "Перетащите сюда папку" if self.batch
                                else "Перетащите сюда исходный файл")
        self.output = PathField("folder" if self.batch else "save", "Рядом с исходными файлами" if self.batch else "")
        self.cue = PathField("cue", "Выберите файл .cue")
        self.use_cue = QCheckBox("Главы из CUE")
        fields = QFormLayout()
        fields.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        fields.addRow("Исходная папка" if self.batch else "Входной файл", self.source)
        fields.addRow("Папка сохранения" if self.batch else "Выходной MKV", self.output)
        if self.batch:
            fields.addRow(QLabel("Главы и названия треков загружаются из одноимённых файлов CUE."))
        else:
            self.source.edit.textChanged.connect(self.update_output)
            if mode == "simple":
                fields.addRow(self.use_cue, self.cue)
                self.cue.setEnabled(False)
                self.use_cue.toggled.connect(self.cue.setEnabled)
            else:
                fields.addRow("Файл CUE", self.cue)

        self.video = choices({"none": "Без видео", "copy": "Копировать видео", "visual": "Визуализация"})
        if mode == "visual":
            self.video.setCurrentIndex(self.video.findData("visual"))
        self.codec = choices({"lpcm": "LPCM", "flac": "FLAC", "ac3": "AC3", "truehd": "TrueHD"})
        self.depth = choices(["Auto", "16", "24", "32"])
        self.rate = choices(["Auto", "44100", "48000", "88200", "96000"])
        self.codec.currentIndexChanged.connect(self.update_depth)
        formats = QGridLayout()
        formats.setHorizontalSpacing(14)
        for col, (label, box) in enumerate((("Видеодорожка", self.video), ("Аудиокодек", self.codec),
                                             ("Битность LPCM", self.depth), ("Частота, Гц", self.rate))):
            formats.addWidget(QLabel(label), 0, col)
            formats.addWidget(box, 1, col)
            formats.setColumnStretch(col, 3 if col == 0 else 2)

        self.visual = QGroupBox("Визуализация H.264")
        grid = QGridLayout(self.visual)
        self.album = QLineEdit(placeholderText="По имени файла")
        self.title = QLineEdit("Full Album")
        self.resolution = choices(["1280x720", "1920x1080"])
        self.resolution.setEditable(True)
        self.artwork = choices(LAYOUTS)
        self.image = PathField("image", "Автопоиск обложки")
        if not self.batch:
            grid.addWidget(QLabel("Альбом"), 0, 0)
            grid.addWidget(self.album, 0, 1, 1, 1 if mode == "simple" else 3)
            if mode == "simple":
                grid.addWidget(QLabel("Трек"), 0, 2)
                grid.addWidget(self.title, 0, 3)
                self.use_cue.toggled.connect(self.title.setDisabled)
        grid.addWidget(QLabel("Оформление"), 1, 0)
        grid.addWidget(self.artwork, 1, 1)
        grid.addWidget(QLabel("Разрешение"), 1, 2)
        grid.addWidget(self.resolution, 1, 3)
        grid.addWidget(QLabel("Изображение"), 2, 0)
        grid.addWidget(self.image, 2, 1, 1, 3)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        self.artwork.currentIndexChanged.connect(self.update_image)
        self.video.currentIndexChanged.connect(self.update_video)
        self.update_image()
        self.update_video()
        column = QVBoxLayout(self)
        column.setContentsMargins(16, 16, 16, 12)
        column.setSpacing(14)
        column.addLayout(fields)
        column.addLayout(formats)
        column.addWidget(self.visual)
        column.addStretch()

    def update_video(self):
        self.visual.setVisible(self.video.currentData() == "visual")

    def update_image(self):
        self.image.setEnabled(self.artwork.currentData() != "color")

    def update_depth(self):
        self.depth.setEnabled(self.codec.currentData() == "lpcm")

    def update_output(self):
        source = self.source.text()
        if not source:
            return
        directory = Path(source).expanduser().parent
        if self.last_source and self.output.text():
            chosen = Path(self.output.text()).expanduser().parent
            if chosen != Path(self.last_source).expanduser().parent:
                directory = chosen
        if Path(source).name:
            self.output.set_path(default_output(source, directory))
        self.last_source = source

    def options(self, defaults):
        video = self.video.currentData()
        layout = self.artwork.currentData() if video == "visual" else "color"
        return Options(**defaults.values(), video=video, codec=self.codec.currentData(),
                       bit_depth=self.depth.currentText() if self.depth.isEnabled() else "Auto",
                       sample_rate=self.rate.currentText(), layout=layout,
                       image=self.image.text() if layout != "color" else "",
                       resolution=self.resolution.currentText().strip() if video == "visual" else "1280x720",
                       album=self.album.text().strip(), title=self.title.text(),
                       cue=self.cue.text() if self.mode == "visual" or self.use_cue.isChecked() else "")

    def snapshot(self, defaults):
        source, output = self.source.text(), self.output.text()
        if self.batch:
            if not source:
                raise ValueError("Выберите исходную папку")
            output = output or source
        elif not source or not output:
            raise ValueError("Укажите входной и выходной файлы")
        options = self.options(defaults)
        if (self.mode == "visual" or self.use_cue.isChecked()) and not options.cue:
            raise ValueError("Выберите файл CUE")
        return Job(Path(source).expanduser(), Path(output).expanduser(), options, self.batch)

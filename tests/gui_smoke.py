"""Run against a native display or under xvfb-run."""
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from dtstomkv import __version__
from dtstomkv.gui import App


qt = QApplication([])
qt.setStyle("Fusion")
window = App()
window.show()
qt.processEvents()
assert __version__ in window.windowTitle()
assert window.tabs.count() == 3
for i, form in enumerate(window.forms):
    window.tabs.setCurrentIndex(i)
    qt.processEvents()
    assert form.isVisible()
    assert form.options(window.defaults).codec == "lpcm"
    assert form.video.currentData() == ("visual" if i == 1 else "none")
    form.video.setCurrentText("Визуализация")
    assert form.visual.isVisible()
    assert not form.image.isEnabled()
    form.artwork.setCurrentText("Изображение на фоне")
    assert form.image.isEnabled()
    form.image.set_path("Альбом.jpg")
    options = form.options(window.defaults)
    assert (options.layout, options.image) == ("background", "Альбом.jpg")
    assert options.normalize_channels and options.copy_ac3 and options.max_channels == 6
    form.video.setCurrentText("Копировать видео")
    assert not form.visual.isVisible() and not form.options(window.defaults).image
    form.artwork.setCurrentText("Только цвет")
    form.video.setCurrentText("Визуализация")
    assert not form.options(window.defaults).image

window.defaults.channels.setCurrentText("7.1")
window.defaults.normalize.click()
window.defaults.copy_ac3.click()
for form in window.forms:
    options = form.options(window.defaults)
    assert options.max_channels == 8 and not options.normalize_channels and not options.copy_ac3

window.dark.click()
bar = window.progress
values = []
bar.valueChanged.connect(values.append)
for phase in ("Цвета треков", "Генерация MKV"):
    bar.report(phase, 0)
    bar.report(phase, 100)
assert bar.value() == 0
QTest.qWait(1000)
assert values.count(bar.maximum()) == 2 and 0 in values
assert any(0 < v < bar.maximum() for v in values)
assert bar.text() == "100%"
bar.clear_progress()
assert bar.text() == "0%"

log = window.log
scroll = log.verticalScrollBar()
for i in range(100):
    log.write_line(str(i))
qt.processEvents()
assert scroll.value() == scroll.maximum() > 0
QTest.mouseClick(log.viewport(), Qt.MouseButton.LeftButton)
assert not window.follow.isChecked()
position = scroll.value()
log.write_line("new line")
assert scroll.value() == position
scroll.setValue(0)
log.write_line("still reading")
assert scroll.value() == 0
QTest.keyClick(log, Qt.Key.Key_End, Qt.KeyboardModifier.ControlModifier)
qt.processEvents()
assert window.follow.isChecked()
log.write_line("following again")
assert scroll.value() == scroll.maximum()
log.selectAll()
selection = log.textCursor().selectedText()
log.write_line("keep selection")
assert log.textCursor().selectedText() == selection
window.close()

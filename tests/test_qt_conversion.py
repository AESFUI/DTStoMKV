"""Check the connection from the forms through QThread to FFmpeg and back."""
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtTest import QTest

from dtstomkv.core import Cancelled, Converter
from tests.qt_case import QtCase


class ConversionWindowTests(QtCase):
    def test_cue_and_audio_settings(self):
        form = self.window.visual
        form.source.set_path("a.wav")
        with self.assertRaisesRegex(ValueError, "CUE"):
            form.snapshot(self.window.defaults)
        form.cue.set_path("a.cue")
        form.album.setText("Альбом")
        form.depth.setCurrentText("24")
        form.rate.setCurrentText("48000")
        form.resolution.setCurrentText("640x360")
        options = form.snapshot(self.window.defaults).options
        self.assertEqual((options.cue, options.album, options.video, options.resolution),
                         ("a.cue", "Альбом", "visual", "640x360"))
        self.assertEqual((options.bit_depth, options.sample_rate), ("24", "48000"))
        form.video.setCurrentText("Копировать видео")
        self.assertEqual(form.snapshot(self.window.defaults).options.video, "copy")

    def test_close_stops_work_before_destroying_window(self):
        window = self.window
        entered = threading.Event()

        def wait_for_stop(*args):
            entered.set()
            if window.worker.stop_event.wait(5):
                raise Cancelled()

        with patch("dtstomkv.gui.Converter") as converter:
            converter.return_value.stop_event.is_set.return_value = False
            converter.return_value.convert.side_effect = wait_for_stop
            window.simple.source.set_path("a.wav")
            window.show()
            window.start_button.click()
            self.assertTrue(entered.wait(5))
            self.assertFalse(window.close())
            self.finish_task()
        self.assertFalse(window.isVisible())
        self.assertIn("остановлена", window.log.toPlainText())

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
    def test_real_two_phase_conversion(self):
        window = self.window
        phases = []
        window.progress.phaseChanged.connect(phases.append)
        with tempfile.TemporaryDirectory() as directory, patch("dtstomkv.gui.QMessageBox.warning") as warning:
            source = Path(directory) / "Тест.wav"
            engine = Converter(log=lambda message: None)
            engine.run([engine.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "sine=duration=1", str(source)])
            window.simple.source.set_path(source)
            window.simple.video.setCurrentText("Визуализация")
            window.simple.resolution.setCurrentText("640x360")
            window.start_button.click()
            self.finish_task()
            QTest.qWait(850)
            warning.assert_not_called()
            self.assertTrue(source.with_suffix(".mkv").is_file())
            self.assertEqual(list(dict.fromkeys(phases)), ["Цвета треков", "Генерация MKV"])
            self.assertEqual(window.progress.text(), "100%")
            self.assertIn("Сохранено:", window.log.toPlainText())

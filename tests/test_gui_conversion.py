"""Check conversion requests, thread cancellation and staged progress."""
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from dtstomkv.core import Cancelled, Converter
from tests.gui_case import GuiCase


class ConversionWindowTests(GuiCase):
    def test_cue_and_audio_settings(self):
        form = self.window
        form.assign("mode", "visual")
        form.assign("source", "a.wav")
        with self.assertRaisesRegex(ValueError, "CUE"):
            form.snapshot()
        form.assign("cue", "a.cue")
        form.assign("album", "Альбом")
        form.assign("bit_depth", "24")
        form.assign("sample_rate", "48000")
        form.assign("resolution", "640x360")
        options = form.snapshot().options
        self.assertEqual((options.cue, options.album, options.video, options.resolution),
                         ("a.cue", "Альбом", "visual", "640x360"))
        self.assertEqual((options.bit_depth, options.sample_rate), ("24", "48000"))
        form.assign("video", "copy")
        self.assertEqual(form.snapshot().options.video, "copy")
        form.assign("mode", "simple")
        self.assertEqual(form.values["source"], "")
        form.assign("mode", "visual")
        self.assertEqual(form.snapshot().options.cue, "a.cue")

    def test_close_stops_work_before_destroying_window(self):
        window = self.window
        entered = threading.Event()

        def wait_for_stop(*args):
            entered.set()
            if window.stop_event.wait(5):
                raise Cancelled()

        with patch("dtstomkv.gui.Converter") as converter:
            converter.return_value.stop_event.is_set.return_value = False
            converter.return_value.convert.side_effect = wait_for_stop
            window.assign("source", "a.wav")
            window.click("start")
            self.assertTrue(entered.wait(5))
            window.close()
            self.view.destroy.assert_not_called()
            self.finish_task()
        self.view.destroy.assert_called_once()
        self.assertTrue(window.stop_event.is_set())

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
    def test_real_two_phase_conversion(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "Тест.wav"
            engine = Converter(log=lambda message: None)
            engine.run([engine.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "sine=duration=1", str(source)])
            self.window.assign("source", str(source))
            self.window.assign("video", "visual")
            self.window.assign("resolution", "640x360")
            self.window.click("start")
            self.finish_task()
            self.assertEqual(self.errors, [])
            self.assertTrue(source.with_suffix(".mkv").is_file())
            phases = [value for key, value in self.states if key == "status"]
            self.assertLess(phases.index("Цвета треков"), phases.index("Генерация MKV"))
            self.assertEqual(self.states.count(("percent", "100%")), 2)
            self.assertIn("Сохранено:", self.messages[-1])

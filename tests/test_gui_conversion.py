"""Check conversion requests, thread cancellation and staged progress."""
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from dtstomkv.core import Cancelled, Converter
from tests.gui_case import GuiCase


class ConversionWindowTests(GuiCase):
    def test_single_file_image_without_cue(self):
        model = self.window
        model.assign("source", "Музыка.wav")
        self.assertIn("pick_image", {key for row in model.rows() for key, _ in row})
        self.view.browse.return_value = ""
        model.click("pick_image")
        self.assertEqual(model.snapshot().options.video, "none")
        self.view.browse.return_value = "Обложка.jpg"
        model.click("pick_image")
        options = model.snapshot().options
        self.assertEqual((options.video, options.layout, options.image, options.cue),
                         ("visual", "left", "Обложка.jpg", ""))
        model.assign("layout", "background")
        model.assign("video", "copy")
        self.assertFalse(model.snapshot().options.image)
        model.click("pick_image")
        self.assertEqual(model.snapshot().options.layout, "background")
        model.assign("layout", "color")
        self.assertFalse(model.snapshot().options.image)

    def test_video_background(self):
        model = self.window
        model.assign("source", "a.mkv")
        self.assertNotIn("video_track", {key for row in model.rows() for key, _ in row})
        model.assign("video", "copy")
        keys = {key for row in model.rows() for key, _ in row}
        self.assertNotIn("video_file", keys)
        self.assertNotIn("pick_video_file", keys)
        options = model.snapshot().options
        self.assertEqual(options.video, "copy")
        model.assign("video", "visual")
        model.assign("layout", "video")
        keys = {key for row in model.rows() for key, _ in row}
        self.assertIn("video_file", keys)
        self.assertIn("pick_video_file", keys)
        self.assertIn("mix_video_color", keys)
        self.assertFalse(model.values["mix_video_color"])
        options = model.snapshot().options
        self.assertEqual((options.layout, options.image, options.video_file,
                          options.mix_video_color), ("video", "", "", False))
        self.view.browse.return_value = "Концерт.mp4"
        model.click("pick_video_file")
        self.view.browse.assert_called_with("video_file", "")
        options = model.snapshot().options
        self.assertEqual((options.video, options.layout, options.video_file),
                         ("visual", "video", "Концерт.mp4"))
        model.assign("mix_video_color", True)
        self.assertTrue(model.snapshot().options.mix_video_color)
        model.assign("layout", "left")
        keys = {key for row in model.rows() for key, _ in row}
        self.assertNotIn("mix_video_color", keys)
        self.assertNotIn("video_file", keys)
        options = model.snapshot().options
        self.assertEqual((options.mix_video_color, options.video_file), (False, ""))
        model.assign("layout", "video")
        self.assertEqual(model.snapshot().options.video_file, "Концерт.mp4")
        model.assign("image", "Фон.jpg")
        options = model.snapshot().options
        self.assertEqual((options.video, options.layout, options.image), ("visual", "left", "Фон.jpg"))
        self.assertEqual(options.video_file, "")
        model.assign("mode", "visual")
        model.assign("cue", "a.cue")
        model.assign("layout", "video")
        keys = {key for row in model.rows() for key, _ in row}
        self.assertNotIn("image", keys)
        self.assertIn("video_file", keys)
        self.assertIn("pick_video_file", keys)
        self.assertIn("mix_video_color", keys)

    def test_background_without_mixing_reports_only_encoding(self):
        model = self.window
        model.assign("source", "music.wav")
        model.assign("video", "visual")
        model.assign("layout", "video")
        model.assign("video_file", "background.mp4")
        with patch("dtstomkv.gui.Converter") as converter:
            engine = converter.return_value
            engine.stop_event.is_set.return_value = False
            engine.convert.side_effect = lambda *_: converter.call_args.kwargs["on_progress"](50)
            model.click("start")
            self.finish_task()
        self.assertFalse(self.errors)
        self.assertIn(("status", "Генерация MKV"), self.states)
        self.assertNotIn(("status", "Цвета треков"), self.states)

    def test_48k_check_applies_only_to_lpcm(self):
        form = self.window
        form.assign("source", "a.wav")
        self.assertTrue(form.values["convert_48k"])
        form.refresh()
        self.view.enable.assert_any_call("convert_48k", True)
        self.assertTrue(form.snapshot().options.convert_48k)
        form.assign("codec", "flac")
        self.view.enable.assert_any_call("convert_48k", False)
        form.assign("codec", "lpcm")
        form.assign("convert_48k", False)
        self.assertFalse(form.snapshot().options.convert_48k)
        form.assign("convert_48k", True)
        self.assertTrue(form.snapshot().options.convert_48k)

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
            image = Path(directory) / "Картинка.png"
            Image.new("RGB", (80, 80), "red").save(image)
            self.window.assign("image", str(image))
            self.window.assign("resolution", "640x360")
            self.window.click("start")
            self.finish_task()
            self.assertEqual(self.errors, [])
            self.assertTrue(source.with_suffix(".mkv").is_file())
            self.assertIn(f"Обложка слева: {image}", self.messages)
            phases = [value for key, value in self.states if key == "status"]
            self.assertLess(phases.index("Цвета треков"), phases.index("Генерация MKV"))
            self.assertEqual(self.states.count(("percent", "100%")), 2)
            self.assertIn("Сохранено:", self.messages[-1])

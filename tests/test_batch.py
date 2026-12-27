"""Check GUI job snapshots and batch orchestration without a display server."""
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import Mock
from pathlib import Path

from dtstomkv.core import Converter
from tests.gui_case import GuiCase


class BatchTests(GuiCase):
    def setUp(self):
        super().setUp()
        self.window.assign("mode", "batch")

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
    def test_mixed_dts_and_ac3_batch_copies_only_ac3(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            source = folder / "input"
            source.mkdir()
            output = folder / "output"
            engine = Converter(log=lambda message: None)
            for name, codec, extra in (("dolby.ac3", "ac3", []),
                                       ("surround.dts", "dca", ["-strict", "-2"])):
                engine.run([engine.ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                            "anullsrc=r=44100:cl=5.0(side)", "-t", "0.5",
                            "-c:a", codec, *extra, str(source / name)])
            app = self.window
            app.assign("source", str(source))
            app.assign("output", str(output))
            app.assign("bitrate", "192k")
            task = app.snapshot()
            app.assign("copy_ac3", False)
            self.assertEqual(task.run(engine), (2, 0))
            dolby = engine.probe(output / "dolby.mkv")["streams"][0]
            dts = engine.probe(output / "surround.mkv")["streams"][0]
            self.assertEqual((dolby["codec_name"], dolby["channels"]), ("ac3", 5))
            self.assertEqual((dts["codec_name"], dts["channels"]), ("pcm_s24le", 6))
            def digest(path):
                return engine.run([engine.ffmpeg, "-v", "error", "-i", str(path),
                                   "-map", "0:a:0", "-c:a", "copy", "-f", "hash", "-"], capture=True)
            self.assertEqual(digest(source / "dolby.ac3"), digest(output / "dolby.mkv"))

    def test_visual_settings_are_snapshotted_for_the_whole_batch(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "first.wav").touch()
            (folder / "second.wav").touch()
            app = self.window
            app.assign("source", directory)
            app.assign("video", "visual")
            app.assign("layout", "left")
            app.assign("image", "Фон.png")
            task = app.snapshot()
            app.assign("normalize_channels", False)
            app.assign("copy_ac3", False)
            app.assign("max_channels", 8)
            app.assign("video", "none")
            app.assign("layout", "color")
            app.assign("image", "")
            percentages = []
            engine = Mock(on_progress=percentages.append, stop_event=threading.Event())
            def convert(*args):
                for percent in (0.0, 100.0, 0.0, 50.0, 100.0):
                    engine.on_progress(percent)
            engine.convert.side_effect = convert
            self.assertEqual(task.run(engine), (2, 0))
            self.assertEqual(engine.convert.call_count, 2)
            for call in engine.convert.call_args_list:
                self.assertEqual(call.args[2].video, "visual")
                self.assertEqual(call.args[2].layout, "left")
                self.assertEqual(call.args[2].image, "Фон.png")
                self.assertTrue(call.args[2].normalize_channels)
                self.assertTrue(call.args[2].copy_ac3)
                self.assertEqual(call.args[2].max_channels, 6)
            self.assertEqual(percentages, [0.0, 100.0, 0.0, 50.0, 100.0] * 2)

    def test_external_video_background_is_shared_by_batch_jobs(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "first.wav").touch()
            (folder / "second.wav").touch()
            app = self.window
            app.assign("source", directory)
            app.assign("video", "visual")
            app.assign("layout", "video")
            background = folder / "Фон.mkv"
            background.touch()
            app.assign("video_file", str(background))
            items = app.snapshot().items()
            self.assertEqual(len(items), 2)
            for item in items:
                self.assertEqual((item.options.layout, item.options.video_file),
                                 ("video", str(background)))

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
    def test_snapshot_and_repeat_batch_with_uppercase_cue(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            messages = []
            engine = Converter(log=messages.append)
            subprocess.run([engine.ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                            "sine=duration=0.5:sample_rate=48000", str(folder / "album.wav")], check=True)
            shutil.copyfile(folder / "album.wav", folder / "without-cue.wav")
            (folder / "album.CUE").write_text('TRACK 01 AUDIO\nTITLE "Track"\nINDEX 01 00:00:00\n')
            app = self.window
            app.assign("source", directory)
            app.assign("codec", "flac")
            task = app.snapshot()
            app.assign("codec", "ac3")
            failures = []
            def run():
                try:
                    task.run(engine)
                except Exception as error:
                    failures.append(error)
            worker = threading.Thread(target=run)
            worker.start()
            worker.join(timeout=20)
            self.assertFalse(worker.is_alive())
            self.assertEqual(failures, [])
            self.assertEqual(engine.probe(folder / "album.mkv")["streams"][0]["codec_name"], "flac")
            self.assertEqual(engine.probe(folder / "without-cue.mkv")["streams"][0]["codec_name"], "flac")
            self.assertEqual(task.run(engine), (2, 2))
            self.assertIn("Найдено файлов: 2", messages)
            self.assertEqual(sum(message.startswith("Исходный звук:") for message in messages), 2)
            self.assertEqual(sum(message.startswith("Выходной звук: FLAC") for message in messages), 2)
            self.assertFalse((folder / "album_lpcm.mkv").exists())

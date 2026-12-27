"""Local artwork selection, image geometry and encoded CUE overlays."""
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image, features

from dtstomkv.artwork import image_candidates, prepare_artwork
from dtstomkv.core import Converter, Options
from dtstomkv.runtime import font_path


class ArtworkTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.source = self.folder / "Альбом.mix.wav"
        self.messages = []

    def prepare(self, layout="left", image=""):
        return prepare_artwork(self.source, layout, image, (640, 360), self.folder, self.messages.append)

    def test_auto_priority_and_bad_candidates(self):
        names = ["альбом.MIX.PNG", "Cover.JPG", "folder.jpeg", "FRONT.webp"]
        for name in reversed(names):
            (self.folder / name).touch()
        (self.folder / "other.png").touch()
        self.assertEqual([p.name for p in image_candidates(self.source)], names)
        Image.new("RGB", (240, 120), "red").save(self.folder / "Cover.JPG")
        self.assertEqual(self.prepare(), "left")
        self.assertIn(names[0], self.messages[0])
        self.assertIn(names[1], self.messages[1])
        with Image.open(self.folder / "artwork.png") as overlay:
            self.assertEqual(overlay.size, (230, 115))

    def test_color_skips_lookup_and_missing_artwork_keeps_color_layout(self):
        with patch("dtstomkv.artwork.image_candidates") as search:
            self.assertEqual(self.prepare("color"), "color")
            search.assert_not_called()
        self.assertEqual(self.prepare(), "color")
        self.assertFalse((self.folder / "artwork.png").exists())
        with self.assertRaisesRegex(ValueError, "missing.png"):
            self.prepare("background", self.folder / "missing.png")

    def test_explicit_background_is_cropped_and_tinted(self):
        Image.new("RGB", (100, 100), "black").save(self.folder / "cover.png")
        custom = self.folder / "Фото 100% 'фон'.png"
        image = Image.new("RGBA", (100, 100), "white")
        image.paste("black", (0, 0, 100, 15))
        image.paste((0, 0, 0, 0), (40, 40, 60, 60))
        image.save(custom)
        self.assertEqual(self.prepare("background", custom), "background")
        with Image.open(self.folder / "artwork.png") as overlay:
            self.assertEqual(overlay.size, (640, 360))
            self.assertEqual(overlay.getpixel((0, 0)), (120, 120, 120, 102))
            self.assertEqual(overlay.getpixel((320, 180))[3], 0)

    @unittest.skipUnless(features.check("webp"), "WebP support required")
    def test_webp_portrait(self):
        Image.new("RGB", (100, 200), "blue").save(self.folder / "front.webp")
        self.assertEqual(self.prepare(), "left")
        with Image.open(self.folder / "artwork.png") as overlay:
            self.assertEqual(overlay.size, (115, 230))

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
    def test_static_artwork_over_changing_track_colors(self):
        try:
            font_path()
        except RuntimeError as error:
            self.skipTest(str(error))
        engine = Converter(log=self.messages.append)
        engine.run([engine.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "sine=d=2", str(self.source)])
        cue = self.folder / "album.cue"
        cue.write_text('TRACK 01 AUDIO\nTITLE "Джингл Welte — механическое фортепиано"\n'
                       'INDEX 01 00:00:00\nTRACK 02 AUDIO\nINDEX 01 00:01:00\n', encoding="utf-8")
        Image.new("RGB", (120, 120), "red").save(self.folder / "cover.png")
        for layout in ("left", "background"):
            with self.subTest(layout=layout):
                output = self.folder / f"{layout}.mkv"
                raw = output.with_suffix(".rgb")
                options = Options(video="visual", layout=layout, cue=str(cue), resolution="640x360", fps=2)
                with patch("dtstomkv.visualization.sound_color", side_effect=["0x006000", "0x000060"]):
                    engine.convert(self.source, output, options)
                engine.run([engine.ffmpeg, "-v", "error", "-i", str(output), "-f", "rawvideo",
                            "-pix_fmt", "rgb24", str(raw)])
                frames = np.frombuffer(raw.read_bytes(), np.uint8).reshape(4, 360, 640, 3)
                self.assertGreater(frames[0, 10, 10, 1], 40)
                self.assertGreater(frames[-1, 10, 10, 2], 40)
                if layout == "left":
                    # The two lines should have a small gap, not an empty third line.
                    title = frames[0, 118:200, 300:]
                    rows = np.flatnonzero(np.any(np.all(title > 180, axis=-1), axis=1))
                    gap = np.diff(rows).max() - 1
                    self.assertGreaterEqual(gap, 2)
                    self.assertLessEqual(gap, 12)
                    self.assertTrue(np.all(frames[:, 180, 150, 0] > 220))
                    self.assertTrue(np.all(frames[:, 10, 10, 0] < 10))
                    self.assertFalse(np.any(np.all(frames[:, :, :290] > 200, axis=-1)))
                else:
                    self.assertTrue(np.all(frames[:, 10, 10, 0] > 30))
                for y in ((210, 235) if layout == "left" else (234, 259)):
                    self.assertTrue(np.any(np.all(frames[-1, y:y + 16, 300:] > 200, axis=-1)))

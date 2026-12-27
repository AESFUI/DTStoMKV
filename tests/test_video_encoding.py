"""H.264 visualization preserves audio and chapters and decodes with FFmpeg."""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from dtstomkv.core import Converter, Options
from dtstomkv.runtime import font_path, process_options


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
class VideoEncodingTests(unittest.TestCase):
    def setUp(self):
        try:
            font_path()
        except RuntimeError as error:
            self.skipTest(str(error))
        self.temp = tempfile.TemporaryDirectory(prefix="Видео ' test ")
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.messages = []
        self.engine = Converter(log=self.messages.append)
        self.source = self.folder / "source.wav"
        self.engine.run([self.engine.ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                         "sine=duration=0.8:sample_rate=48000", "-ac", "2", str(self.source)])
        self.cue = self.folder / "album.cue"
        self.cue.write_text('TRACK 01 AUDIO\nTITLE "Длинное название: 100% музыки на экране"\n'
                            'INDEX 01 00:00:00\nTRACK 02 AUDIO\nTITLE "Второй"\n'
                            'INDEX 01 00:00:30\n', encoding="utf-8")

    def test_h264_preserves_audio_and_chapters_and_decodes(self):
        output = self.folder / "h264.mkv"
        self.engine.convert(self.source, output, Options(video="visual", cue=str(self.cue), resolution="320x240"))
        data = self.engine.probe(output)
        video = next(stream for stream in data["streams"] if stream["codec_type"] == "video")
        audio = next(stream for stream in data["streams"] if stream["codec_type"] == "audio")
        self.assertEqual(video["codec_name"], "h264")
        self.assertEqual((video["width"], video["height"]), (320, 240))
        self.assertEqual((audio["codec_name"], audio["sample_rate"], audio["channels"]), ("pcm_s16le", "48000", 2))
        self.assertAlmostEqual(float(data["format"]["duration"]), 0.8, delta=0.15)
        chapters = json.loads(self.engine.run([self.engine.ffprobe, "-v", "error", "-show_chapters",
                                               "-of", "json", str(output)], capture=True))["chapters"]
        self.assertEqual(len(chapters), 2)
        self.assertEqual(chapters[1]["tags"]["title"], "Второй")
        self.engine.run([self.engine.ffmpeg, "-v", "error", "-i", str(output),
                         "-map", "0:v:0", "-f", "null", "-"])
        def audio_hash(path):
            return self.engine.run([self.engine.ffmpeg, "-v", "error", "-i", str(path),
                                    "-map", "0:a:0", "-f", "hash", "-"], capture=True)
        self.assertEqual(audio_hash(self.source), audio_hash(output))

    def test_missing_encoder_fails_before_staging_and_does_not_affect_audio_mode(self):
        self.engine._video_encoders = set()
        output = self.folder / "keep.mkv"
        output.write_bytes(b"original")
        with self.assertRaisesRegex(ValueError, "libx264"):
            self.engine.convert(self.source, output, Options(video="visual", overwrite=True))
        self.assertEqual(output.read_bytes(), b"original")
        self.assertFalse(list(self.folder.glob("dtstomkv-*")))
        for mode in ("none", "copy"):
            self.engine.convert(self.source, self.folder / f"{mode}.mkv", Options(video=mode))

    def test_selected_video_track_as_visualization_background(self):
        import numpy as np
        from unittest.mock import patch
        source = self.folder / "multi.mkv"
        self.engine.run([self.engine.ffmpeg, "-v", "error", "-y",
                         "-f", "lavfi", "-i", "color=c=red:s=80x60:r=10:d=0.3",
                         "-f", "lavfi", "-i", "color=c=blue:s=80x60:r=10:d=0.3",
                         "-i", str(self.source), "-map", "2:a", "-map", "0:v", "-map", "1:v",
                         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le", str(source)])
        for track, expected in ((1, 0), (2, 2)):
            with self.subTest(track=track):
                output = self.folder / f"background-{track}.mkv"
                options = Options(video="visual", layout="video", video_track=track,
                                  resolution="160x120", fps=5, crf=0)
                with patch("dtstomkv.core.sound_color", return_value="0x000000"):
                    self.engine.convert(source, output, options)
                data = self.engine.probe(output)
                video = next(s for s in data["streams"] if s["codec_type"] == "video")
                self.assertEqual((video["codec_name"], video["width"], video["height"]), ("h264", 160, 120))
                self.assertAlmostEqual(float(data["format"]["duration"]), 0.8, delta=0.1)
                raw = output.with_suffix(".rgb")
                self.engine.run([self.engine.ffmpeg, "-v", "error", "-i", str(output),
                                 "-f", "rawvideo", "-pix_fmt", "rgb24", str(raw)])
                frames = np.frombuffer(raw.read_bytes(), np.uint8).reshape(-1, 120, 160, 3)
                self.assertGreaterEqual(len(frames), 4)
                # The short clip loops to fill the whole audio and keeps the selected hue.
                corner = frames[-1, 5, 5]
                other = 2 if expected == 0 else 0
                self.assertGreater(int(corner[expected]), 40)
                self.assertLess(int(corner[other]), 30)
                self.assertGreater(int(frames[-1].max()), 150)
        mixed = self.folder / "background-mixed.mkv"
        with patch("dtstomkv.core.sound_color", return_value="0x00ff00"):
            self.engine.convert(source, mixed,
                                Options(video="visual", layout="video", video_track=2,
                                        mix_video_color=True, resolution="160x120", fps=5, crf=0))
        raw = mixed.with_suffix(".rgb")
        self.engine.run([self.engine.ffmpeg, "-v", "error", "-i", str(mixed),
                         "-f", "rawvideo", "-pix_fmt", "rgb24", str(raw)])
        frames = np.frombuffer(raw.read_bytes(), np.uint8).reshape(-1, 120, 160, 3)
        corner = frames[-1, 5, 5]
        self.assertGreater(int(corner[2]), 40)
        self.assertGreater(int(corner[1]), 60)
        with self.assertRaisesRegex(ValueError, "Видеодорожка 3"):
            self.engine.convert(source, self.folder / "missing.mkv",
                                Options(video="visual", layout="video", video_track=3,
                                        resolution="160x120"))
        with self.assertRaisesRegex(ValueError, "нет видеодорожки"):
            self.engine.convert(self.source, self.folder / "no-video.mkv",
                                Options(video="visual", layout="video", resolution="160x120"))
        cli_output = self.folder / "cli-background.mkv"
        result = subprocess.run([sys.executable, "-m", "dtstomkv", "convert", str(source), str(cli_output),
                                 "--video", "visual", "--layout", "video", "--video-track", "2",
                                 "--mix-video-color", "--resolution", "160x120", "--fps", "5"],
                                capture_output=True, **process_options())
        self.assertEqual(result.returncode, 0, result.stderr)
        videos = [s for s in self.engine.probe(cli_output)["streams"] if s["codec_type"] == "video"]
        self.assertEqual(len(videos), 1)
        self.assertEqual(videos[0]["width"], 160)

    def test_external_video_file_as_visualization_background(self):
        import numpy as np
        video = self.folder / "background video.mkv"
        self.engine.run([self.engine.ffmpeg, "-v", "error", "-y",
                         "-f", "lavfi", "-i", "color=c=red:s=80x60:r=10:d=0.3",
                         "-f", "lavfi", "-i", "color=c=blue:s=80x60:r=10:d=0.3",
                         "-map", "0:v", "-map", "1:v", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                         str(video)])
        output = self.folder / "external-background.mkv"
        self.engine.convert(self.source, output,
                            Options(video="visual", layout="video", video_file=str(video), video_track=2,
                                    resolution="160x120", fps=5, crf=0))
        data = self.engine.probe(output)
        video_stream = next(s for s in data["streams"] if s["codec_type"] == "video")
        self.assertEqual((video_stream["codec_name"], video_stream["width"], video_stream["height"]),
                         ("h264", 160, 120))
        self.assertAlmostEqual(float(data["format"]["duration"]), 0.8, delta=0.1)
        raw = output.with_suffix(".rgb")
        self.engine.run([self.engine.ffmpeg, "-v", "error", "-i", str(output),
                         "-f", "rawvideo", "-pix_fmt", "rgb24", str(raw)])
        frames = np.frombuffer(raw.read_bytes(), np.uint8).reshape(-1, 120, 160, 3)
        self.assertGreaterEqual(len(frames), 4)
        corner = frames[-1, 5, 5]
        self.assertGreater(int(corner[2]), 40)
        self.assertLess(int(corner[0]), 30)
        self.assertGreater(int(frames[-1].max()), 150)
        with self.assertRaisesRegex(ValueError, "Видеофайл не найден"):
            self.engine.convert(self.source, self.folder / "missing-file.mkv",
                                Options(video="visual", layout="video",
                                        video_file=str(self.folder / "missing.mp4"), resolution="160x120"))
        with self.assertRaisesRegex(ValueError, "нет видеодорожек"):
            self.engine.convert(self.source, self.folder / "no-track.mkv",
                                Options(video="visual", layout="video", video_file=str(self.source),
                                        resolution="160x120"))
        with self.assertRaisesRegex(ValueError, "Видеодорожка 3"):
            self.engine.convert(self.source, self.folder / "missing-track.mkv",
                                Options(video="visual", layout="video", video_file=str(video),
                                        video_track=3, resolution="160x120"))
        with self.assertRaisesRegex(ValueError, "только в режиме"):
            self.engine.convert(self.source, self.folder / "wrong-layout.mkv",
                                Options(video="visual", layout="left", video_file=str(video),
                                        resolution="160x120"))
        with self.assertRaisesRegex(ValueError, "совпадают"):
            self.engine.convert(self.source, video,
                                Options(video="visual", layout="video", video_file=str(video),
                                        resolution="160x120", overwrite=True))
        cli_output = self.folder / "cli-external-background.mkv"
        result = subprocess.run([sys.executable, "-m", "dtstomkv", "convert", str(self.source), str(cli_output),
                                 "--video", "visual", "--layout", "video", "--video-file", str(video),
                                 "--video-track", "2", "--resolution", "160x120", "--fps", "5"],
                                capture_output=True, **process_options())
        self.assertEqual(result.returncode, 0, result.stderr)
        cli_videos = [s for s in self.engine.probe(cli_output)["streams"] if s["codec_type"] == "video"]
        self.assertEqual([(s["width"], s["height"]) for s in cli_videos], [(160, 120)])
        invalid = subprocess.run([sys.executable, "-m", "dtstomkv", "convert", str(self.source),
                                  str(self.folder / "invalid.mkv"), "--video-file", str(video)],
                                 capture_output=True, **process_options())
        self.assertNotEqual(invalid.returncode, 0)

    def test_cli_uses_h264(self):
        output = self.folder / "cli.mkv"
        result = subprocess.run([sys.executable, "-m", "dtstomkv", "convert", str(self.source), str(output),
                                 "--video", "visual", "--resolution", "320x240"],
                                capture_output=True, **process_options())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("h264", {stream["codec_name"] for stream in self.engine.probe(output)["streams"]})

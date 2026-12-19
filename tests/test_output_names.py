"""Automatic file names in CLI, Lite forms, and batch jobs."""
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from dtstomkv.core import Converter, Options, default_output
from dtstomkv.jobs import Job
from dtstomkv.runtime import process_options
from tests.gui_case import GuiCase


class OutputNameTests(unittest.TestCase):
    def test_changes_only_the_last_extension(self):
        self.assertEqual(default_output(Path("album.mix.DTS")), Path("album.mix.mkv"))
        self.assertEqual(default_output(Path("input/Музыка.mkv"), "output"), Path("output/Музыка.mkv"))


class GuiNameTests(GuiCase):
    def test_gui_follows_input_and_preserves_chosen_directory(self):
        for mode in ("simple", "visual"):
            self.window.assign("mode", mode)
            self.window.assign("source", "first/Альбом.dts")
            self.assertEqual(Path(self.window.values["output"]), Path("first/Альбом.mkv"))
            self.window.assign("source", "second/Other.flac")
            self.assertEqual(Path(self.window.values["output"]), Path("second/Other.mkv"))
            self.window.assign("output", "chosen/Other.mkv")
            self.window.assign("source", "third/Next.wav")
            self.assertEqual(Path(self.window.values["output"]), Path("chosen/Next.mkv"))


class BatchNameTests(unittest.TestCase):
    def test_mkv_keeps_its_name_in_another_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            source, output = Path(directory) / "input", Path(directory) / "output"
            source.mkdir()
            for name in ("Альбом.mkv", "Other_lpcm.flac"):
                (source / name).touch()
            job = Job(source, output, Options(), batch=True)
            self.assertEqual({item.output.name for item in job.items()},
                             {"Альбом.mkv", "Other_lpcm.mkv"})

    def test_same_directory_mkv_and_colliding_names_fail_before_start(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory)
            (source / "album.mkv").touch()
            job = Job(source, source, Options(), batch=True)
            with self.assertRaisesRegex(ValueError, "другую папку"):
                job.items()
            (source / "album.wav").touch()
            # Existing output next to its source is excluded on repeat runs.
            self.assertEqual([item.source.name for item in job.items()], ["album.wav"])
            (source / "album.flac").touch()
            with self.assertRaisesRegex(ValueError, "Совпадает выходное имя"):
                job.items()


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
class CliNameTests(unittest.TestCase):
    def test_default_name_and_directory_destination(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            engine = Converter(log=lambda message: None)
            source = work / "Альбом.mix.wav"
            engine.run([engine.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "sine=duration=0.3", str(source)])
            output_directory = work / "other"
            output_directory.mkdir()
            for destination in ([], [str(output_directory)]):
                result = subprocess.run([sys.executable, "-m", "dtstomkv", "convert", str(source), *destination],
                                        capture_output=True, **process_options())
                self.assertEqual(result.returncode, 0, result.stderr)
                expected = default_output(source, output_directory if destination else work)
                self.assertTrue(expected.is_file())
                self.assertIn(b"100.0%", result.stdout)

"""Exercise the asynchronous probe and queued GUI updates."""
import threading
from unittest.mock import patch

from tests.qt_case import QtCase


@patch("dtstomkv.gui.Converter")
class AudioInfoTests(QtCase):
    def setUp(self):
        super().setUp()
        self.window.simple.source.set_path("audio.dts")

    def test_probed_and_automatic_depth(self, converter):
        for fields, expected in (({}, "24 bit (Auto)"),
                                 ({"bits_per_raw_sample": "0", "bits_per_sample": 0}, "24 bit (Auto)"),
                                 ({"bits_per_sample": 16}, "16 bit"),
                                 ({"bits_per_raw_sample": "24", "bits_per_sample": 16}, "24 bit")):
            with self.subTest(fields=fields):
                converter.return_value.probe.return_value = {"streams": [
                    dict(codec_type="audio", codec_name="dts", sample_rate="44100", channels=7, **fields)]}
                self.window.probe()
                self.finish_task()
                text = f"AUDIO: dts | 44100 Hz | 7 ch | {expected}"
                self.assertEqual(self.window.info.text(), text)
                self.assertEqual(self.window.log.toPlainText(), text)

    def test_probe_does_not_block_gui_and_ignores_stale_result(self, converter):
        entered, release = threading.Event(), threading.Event()

        def probe(path):
            entered.set()
            if not release.wait(5):
                raise RuntimeError("Test did not release probe")
            return {"streams": [{"codec_type": "video", "codec_name": "h264"}]}

        converter.return_value.probe.side_effect = probe
        self.window.probe()
        try:
            self.assertTrue(entered.wait(5))
            self.assertFalse(self.window.start_button.isEnabled())
            self.window.probe()
            self.assertEqual(converter.call_count, 1)
            self.window.simple.source.set_path("another.dts")
        finally:
            release.set()
            self.finish_task()
        self.assertEqual(self.window.info.text(), "")
        self.assertTrue(self.window.start_button.isEnabled())

    def test_probe_error_is_displayed_on_gui_thread(self, converter):
        converter.return_value.probe.side_effect = RuntimeError("bad input")
        with patch("dtstomkv.gui.QMessageBox.warning") as warning:
            self.window.probe()
            self.finish_task()
            warning.assert_called_once_with(self.window, "Ошибка", "bad input")
        self.assertEqual(self.window.info.text(), "")

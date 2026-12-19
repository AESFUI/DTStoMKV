"""Exercise the asynchronous probe and queued GUI updates."""
import threading
from unittest.mock import patch

from tests.gui_case import GuiCase


@patch("dtstomkv.gui.Converter")
class AudioInfoTests(GuiCase):
    def setUp(self):
        super().setUp()
        self.window.assign("source", "audio.dts")

    def test_probed_and_automatic_depth(self, converter):
        for fields, expected in (({}, "24 bit (Auto)"),
                                 ({"bits_per_raw_sample": "0", "bits_per_sample": 0}, "24 bit (Auto)"),
                                 ({"bits_per_sample": 16}, "16 bit"),
                                 ({"bits_per_raw_sample": "24", "bits_per_sample": 16}, "24 bit")):
            with self.subTest(fields=fields):
                converter.return_value.probe.return_value = {"streams": [
                    dict(codec_type="audio", codec_name="dts", sample_rate="44100", channels=7, **fields)]}
                self.window.click("probe")
                self.finish_task()
                text = f"AUDIO: dts | 44100 Hz | 7 ch | {expected}"
                self.assertEqual(self.messages[-1], text)

    def test_probe_does_not_block_gui_and_ignores_stale_result(self, converter):
        entered, release = threading.Event(), threading.Event()

        def probe(path):
            entered.set()
            if not release.wait(5):
                raise RuntimeError("Test did not release probe")
            return {"streams": [{"codec_type": "video", "codec_name": "h264"}]}

        converter.return_value.probe.side_effect = probe
        self.window.click("probe")
        try:
            self.assertTrue(entered.wait(5))
            self.assertTrue(self.window.running)
            self.window.click("probe")
            self.assertEqual(converter.call_count, 1)
            self.window.assign("source", "another.dts")
        finally:
            release.set()
            self.finish_task()
        self.assertEqual(self.messages, [])
        self.view.enable.assert_any_call("start", True)

    def test_probe_error_is_displayed_on_gui_thread(self, converter):
        converter.return_value.probe.side_effect = RuntimeError("bad input")
        self.window.click("probe")
        self.finish_task()
        self.assertEqual(self.errors, [("bad input", threading.current_thread())])

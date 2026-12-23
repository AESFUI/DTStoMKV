"""Decode DSF fixtures with a distinct tone in each speaker channel."""
import shutil
import struct
import tempfile
import unittest
from pathlib import Path

import numpy as np

from dtstomkv.core import Converter, Options, SUPPORTED_EXTS
from dtstomkv.runtime import font_path


def write_dsf(path, frequencies, dsd_rate, msb_first):
    channels = len(frequencies)
    channel_type = {5: 6, 6: 7}[channels]
    block_size = 4096
    blocks = 64 * (dsd_rate // 2822400)
    samples = block_size * 8 * blocks
    time = np.arange(samples) / dsd_rate
    planes = []
    for frequency in frequencies:
        # A first-order delta-sigma modulator produces a 1-bit test signal.
        integrator = np.cumsum(0.5 + 0.1 * np.sin(2 * np.pi * frequency * time))
        bits = np.diff(np.floor(integrator), prepend=0).astype(np.uint8)
        packed = np.packbits(bits, bitorder="big" if msb_first else "little")
        planes.append(packed.reshape(-1, block_size))
    payload = np.stack(planes, axis=1).tobytes()
    header = (
        struct.pack("<4sQQQ", b"DSD ", 28, len(payload) + 92, 0)
        + struct.pack("<4sQ6IQI4x", b"fmt ", 52, 1, 0, channel_type, channels, dsd_rate,
                      8 if msb_first else 1, samples, block_size)
        + struct.pack("<4sQ", b"data", len(payload) + 12)
    )
    path.write_bytes(header + payload)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
class DsfTests(unittest.TestCase):
    def assert_channel_tones(self, engine, output, frequencies, rate):
        raw = output.with_suffix(".f32")
        engine.run([engine.ffmpeg, "-v", "error", "-i", str(output), "-map", "0:a:0",
                    "-c:a", "pcm_f32le", "-f", "f32le", str(raw)])
        audio = np.fromfile(raw, dtype="<f4").reshape(-1, len(frequencies))
        for channel, frequency in zip(audio.T, frequencies):
            if frequency == 0:
                self.assertEqual(np.max(np.abs(channel)), 0)
            else:
                spectrum = np.abs(np.fft.rfft(channel))
                self.assertAlmostEqual(np.argmax(spectrum) * rate / len(channel), frequency, delta=8)

    def test_dsd64_51_auto_lpcm_keeps_speaker_order(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            source, output = work / "Альбом.DSF", work / "album.mkv"
            frequencies = (220, 330, 440, 55, 660, 880)
            write_dsf(source, frequencies, 2822400, msb_first=False)
            self.assertIn(source.suffix.lower(), SUPPORTED_EXTS)
            messages = []
            engine = Converter(log=messages.append)
            engine.convert(source, output)
            audio = engine.probe(output)["streams"][0]
            self.assertEqual((audio["codec_name"], audio["channels"], audio["sample_rate"]),
                             ("pcm_s24le", 6, "48000"))
            self.assertIn("Исходный звук: DSD · 1 bit · 2.8224 MHz · 5.1", messages)
            self.assert_channel_tones(engine, output, frequencies, 48000)
            original = work / "original-rate.mkv"
            engine.convert(source, original, Options(convert_48k=False))
            audio = engine.probe(original)["streams"][0]
            self.assertEqual(audio["sample_rate"], "88200")
            self.assert_channel_tones(engine, original, frequencies, 88200)

    def test_dsd128_50_with_cue_visualization_and_explicit_rate(self):
        try:
            font_path()
        except RuntimeError as error:
            self.skipTest(str(error))
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            source, cue, output = work / "album.dsf", work / "album.cue", work / "album.mkv"
            frequencies = (220, 330, 440, 660, 880)
            write_dsf(source, frequencies, 5644800, msb_first=True)
            cue.write_text('TRACK 01 AUDIO\nINDEX 01 00:00:00\nTRACK 02 AUDIO\nINDEX 01 00:00:30\n')
            engine = Converter(log=lambda message: None)
            engine.convert(source, output, Options(video="visual", cue=str(cue), resolution="320x240",
                                                   sample_rate="48000", bit_depth="16"))
            audio, video = engine.probe(output)["streams"]
            self.assertEqual((audio["codec_name"], audio["channels"], audio["sample_rate"]),
                             ("pcm_s16le", 6, "48000"))
            self.assertEqual(video["codec_name"], "h264")
            self.assert_channel_tones(engine, output, (220, 330, 440, 0, 660, 880), 48000)

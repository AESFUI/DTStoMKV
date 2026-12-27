"""Sample short audio excerpts and derive a track color."""
import colorsys
import wave


def sound_features(samples, sample_rate=22050):
    import numpy as np
    rms = float(np.sqrt(np.mean(samples ** 2))) if len(samples) else 0.0
    peak = float(np.max(np.abs(samples))) if len(samples) else 0.0
    if len(samples) < 2048:
        samples = np.pad(samples, (0, 2048 - len(samples)))
    frames = samples[:len(samples) // 2048 * 2048].reshape(-1, 2048)
    spectrum = np.abs(np.fft.rfft(frames * np.hanning(2048), axis=1))
    power = (spectrum ** 2).mean(axis=0)
    frequencies = np.fft.rfftfreq(2048, 1 / sample_rate)
    total = max(float(power.sum()), 1e-12)
    centroid = float(np.dot(power, frequencies) / total)
    bass = float(power[frequencies < 250].sum() / total)
    treble = float(power[frequencies > 3000].sum() / total)
    normalized = spectrum / np.maximum(spectrum.sum(axis=1, keepdims=True), 1e-12)
    flux = float(np.maximum(np.diff(normalized, axis=0), 0).sum(axis=1).mean()) if len(frames) > 1 else 0.0
    return dict(centroid=centroid, bass=bass, treble=treble, flux=flux,
                rms=rms, crest=peak / max(rms, 1e-12))


def sound_color(features):
    """Spread musical timbres around the color wheel using fixed, smooth scales."""
    import math
    # Expand differences in the range occupied by music, with smooth tails for
    # unusually dark/bright recordings. No album-relative ranks or random seed:
    # similar spectra stay close and a track keeps its color in any order.
    tone = 0.5 + 0.5 * math.tanh(math.log2(max(features["centroid"], 20) / 650) / 1.4)
    motion = 0.5 + 0.5 * math.tanh((features["flux"] - 0.32) / 0.10)
    air = features["treble"] / (features["treble"] + 0.06)
    hue = (0.10 + 0.80 * tone + 0.18 * (motion - 0.5)
           + 0.10 * (air - 0.5) - 0.08 * (features["bass"] - 0.5)) % 1
    saturation = min(0.95, 0.58 + 0.22 * features["bass"] + 0.14 * motion)
    # Logarithmic loudness distinguishes quiet tracks without making their
    # backgrounds nearly black. The 0.47 ceiling keeps white text legible.
    loudness = min(1, math.log1p(features["rms"] * 100) / math.log(21))
    dynamics = min(1, math.log1p(features["crest"]) / math.log(33))
    value = 0.34 + 0.10 * loudness + 0.03 * dynamics
    return "0x" + "".join(f"{round(v * 255):02x}" for v in colorsys.hsv_to_rgb(hue, saturation, value))


def analyze(engine, source, start, duration, work):
    # Bounded memory and analysis time, independent of the length of the album.
    import numpy as np
    excerpts = []
    length = min(10, duration) if duration > 30 else duration
    offsets = [fraction * (duration - length) for fraction in (0.1, 0.5, 0.9)] if duration > 30 else [0]
    for offset in offsets:
        engine.run([engine.ffmpeg, "-v", "error", "-y", "-ss", str(start + offset), "-i", str(source),
                    "-t", str(length), "-map", "0:a:0", "-ac", "1", "-ar", "22050",
                    "-c:a", "pcm_s16le", "analysis.wav"], cwd=work)
        with wave.open(str(work / "analysis.wav")) as audio:
            excerpts.append(np.frombuffer(audio.readframes(audio.getnframes()), dtype="<i2").astype(float) / 32768)
    return sound_features(np.concatenate(excerpts))

"""Conversion engine shared by the GUI and CLI."""
import colorsys
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import wave
from dataclasses import dataclass
from pathlib import Path

from .artwork import LAYOUTS, prepare_artwork
from .cue import parse_cue, write_chapters
from .runtime import executable, font_path, process_options

SUPPORTED_EXTS = (".mkv", ".aob", ".wav", ".dts", ".mlp", ".mka", ".ts", ".flac", ".ac3", ".m4a", ".truehd",
                  ".dsf")


class Cancelled(RuntimeError):
    pass


def default_output(source, directory=None):
    source = Path(source).expanduser()
    return (Path(directory).expanduser() if directory is not None else source.parent) / source.with_suffix(".mkv").name


class EncodingProgress:
    """Tail FFmpeg's progress file without blocking pipes or platform-specific I/O."""
    def __init__(self, path, duration, log, on_progress=None):
        self.path, self.duration, self.log = Path(path), duration, log
        self.on_progress = on_progress
        self.next_log = 0.0
        self.offset, self.pending, self.values = 0, b"", {}
        self.seconds, self.speed = 0.0, ""

    @staticmethod
    def timestamp(seconds):
        seconds = max(0, int(seconds))
        return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"

    def report(self, complete=False):
        percent = min(99.9, 100 * self.seconds / self.duration) if self.duration > 0 else None
        if self.on_progress is not None:
            self.on_progress(100.0 if complete else percent)
            now = time.monotonic()
            if not complete and now < self.next_log:
                return
            self.next_log = now + 1
        if self.duration > 0:
            status = "100.0%" if complete else f"{percent:.1f}%"
        else:
            status = "завершено" if complete else ""
        timing = self.timestamp(self.seconds)
        if self.duration > 0:
            timing += " / " + self.timestamp(self.duration)
        parts = [part for part in (status, timing, f"скорость {self.speed}" if self.speed else "") if part]
        self.log("Кодирование: " + " · ".join(parts))

    def poll(self):
        try:
            with self.path.open("rb") as stream:
                stream.seek(self.offset)
                chunk = stream.read()
                self.offset = stream.tell()
        except FileNotFoundError:
            return
        lines = (self.pending + chunk).split(b"\n")
        self.pending = lines.pop()
        for line in lines:
            key, separator, value = line.decode("ascii", errors="replace").strip().partition("=")
            if not separator:
                continue
            self.values[key] = value
            if key != "progress":
                continue
            try:
                # Despite its name, FFmpeg's legacy out_time_ms is also in microseconds.
                micros = int(self.values.get("out_time_us", self.values.get("out_time_ms", "0")))
                self.seconds = max(self.seconds, micros / 1_000_000)
            except ValueError:  # N/A before the first encoded frame.
                pass
            speed = self.values.get("speed", "").strip()
            if speed and speed != "N/A":
                self.speed = speed
            if value == "continue" or (value == "end" and self.on_progress is not None):
                self.report()
            self.values.clear()

    def complete(self):
        if self.duration > 0:
            self.seconds = self.duration
        self.report(complete=True)


def detect_bit_depth(stream):
    """Choose the PCM depth from the input format when the user selects Auto."""
    if audio_codec_name(stream.get("codec_name", "")) == "DSD":
        return 24
    for key in ("bits_per_raw_sample", "bits_per_sample"):
        value = int(stream.get(key) or 0)
        if value > 0:
            return value
    return 24 if stream.get("codec_name") in ("mlp", "truehd", "flac", "dts") else 16


def normalized_channel_map(layout, channels, codec, max_channels=6):
    """Return an explicit speaker map, preserving signals and padding with silence."""
    if max_channels not in (6, 8):
        raise ValueError("Максимум каналов должен быть 6 (5.1) или 8 (7.1)")
    if not layout and channels in (1, 2):
        return channels, layout, ""
    if (layout, channels) in (("mono", 1), ("stereo", 2), ("5.1", 6),
                              ("5.1(side)", 6)) or (layout == "7.1" and channels == 8 and max_channels == 8):
        return channels, layout, ""
    # A missing speaker map cannot safely be inferred from the channel count.
    layouts = {
        "2.1": "FL FR LFE", "3.0": "FL FR FC", "3.0(back)": "FL FR BC",
        "3.1": "FL FR FC LFE", "4.0": "FL FR FC BC", "4.1": "FL FR FC LFE BC",
        "quad": "FL FR BL BR", "quad(side)": "FL FR SL SR",
        "5.0": "FL FR FC BL BR", "5.0(side)": "FL FR FC SL SR",
        "6.0": "FL FR FC BC SL SR", "hexagonal": "FL FR FC BL BR BC",
        "6.1": "FL FR FC LFE BC SL SR", "6.1(back)": "FL FR FC LFE BL BR BC",
        "7.0": "FL FR FC BL BR SL SR",
        "7.1": "FL FR FC LFE BL BR SL SR",
    }
    speakers = layouts.get(layout, "").split()
    if not speakers or len(speakers) != channels:
        raise ValueError(f"Нельзя безопасно назначить каналы для раскладки {layout or 'неизвестно'} "
                         f"({channels} ch). Отключите нормализацию каналов, чтобы сохранить исходник.")
    surround = set(speakers) & {"BL", "BR", "SL", "SR"}
    target = "7.1" if max_channels == 8 and (channels > 6 or ("BC" in speakers and surround)) else "5.1"
    if target == "5.1" and codec == "truehd":
        target = "5.1(side)"
    outputs = ("FL FR FC LFE BL BR SL SR" if target == "7.1" else
               "FL FR FC LFE SL SR" if target == "5.1(side)" else "FL FR FC LFE BL BR").split()
    assignments = {speaker: speaker for speaker in speakers if speaker in outputs}
    if target != "7.1":
        for rear, side in (("BL", "SL"), ("BR", "SR")):
            destination = side if target == "5.1(side)" else rear
            terms = [speaker for speaker in (rear, side) if speaker in speakers]
            if "BC" in speakers:
                terms.append("0.7071067811865476*BC")
            if terms:
                # '<' normalizes the sum of gains, providing headroom for correlated peaks.
                assignments[destination] = ("<" if len(terms) > 1 else "") + "+".join(terms)
    elif "BC" in speakers:
        if target == "7.1" and "BL" in speakers:
            assignments.update(SL="BL", SR="BR")
        left, right = ("SL", "SR") if target == "5.1(side)" else ("BL", "BR")
        assignments.update({left: "0.7071067811865476*BC", right: "0.7071067811865476*BC"})
    # Refer to a real input channel with a zero coefficient for silent outputs.
    equations = []
    for speaker in outputs:
        expression = assignments.get(speaker, "0*FL")
        equations.append(speaker + (expression if expression.startswith("<") else "=" + expression))
    pan = "pan=" + target + "|" + "|".join(equations)
    return len(outputs), target, pan


def audio_codec_name(codec):
    if codec.startswith("pcm_"):
        return "LPCM"
    if codec.startswith("dsd_"):
        return "DSD"
    return {"lpcm": "LPCM", "ac3": "AC3", "truehd": "TrueHD"}.get(codec, codec.upper())


def audio_format(codec, rate, channels, depth=None, layout=None):
    name = audio_codec_name(codec)
    if name == "DSD":
        # FFmpeg reports the rate of packed bytes, eight DSD samples each.
        return f"DSD · 1 bit · {rate * 8 / 1_000_000:g} MHz · {layout or f'{channels} ch'}"
    parts = [name]
    if depth and (name in ("LPCM", "FLAC", "TrueHD", "MLP")):
        parts.append(f"{depth} bit")
    parts.extend((f"{rate / 1000:g} kHz", layout or f"{channels} ch"))
    return " · ".join(parts)


def playback_timer(duration, start=0):
    """Drawtext expansion for the elapsed and total time of an album or track."""
    # Allow for floating-point subtraction at whole seconds after a CUE boundary.
    seconds = max(0, int(round(duration, 9)))
    clock = f"max(0,t-{start}+1e-9)" if start else "t"
    if seconds >= 3600:
        expressions = (f"trunc({clock}/3600)", f"mod(trunc({clock}/60),60)", f"mod(trunc({clock}),60)")
        total = f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"
    else:
        expressions = (f"trunc({clock}/60)", f"mod(trunc({clock}),60)")
        total = f"{seconds // 60:02d}:{seconds % 60:02d}"
    elapsed = ":".join("%{eif:" + expression + ":d:2}" for expression in expressions)
    return elapsed + " / " + total


def fit_text(text, font, size, width, lines=2):
    """Measure the actual TTF glyphs; keep all text within at most two lines."""
    from PIL import ImageFont
    text = " ".join(text.split())
    for current in range(size, 0, -1):
        face = ImageFont.truetype(str(font), current)
        if face.getlength(text) <= width:
            return text, current
        if lines == 1:
            continue
        breaks = [i for i, char in enumerate(text) if char == " "]
        # Unbroken titles (catalogue numbers, CJK, etc.) can wrap between glyphs.
        if not breaks:
            breaks = range(1, len(text))
        if breaks:
            split = min(breaks, key=lambda i: max(face.getlength(text[:i].rstrip()),
                                                 face.getlength(text[i:].lstrip())))
            first, second = text[:split].rstrip(), text[split:].lstrip()
            if max(face.getlength(first), face.getlength(second)) <= width:
                return first + "\n" + second, current
    raise ValueError("Название слишком длинное для выбранного разрешения")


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


@dataclass(frozen=True)
class Options:
    video: str = "none"
    codec: str = "lpcm"
    bit_depth: str = "Auto"
    sample_rate: str = "Auto"
    cue: str = ""
    album: str = ""
    title: str = "Full Album"
    resolution: str = "1280x720"
    bitrate: str = "448k"
    fps: int = 10
    crf: int = 23
    preset: str = "ultrafast"
    flac_level: int = 8
    overwrite: bool = False
    normalize_channels: bool = True
    max_channels: int = 6
    copy_ac3: bool = True
    layout: str = "color"
    image: str = ""
    video_file: str = ""
    video_track: int = 1
    mix_video_color: bool = False
    convert_48k: bool = True


class Converter:
    def __init__(self, ffmpeg=None, ffprobe=None, font=None, log=print, stop_event=None, on_progress=None):
        self.ffmpeg = executable("ffmpeg", ffmpeg)
        self.ffprobe = executable("ffprobe", ffprobe)
        self.font = font
        self.log = log
        self.on_progress = on_progress
        self.stop_event = stop_event if stop_event is not None else threading.Event()
        self._file_filters = None
        self._video_encoders = None

    def run(self, command, cwd=None, capture=False, progress=None):
        if self.stop_event.is_set():
            raise Cancelled("Остановлено пользователем")
        with tempfile.TemporaryFile() as errors, tempfile.TemporaryFile() as output:
            process = subprocess.Popen(command, cwd=cwd, stdin=subprocess.DEVNULL,
                                       stdout=output if capture else subprocess.DEVNULL,
                                       stderr=errors, **process_options())
            try:
                while process.poll() is None:
                    if self.stop_event.wait(0.1):
                        raise Cancelled("Остановлено пользователем")
                    if progress is not None:
                        progress.poll()
                if self.stop_event.is_set():
                    raise Cancelled("Остановлено пользователем")
                if process.returncode:
                    errors.seek(0, os.SEEK_END)
                    errors.seek(max(0, errors.tell() - 4000))
                    raise RuntimeError(errors.read().decode("utf-8", errors="replace"))
                if progress is not None:
                    progress.poll()
                if capture:
                    output.seek(0)
                    return output.read().decode("utf-8")
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()

    def probe(self, path):
        return json.loads(self.run([self.ffprobe, "-v", "error", "-of", "json",
                                    "-show_streams", "-show_format", str(path)], capture=True))

    def file_filters_supported(self):
        if self._file_filters is None:
            version = self.run([self.ffmpeg, "-version"], capture=True)
            match = re.search(r"ffmpeg version (?:n)?(\d+)\.", version)
            # File-valued options were introduced in FFmpeg 7. Unknown builds
            # can always accept the filtergraph directly (no shell involved).
            self._file_filters = bool(match and int(match[1]) >= 7)
        return self._file_filters

    def video_filter(self, work):
        if self.file_filters_supported():
            return ["-/filter:v", "visual.txt"]
        return ["-filter:v", (work / "visual.txt").read_text(encoding="utf-8")]

    def filter_complex(self, work):
        if self.file_filters_supported():
            return ["-/filter_complex", "visual.txt"]
        return ["-filter_complex", (work / "visual.txt").read_text(encoding="utf-8")]

    def visual_encoding(self, options):
        if self._video_encoders is None:
            listing = self.run([self.ffmpeg, "-hide_banner", "-encoders"], capture=True)
            self._video_encoders = set(re.findall(r"^\s*V\S{5}\s+(\S+)", listing, re.MULTILINE))
        if "libx264" not in self._video_encoders:
            raise ValueError("В установленной сборке FFmpeg нет кодировщика libx264. "
                             "Установите сборку FFmpeg с поддержкой libx264.")
        self.log(f"Видео: H.264 — x264 {options.preset}, stillimage, CRF {options.crf}")
        return ["-c:v", "libx264", "-preset", options.preset, "-tune", "stillimage", "-crf", str(options.crf)]

    def analyze(self, source, start, duration, work):
        # Bounded memory and analysis time, independent of the length of the album.
        import numpy as np
        excerpts = []
        length = min(10, duration) if duration > 30 else duration
        offsets = [fraction * (duration - length) for fraction in (0.1, 0.5, 0.9)] if duration > 30 else [0]
        for offset in offsets:
            self.run([self.ffmpeg, "-v", "error", "-y", "-ss", str(start + offset), "-i", str(source),
                      "-t", str(length), "-map", "0:a:0", "-ac", "1", "-ar", "22050",
                      "-c:a", "pcm_s16le", "analysis.wav"], cwd=work)
            with wave.open(str(work / "analysis.wav")) as audio:
                excerpts.append(np.frombuffer(audio.readframes(audio.getnframes()), dtype="<i2").astype(float) / 32768)
        return sound_features(np.concatenate(excerpts))

    def visualization(self, source, tracks, duration, options, work, format_label=""):
        shutil.copyfile(font_path(self.font), work / "font.ttf")
        width, height = map(int, options.resolution.split("x"))
        if options.layout == "video":
            layout = "video"
            side = False
            if options.video_file:
                self.log(f"Видео на фоне: {Path(options.video_file).name}, дорожка {options.video_track}")
            else:
                self.log(f"Видео на фоне: дорожка {options.video_track} исходного файла")
        else:
            layout = prepare_artwork(source, options.layout, options.image, (width, height), work, self.log)
            side = layout == "left"
        x = "w*0.47" if side else "(w-text_w)/2"
        align = "L" if side else "C"
        album_y, track_y, cue_y, timer_y, format_y = (
            (0.21, 0.44, 0.585, 0.655, 0.78) if side else (0.25, 0.5, 0.65, 0.72, 0.85)
        )
        scale = min(width / 1280, height / 720)
        available = max(1, int(width * (0.48 if side else 0.9)))
        album, album_size = fit_text(options.album or source.stem, work / "font.ttf",
                                     max(1, round(48 * scale)), available, lines=1)
        (work / "album.txt").write_text(album, encoding="utf-8")
        boxes, texts = [], []
        self.log("Вычисление цветов треков")
        if self.on_progress is not None:
            self.on_progress(0.0)
        for i, track in enumerate(tracks):
            end = tracks[i + 1]["start"] if i + 1 < len(tracks) else duration
            self.log(f"Анализ трека {track['num']}: {track['title']}")
            features = self.analyze(source, track["start"], end - track["start"], work)
            color = sound_color(features)
            start = 0 if i == 0 else track["start"]
            enable = f"gte(t,{start})*lt(t,{end})"
            boxes.append(f"drawbox=color={color}:t=fill:enable='{enable}'")
            if self.on_progress is not None:
                self.on_progress(100.0 * (i + 1) / len(tracks))
        texts.append("drawtext=fontfile=font.ttf:textfile=album.txt:expansion=none:"
                     f"fontcolor=white:fontsize={album_size}:x={x}:y=h*{album_y}")
        timer_style = f"expansion=normal:fontcolor=white:fontsize={max(1, round(30 * scale))}:x={x}"
        for i, track in enumerate(tracks):
            start = 0 if i == 0 else track["start"]
            end = tracks[i + 1]["start"] if i + 1 < len(tracks) else duration
            enable = f"gte(t,{start})*lt(t,{end})"
            title = f"{track['num']:02d}. {track['title']}" if len(tracks) > 1 else track["title"]
            title, size = fit_text(title, work / "font.ttf", max(1, round(36 * scale)), available)
            # FFmpeg drawtext can treat Windows CRLF as two separate line breaks.
            (work / f"track{i}.txt").write_text(title, encoding="utf-8", newline="\n")
            texts.append(f"drawtext=fontfile=font.ttf:textfile=track{i}.txt:expansion=none:"
                         f"fontcolor=white:fontsize={size}:text_align={align}:line_spacing={max(1, round(size * 0.1))}:"
                         f"x={x}:y=h*{track_y}-text_h/2:enable='{enable}'")
            if options.cue:
                timer = playback_timer(end - track["start"], track["start"])
                (work / f"timer{i}.txt").write_text(timer, encoding="utf-8")
                texts.append(f"drawtext=fontfile=font.ttf:textfile=timer{i}.txt:{timer_style}:"
                             f"y=h*{cue_y}:enable='{enable}'")
        (work / "timer.txt").write_text(playback_timer(duration), encoding="utf-8")
        texts.append(f"drawtext=fontfile=font.ttf:textfile=timer.txt:{timer_style}:y=h*{timer_y}")
        label, label_size = fit_text(format_label, work / "font.ttf", max(1, round(24 * scale)), available, lines=1)
        (work / "format.txt").write_text(label, encoding="utf-8")
        texts.append("drawtext=fontfile=font.ttf:textfile=format.txt:expansion=none:"
                     f"fontcolor=white:fontsize={label_size}:x={x}:y=h*{format_y}")
        if layout == "color":
            graph = ",".join(boxes + texts)
        elif layout == "video":
            # The second copy of the source is looped and trimmed to the audio duration.
            video_source = (f"[2:v:{options.video_track - 1}]"
                            f"scale={width}:{height}:force_original_aspect_ratio=increase,"
                            f"crop={width}:{height},fps={options.fps},setsar=1,")
            if options.mix_video_color:
                graph = ("[1:v]" + ",".join(boxes) + "[base];" + video_source +
                         "format=yuva420p,colorchannelmixer=aa=0.47,"
                         f"trim=duration={duration},setpts=PTS-STARTPTS[bg];"
                         "[base][bg]overlay=shortest=1[comp];[comp]" + ",".join(texts) + "[v]")
            else:
                graph = (video_source + "format=yuv420p,"
                         f"trim=duration={duration},setpts=PTS-STARTPTS[comp];"
                         "[comp]" + ",".join(texts) + "[v]")
        else:
            position = "x=W*0.235-w/2:y=(H-h)/2" if side else "x=0:y=0"
            graph = (",".join(boxes) + "[base];movie=artwork.png,format=yuva420p[art];"
                     f"[base][art]overlay={position}:repeatlast=1," + ",".join(texts))
        (work / "visual.txt").write_text(graph, encoding="utf-8")

    def convert(self, source, destination, options=None):
        options = options or Options()
        source, destination = Path(source).expanduser().resolve(), Path(destination).expanduser().resolve()
        if not source.is_file():
            raise ValueError(f"Входной файл не найден: {source}")
        if source == destination or (destination.exists() and os.path.samefile(source, destination)):
            raise ValueError("Входной и выходной файлы совпадают. Выберите другую папку для результата MKV.")
        if destination.suffix.lower() != ".mkv":
            raise ValueError("Выходной файл должен иметь расширение .mkv")
        if destination.exists() and not options.overwrite:
            raise FileExistsError(f"Файл уже существует: {destination}")
        if options.video not in ("none", "copy", "visual"):
            raise ValueError("Неизвестный режим видео")
        if isinstance(options.video_track, bool) or not isinstance(options.video_track, int) or options.video_track < 1:
            raise ValueError("Номер видеодорожки должен быть положительным целым числом")
        if options.layout not in LAYOUTS:
            raise ValueError("Неизвестный режим оформления")
        if options.video_file and not (options.video == "visual" and options.layout == "video"):
            raise ValueError("Отдельный видеофайл используется только в режиме «Видео на фоне»")
        video_file = None
        if options.video_file:
            video_file = Path(options.video_file).expanduser().resolve()
            if not video_file.is_file():
                raise ValueError(f"Видеофайл не найден: {video_file}")
            if destination == video_file or (destination.exists() and os.path.samefile(destination, video_file)):
                raise ValueError("Видеофайл и выходной файл совпадают. Выберите другое имя результата MKV.")
        if options.codec not in ("lpcm", "flac", "ac3", "truehd"):
            raise ValueError("Неизвестный аудиокодек")
        if options.bit_depth not in ("Auto", "16", "24", "32"):
            raise ValueError("Битность должна быть Auto, 16, 24 или 32")
        if not re.fullmatch(r"[1-9]\d{1,4}x[1-9]\d{1,4}", options.resolution):
            raise ValueError("Некорректное разрешение")
        if options.video == "visual" and any(int(n) % 2 for n in options.resolution.split("x")):
            raise ValueError("Ширина и высота должны быть чётными")
        if not 1 <= options.fps <= 120 or not 0 <= options.crf <= 51 or not 0 <= options.flac_level <= 12:
            raise ValueError("Проверьте FPS (1–120), CRF (0–51) и уровень FLAC (0–12)")
        video_arguments = self.visual_encoding(options) if options.video == "visual" else []
        self.log(f"Анализ: {source.name}")
        data = self.probe(source)
        audio = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), None)
        if audio is None:
            raise ValueError("Нет аудиопотоков")
        video_streams = [s for s in data.get("streams", []) if s.get("codec_type") == "video"]
        if options.video == "visual" and options.layout == "video":
            if video_file is not None:
                background_data = self.probe(video_file)
                video_streams = [s for s in background_data.get("streams", [])
                                 if s.get("codec_type") == "video"]
                if options.video_track > len(video_streams):
                    if not video_streams:
                        raise ValueError("В выбранном видеофайле нет видеодорожек")
                    raise ValueError(f"Видеодорожка {options.video_track} не найдена: в видеофайле видео "
                                     f"{len(video_streams)}")
            elif options.video_track > len(video_streams):
                if not video_streams:
                    raise ValueError("В исходном файле нет видеодорожки для фона")
                raise ValueError(f"Видеодорожка {options.video_track} не найдена: в файле видео "
                                 f"{len(video_streams)}")
        elif options.video == "copy" and options.video_track > len(video_streams):
            # Preserve the existing audio-only behavior when copying from a file without video.
            if not (not video_streams and options.video_track == 1):
                raise ValueError(f"Видеодорожка {options.video_track} не найдена: в файле видео "
                                 f"{len(video_streams)}")
        source_codec = audio.get("codec_name", "unknown")
        copy_audio = options.copy_ac3 and source_codec == "ac3"
        depth = detect_bit_depth(audio) if options.bit_depth == "Auto" else int(options.bit_depth)
        source_rate = int(audio.get("sample_rate") or 48000)
        if copy_audio:
            rate = source_rate
        elif options.sample_rate != "Auto":
            rate = int(options.sample_rate)
        elif audio_codec_name(source_codec) == "DSD":
            rate = 48000 if options.codec in ("ac3", "truehd") else 88200
        else:
            rate = source_rate
        if not copy_audio and options.codec == "lpcm" and options.convert_48k and rate > 48000:
            rate = 48000
        if rate <= 0:
            raise ValueError("Частота должна быть положительной")
        channels = int(audio.get("channels", 2))
        layout = audio.get("channel_layout")
        self.log("Исходный звук: " + audio_format(source_codec, source_rate, channels, detect_bit_depth(audio), layout))
        channel_filter = ""
        if copy_audio:
            self.log("AC3: прямое копирование без перекодирования; частота, битрейт и каналы сохраняются.")
        elif options.normalize_channels:
            channels, layout, channel_filter = normalized_channel_map(layout, channels, options.codec,
                                                                      options.max_channels)
        if channel_filter:
            self.log("Назначение каналов: " + channel_filter)
        format_label = audio_format("ac3" if copy_audio else options.codec, rate, channels,
                                    depth if options.codec == "lpcm" else None, layout)
        self.log("Выходной звук: " + format_label)
        codec = "copy" if copy_audio else options.codec
        if codec == "lpcm":
            codec = "pcm_s32le" if depth >= 32 else "pcm_s24le" if depth >= 24 else "pcm_s16le"
        if codec in ("ac3", "truehd") and channels > 6:
            raise ValueError(f"{codec}: поддерживается максимум 6 каналов. Для сохранения 7.1 выберите LPCM или FLAC.")
        if codec == "ac3" and rate not in (32000, 44100, 48000):
            raise ValueError("Для AC3 выберите частоту 32000, 44100 или 48000")
        if codec == "truehd" and rate not in (44100, 48000):
            raise ValueError("Для TrueHD выберите частоту 44100 или 48000")
        tracks = parse_cue(options.cue) if options.cue else []
        duration = float(data.get("format", {}).get("duration") or audio.get("duration") or 0)
        if (tracks or options.video == "visual") and duration <= 0:
            raise ValueError("Не удалось определить длительность аудио")
        destination.parent.mkdir(parents=True, exist_ok=True)
        # Stage beside the destination: failure/cancellation never destroys an existing file.
        with tempfile.TemporaryDirectory(prefix="dtstomkv-", dir=destination.parent) as directory:
            work = Path(directory)
            stats_period = "0.2" if self.on_progress is not None else "1"
            command = [self.ffmpeg, "-v", "error", "-nostdin", "-nostats", "-y",
                       "-stats_period", stats_period, "-progress", "progress.txt", "-i", str(source)]
            metadata_index = 1
            if options.video == "visual":
                visual_tracks = tracks or [{"num": 1, "title": options.title, "start": 0.0}]
                if tracks and tracks[-1]["start"] >= duration:
                    raise ValueError("CUE выходит за длительность аудио")
                visual_label = audio_codec_name(source_codec) + " -> " + format_label
                self.visualization(source, visual_tracks, duration, options, work, visual_label)
                # Limit only generated video: an estimated duration must not cut copied audio packets.
                command += ["-f", "lavfi", "-i",
                            f"color=c=black:s={options.resolution}:r={options.fps}:d={duration}"]
                metadata_index = 2
                if options.layout == "video":
                    command += ["-stream_loop", "-1", "-i",
                                str(video_file) if video_file is not None else str(source)]
                    metadata_index = 3
            if tracks:
                write_chapters(work / "chapters.txt", tracks, duration)
                command += ["-f", "ffmetadata", "-i", "chapters.txt"]
            command += ["-map", "0:a:0", "-map_metadata", "0"]
            if tracks:
                command += ["-map_chapters", str(metadata_index)]
            else:
                command += ["-map_chapters", "0"]
            if options.video == "copy":
                if video_streams:
                    command += ["-map", f"0:v:{options.video_track - 1}", "-c:v", "copy"]
                else:
                    command += ["-map", "0:v:0?", "-c:v", "copy"]
            elif options.video == "visual":
                if options.layout == "video":
                    command += ["-map", "[v]", *self.filter_complex(work), *video_arguments,
                                "-pix_fmt", "yuv420p"]
                else:
                    command += ["-map", "1:v:0", *self.video_filter(work), *video_arguments,
                                "-pix_fmt", "yuv420p"]
            command += ["-c:a", codec]
            if not copy_audio:
                command += ["-ar", str(rate), "-ac", str(channels)]
            if channel_filter:
                command += ["-filter:a", channel_filter]
                command += ["-channel_layout:a", layout]
            if codec == "flac":
                command += ["-compression_level", str(options.flac_level)]
            elif codec == "ac3":
                command += ["-b:a", options.bitrate]
            elif codec == "truehd":
                command += ["-strict", "experimental"]
            command += ["result.mkv"]
            self.log("Конвертация...")
            self.log("Генерация MKV")
            progress = EncodingProgress(work / "progress.txt", duration, self.log, self.on_progress)
            progress.report()
            self.run(command, cwd=work, progress=progress)
            if self.stop_event.is_set():
                raise Cancelled("Остановлено пользователем")
            if options.overwrite:
                os.replace(work / "result.mkv", destination)
            else:
                # Exclusive creation prevents overwriting a file created during conversion.
                try:
                    os.link(work / "result.mkv", destination)
                except FileExistsError:
                    raise
                except OSError:
                    # FAT/exFAT and some network shares do not support hard links.
                    with destination.open("xb") as target:
                        try:
                            with (work / "result.mkv").open("rb") as result:
                                while chunk := result.read(1024 * 1024):
                                    if self.stop_event.is_set():
                                        raise Cancelled("Остановлено пользователем")
                                    target.write(chunk)
                        except BaseException:
                            target.close()
                            destination.unlink()
                            raise
        progress.complete()
        self.log(f"Сохранено: {destination}")
        return destination

"""Conversion engine shared by the GUI and CLI."""
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

from .artwork import LAYOUTS
from .audio import audio_duration, audio_encoding
from .cue import parse_cue, write_chapters
from .ffmpeg import Cancelled, EncodingProgress, FFmpeg
from .video import AV1_PRESET, av1_encoding, video_arguments
from .visualization import visualization

SUPPORTED_EXTS = (".mkv", ".aob", ".wav", ".dts", ".mlp", ".mka", ".ts", ".flac", ".ac3", ".m4a", ".truehd",
                  ".dsf")


def default_output(source, directory=None):
    source = Path(source).expanduser()
    return (Path(directory).expanduser() if directory is not None else source.parent) / source.with_suffix(".mkv").name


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
    crf: int | None = None
    preset: int = AV1_PRESET
    flac_level: int = 8
    overwrite: bool = False
    normalize_channels: bool = True
    max_channels: int = 6
    copy_ac3: bool = True
    layout: str = "color"
    image: str = ""
    video_file: str = ""
    mix_video_color: bool = False
    convert_48k: bool = True

    @property
    def needs_colors(self):
        return self.video == "visual" and (self.layout != "video" or self.mix_video_color)

    def validate(self):
        if self.video not in ("none", "copy", "visual"):
            raise ValueError("Неизвестный режим видео")
        if self.layout not in LAYOUTS:
            raise ValueError("Неизвестный режим оформления")
        if self.video_file and not (self.video == "visual" and self.layout == "video"):
            raise ValueError("Отдельный видеофайл используется только в режиме «Видео на фоне»")
        if self.image and self.layout not in ("left", "background"):
            raise ValueError("Для изображения выберите обложку слева или изображение на фоне")
        if self.layout != "color" and self.video != "visual":
            raise ValueError("Для оформления выберите визуализацию (--video visual)")
        if self.mix_video_color and self.layout != "video":
            raise ValueError("Смешивание видео с цветом доступно только для видео на фоне")
        if self.codec not in ("lpcm", "flac", "ac3", "truehd"):
            raise ValueError("Неизвестный аудиокодек")
        if self.bit_depth not in ("Auto", "16", "24", "32"):
            raise ValueError("Битность должна быть Auto, 16, 24 или 32")
        if not re.fullmatch(r"[1-9]\d{1,4}x[1-9]\d{1,4}", self.resolution):
            raise ValueError("Некорректное разрешение")
        if self.video == "visual" and any(int(n) % 2 for n in self.resolution.split("x")):
            raise ValueError("Ширина и высота должны быть чётными")
        if self.crf is not None and not 0 <= self.crf <= 63:
            raise ValueError("CRF AV1 должен быть от 0 до 63")
        if not 0 <= self.preset <= 12:
            raise ValueError("Preset SVT-AV1 должен быть от 0 до 12")
        if not 1 <= self.fps <= 120 or not 0 <= self.flac_level <= 12:
            raise ValueError("Проверьте FPS (1–120) и уровень FLAC (0–12)")


def save_result(result, destination, overwrite, stop_event):
    if overwrite:
        os.replace(result, destination)
    else:
        # Exclusive creation prevents overwriting a file created during conversion.
        try:
            os.link(result, destination)
        except FileExistsError:
            raise
        except OSError:
            # FAT/exFAT and some network shares do not support hard links.
            with destination.open("xb") as target:
                try:
                    with result.open("rb") as stream:
                        while chunk := stream.read(1024 * 1024):
                            if stop_event.is_set():
                                raise Cancelled("Остановлено пользователем")
                            target.write(chunk)
                except BaseException:
                    target.close()
                    destination.unlink()
                    raise


class Converter(FFmpeg):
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
        options.validate()
        self.log(f"Анализ: {source.name}")
        data = self.probe(source)
        audio = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), None)
        if audio is None:
            raise ValueError("Нет аудиопотоков")
        audio_args, label = audio_encoding(audio, options, self.log)
        duration = audio_duration(audio, data.get("format", {}))
        tracks = parse_cue(options.cue) if options.cue else []
        if (tracks or options.video == "visual") and duration <= 0:
            raise ValueError("Не удалось определить длительность аудио")
        video_input, video_output = video_arguments(self, options, source, destination, data, duration)
        destination.parent.mkdir(parents=True, exist_ok=True)
        # Stage beside the destination: failure/cancellation never destroys an existing file.
        with tempfile.TemporaryDirectory(prefix="dtstomkv-", dir=destination.parent) as directory:
            work = Path(directory)
            stats_period = "0.2" if self.on_progress is not None else "1"
            command = [self.ffmpeg, "-v", "error", "-nostdin", "-nostats", "-y",
                       "-stats_period", stats_period, "-progress", "progress.txt", "-i", str(source)]
            if tracks:
                write_chapters(work / "chapters.txt", tracks, duration)
            if options.video == "visual":
                encoder = self.av1_encoder()
                visual_tracks = tracks or [{"num": 1, "title": options.title, "start": 0.0}]
                layout = visualization(self, source, visual_tracks, duration, options, work, label)
                video_output += av1_encoding(options, layout, self.log, encoder)
                video_output += self.video_filter(work, complex_graph=layout == "video")

            # Visualization always adds one input; copy uses the original input.
            command += video_input
            chapters = 0
            if tracks:
                chapters = 2 if video_input else 1
                command += ["-f", "ffmetadata", "-i", "chapters.txt"]
            command += ["-map", "0:a:0", "-map_metadata", "0", "-map_chapters", str(chapters)]
            command += video_output + audio_args + ["result.mkv"]
            self.log("Конвертация...")
            self.log("Генерация MKV")
            progress = EncodingProgress(work / "progress.txt", duration, self.log, self.on_progress)
            progress.report()
            self.run(command, cwd=work, progress=progress)
            if self.stop_event.is_set():
                raise Cancelled("Остановлено пользователем")
            save_result(work / "result.mkv", destination, options.overwrite, self.stop_event)
        progress.complete()
        self.log(f"Сохранено: {destination}")
        return destination

"""FFmpeg process lifecycle, capabilities and encoding progress."""
import json
import os
import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from .runtime import executable, process_options


class Cancelled(RuntimeError):
    pass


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


class FFmpeg:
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

    def video_filter(self, work, *, complex_graph=False):
        name = "filter_complex" if complex_graph else "filter:v"
        if self.file_filters_supported():
            return ["-/" + name, "visual.txt"]
        return ["-" + name, (work / "visual.txt").read_text(encoding="utf-8")]

    def av1_encoder(self):
        if self._video_encoders is None:
            listing = self.run([self.ffmpeg, "-hide_banner", "-encoders"], capture=True)
            self._video_encoders = set(re.findall(r"^\s*V\S{5}\s+(\S+)", listing, re.MULTILINE))
        for name in ("libsvtav1", "libaom-av1"):
            if name in self._video_encoders:
                return name
        raise ValueError("Для визуализации AV1 установите FFmpeg с кодировщиком libsvtav1 или libaom-av1.")

"""Shared form, validation and worker for the two native Lite interfaces."""
import queue
import sys
import threading
import time
from pathlib import Path

from . import __version__
from .artwork import LAYOUTS
from .core import Cancelled, Converter, Options, default_output
from .jobs import Job, stream_info

TITLE = f"DTStoMKV {__version__} Lite"
CHOICES = {
    "mode": {"simple": "Один файл", "visual": "Главы из CUE", "batch": "Пакетная обработка"},
    "video": {"none": "Без видео", "copy": "Копировать видео", "visual": "Визуализация"},
    "codec": {s: s.upper() for s in ("lpcm", "flac", "ac3", "truehd")},
    "bit_depth": {s: s for s in ("Auto", "16", "24", "32")},
    "sample_rate": {s: s for s in ("Auto", "44100", "48000", "88200", "96000")},
    "layout": LAYOUTS,
    "video_track": {n: str(n) for n in range(1, 17)},
    "bitrate": {s: s for s in ("192k", "384k", "448k", "640k")},
    "max_channels": {6: "5.1", 8: "7.1"},
}
CHECKS = {"use_cue": "Главы CUE", "copy_ac3": "Копировать исходный AC3",
          "mix_video_color": "Смешивать видео с цветом",
          "convert_48k": "Конвертировать в 48 кГц", "normalize_channels": "Назначать каналы",
          "overwrite": "Перезаписывать файлы", "follow": "Автопрокрутка"}
PATHS = ("source", "output", "cue", "image", "video_file")
BUTTONS = {**{"pick_" + k: "Обзор…" for k in PATHS}, "probe": "Сведения",
           "start": "Создать MKV", "stop": "Остановить"}
LABELS = {"mode_label": "Режим", "video_label": "Видео", "source_label": "Исходный файл",
          "output_label": "Выходной MKV", "cue_label": "Файл CUE", "album_label": "Альбом",
          "title_label": "Трек", "layout_label": "Оформление", "image_label": "Изображение",
          "video_file_label": "Видеофайл", "video_track_label": "Видеотрек",
          "resolution_label": "Разрешение", "codec_label": "Аудиокодек", "depth_label": "Битность LPCM",
          "rate_label": "Частота, Гц", "bitrate_label": "Битрейт AC3", "channels_label": "Макс. каналов",
          "batch_hint": "Одноимённые CUE добавляются автоматически. Пустая папка вывода — рядом с исходниками.",
          "status": "Готов к работе", "percent": "0%", "log_label": "Журнал"}
FORM = dict(source="", output="", cue="", use_cue=False, album="", title="Full Album",
            video="none", resolution="1280x720", layout="color", image="", video_file="", video_track=1,
            codec="lpcm", bit_depth="Auto", sample_rate="Auto")
DEFAULTS = dict(mode="simple", copy_ac3=True, mix_video_color=False, convert_48k=True,
                normalize_channels=True, overwrite=False, max_channels=6, bitrate="448k", follow=True)


class Controller:
    def __init__(self, view):
        self.view = view
        self.forms = {name: FORM.copy() for name in CHOICES["mode"]}
        self.forms["visual"].update(video="visual", use_cue=True)
        self.values = {**FORM, **DEFAULTS}
        self.events = queue.Queue()
        self.stop_event = threading.Event()
        self.running = self.closing = False
        self.hold_until = 0

    @property
    def batch(self):
        return self.values["mode"] == "batch"

    def rows(self):
        """Positive widths are logical pixels; negative widths share the remaining space."""
        v = self.values
        yield ("mode_label", 119), ("mode", -1), ("video_label", 60), ("video", -1)
        for name in ("source", "output"):
            yield (name + "_label", 119), (name, -1), ("pick_" + name, 86)
        if self.batch:
            yield (("batch_hint", -1),)
        else:
            label = "use_cue" if v["mode"] == "simple" else "cue_label"
            yield (label, 119), ("cue", -1), ("pick_cue", 86)
        if v["mode"] == "simple" or (v["video"] == "visual" and v["layout"] in ("left", "background")):
            yield ("image_label", 119), ("image", -1), ("pick_image", 86)
        if v["video"] == "visual":
            if not self.batch:
                row = [("album_label", 119), ("album", -1)]
                if not v["use_cue"]:
                    row.extend([("title_label", 45), ("title", -1)])
                yield row
            yield ("layout_label", 119), ("layout", -1), ("resolution_label", 100), ("resolution", 135)
        if v["video"] == "copy":
            yield ("video_track_label", 119), ("video_track", 90)
        elif v["video"] == "visual" and v["layout"] == "video":
            yield ("video_file_label", 119), ("video_file", -1), ("pick_video_file", 86)
            yield ("mix_video_color", -1), ("video_track_label", 119), ("video_track", 90)
        yield (("codec_label", 119), ("codec", -1), ("depth_label", 118), ("bit_depth", -1),
               ("rate_label", 90), ("sample_rate", -1))
        yield ("copy_ac3", -1), ("bitrate_label", 100), ("bitrate", 90), ("channels_label", 110), ("max_channels", 90)
        yield ("convert_48k", 205), ("normalize_channels", -1), ("overwrite", -1), ("follow", 130)
        yield ("status", -1), ("probe", 100), ("stop", 120), ("start", 152)
        yield ("progress", -1), ("percent", 54)
        yield (("log_label", -1),)
        yield (("log", -1),)

    def refresh(self):
        self.view.set("source_label", "Исходная папка" if self.batch else "Исходный файл")
        self.view.set("output_label", "Папка вывода" if self.batch else "Выходной MKV")
        self.view.set("start", "Запустить пакет" if self.batch else "Создать MKV")
        for key in ("pick_cue", "cue"):
            self.view.enable(key, self.values["use_cue"])
        using_image = self.values["video"] == "visual" and self.values["layout"] in ("left", "background")
        video_background = self.values["video"] == "visual" and self.values["layout"] == "video"
        self.view.enable("image", using_image or (not video_background and not self.values["image"].strip()))
        self.view.enable("bit_depth", self.values["codec"] == "lpcm")
        self.view.enable("convert_48k", self.values["codec"] == "lpcm")
        self.view.enable("max_channels", self.values["normalize_channels"])
        self.view.enable("start", not self.running)
        self.view.enable("probe", not self.running and not self.batch)
        self.view.enable("stop", self.running and not self.stop_event.is_set())
        self.view.layout()

    def change(self, name, value):
        # Browsing for the same file again also reactivates a previously disabled cover.
        if name == "image" and self.values["mode"] == "simple" and value.strip():
            if self.values["layout"] in ("color", "video"):
                self.assign("layout", "left")
            if self.values["video"] != "visual":
                self.assign("video", "visual")
        old = self.values[name]
        if old == value:
            return
        if name == "mode":
            self.forms[old] = {key: self.values[key] for key in FORM}
            self.values.update(self.forms[value])
            for key in FORM:
                self.view.set(key, self.values[key])
        self.values[name] = value
        if name == "source" and value.strip() and not self.batch:
            try:
                source = Path(value.strip()).expanduser()
                folder = source.parent
                if old and self.values["output"]:
                    chosen = Path(self.values["output"]).expanduser().parent
                    if chosen != Path(old).expanduser().parent:
                        folder = chosen
                output = str(default_output(source, folder))
            except (ValueError, RuntimeError):
                return  # A path may still be incomplete while typing.
            self.values["output"] = output
            self.view.set("output", output)
        if name in ("mode", "video", "layout", "use_cue", "codec", "normalize_channels"):
            self.refresh()
        if name == "follow" and value:
            self.view.bottom()

    def assign(self, name, value):
        self.view.set(name, value)
        self.change(name, value)

    def snapshot(self):
        v = self.values
        source, output = v["source"].strip(), v["output"].strip()
        if self.batch:
            output = output or source
        if not source or not output:
            raise ValueError("Выберите исходную папку" if self.batch else "Укажите входной и выходной файлы")
        cue = v["cue"].strip() if v["use_cue"] else ""
        if v["use_cue"] and not cue:
            raise ValueError("Выберите файл CUE")
        layout = v["layout"] if v["video"] == "visual" else "color"
        options = Options(video=v["video"], codec=v["codec"], cue=cue, title=v["title"], album=v["album"],
                          sample_rate=v["sample_rate"], bit_depth=v["bit_depth"] if v["codec"] == "lpcm" else "Auto",
                          resolution=v["resolution"].strip() if v["video"] == "visual" else "1280x720",
                          image=v["image"].strip() if layout in ("left", "background") else "", layout=layout,
                          video_file=v["video_file"].strip() if layout == "video" else "",
                          video_track=v["video_track"],
                          mix_video_color=v["mix_video_color"] if layout == "video" else False,
                          bitrate=v["bitrate"], max_channels=v["max_channels"], overwrite=v["overwrite"],
                          copy_ac3=v["copy_ac3"], convert_48k=v["convert_48k"],
                          normalize_channels=v["normalize_channels"])
        return Job(Path(source).expanduser(), Path(output).expanduser(), options, self.batch)

    def click(self, key):
        if key.startswith("pick_"):
            name = key[5:]
            kind = "folder" if self.batch and name in ("source", "output") else name
            path = self.view.browse(kind, self.values[name])
            if path:
                self.assign(name, path)
        elif key == "stop":
            self.stop_event.set()
            self.view.set("status", "Остановка…")
            self.refresh()
        elif not self.running:
            try:
                request = self.values["source"].strip() if key == "probe" else self.snapshot()
                if not request:
                    raise ValueError("Выберите файл")
            except (ValueError, RuntimeError) as exc:
                self.view.error(str(exc))
                return
            self.running = True
            self.stop_event.clear()
            self.view.clear_log()
            self.assign("follow", True)
            if key == "start":
                self.show_progress(0)
            self.view.set("status", "Анализ…")
            self.refresh()
            threading.Thread(target=self._run, args=(request,), daemon=False).start()

    def _run(self, request):
        def log(text):
            self.events.put(("log", text))

        prefix, colors = "", False

        def start_file(index, count):
            nonlocal prefix, colors
            prefix = f"{index}/{count} · " if request.batch else ""
            colors = request.options.video == "visual"

        def progress(percent):
            nonlocal colors
            phase = "Цвета треков" if colors else "Генерация MKV"
            self.events.put(("progress", (prefix + phase, percent)))
            if percent == 100:
                colors = False

        result = "Ошибка"
        try:
            engine = Converter(log=log, stop_event=self.stop_event, on_progress=progress)
            if isinstance(request, str):
                self.events.put(("info", (request, stream_info(engine.probe(request)))))
                result = "Анализ завершён"
            else:
                count, errors = request.run(engine, start_file)
                result = "Готово" if count else "Нет подходящих файлов"
                if errors:
                    result = f"Обработано: {count} · Ошибок: {errors}"
        except Cancelled:
            result = "Остановлено"
            log("Обработка остановлена пользователем.")
        except Exception as exc:
            log(f"Ошибка: {exc}")
            self.events.put(("error", str(exc)))
        finally:
            self.events.put(("done", result))

    def show_progress(self, percent):
        self.view.set("progress", int((percent or 0) * 10))
        self.view.set("percent", "—" if percent is None else f"{int(percent)}%")

    def pump(self):
        if not self.closing and time.monotonic() < self.hold_until:
            return
        while True:
            try:
                kind, value = self.events.get_nowait()
            except queue.Empty:
                return
            if kind == "done":
                self.running = False
                self.view.set("status", value)
                if self.closing:
                    self.view.destroy()
                else:
                    self.refresh()
                return
            if self.closing:
                continue
            if kind == "progress":
                phase, percent = value
                if not self.stop_event.is_set():
                    self.view.set("status", phase)
                self.show_progress(percent)
                if percent == 100:
                    self.hold_until = time.monotonic() + 0.32
                    return
            elif kind == "log":
                self.view.append(value)
            elif kind == "info":
                source, text = value
                if source == self.values["source"].strip():
                    self.view.append(text)
            elif kind == "error":
                self.view.error(value)
                return

    def close(self):
        if self.running:
            self.closing = True
            self.click("stop")
        else:
            self.view.destroy()


def main():
    if sys.platform == "win32":
        from .win32_gui import Window
    else:
        from .tk_gui import Window
    Window().run()

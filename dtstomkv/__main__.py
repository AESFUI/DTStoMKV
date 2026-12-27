"""python -m dtstomkv [gui|convert]."""
import argparse
import sys
import threading
from pathlib import Path

from . import __version__
from .artwork import LAYOUTS
from .core import Cancelled, Converter, Options, default_output
from .runtime import configure_cli_output


def main(argv=None):
    configure_cli_output()
    parser = argparse.ArgumentParser(description="Audio → MKV (Linux / Windows)")
    parser.add_argument("--version", "-V", action="version", version=f"DTStoMKV {__version__}")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("gui", help="Открыть графический интерфейс")
    convert = commands.add_parser("convert", help="Конвертировать один файл")
    convert.add_argument("source")
    convert.add_argument("destination", nargs="?", help="Выходной файл или папка; по умолчанию <имя входного файла>.mkv")
    convert.add_argument("--video", choices=("none", "copy", "visual"), default="none")
    convert.add_argument("--codec", choices=("lpcm", "flac", "ac3", "truehd"), default="lpcm")
    convert.add_argument("--copy-ac3", action=argparse.BooleanOptionalAction, default=True,
                         help="Копировать исходный AC3 без перекодирования (по умолчанию); "
                              "для остальных источников используется --codec")
    convert.add_argument("--bit-depth", choices=("Auto", "16", "24", "32"), default="Auto")
    convert.add_argument("--sample-rate", default="Auto")
    convert.add_argument("--convert-48k", action=argparse.BooleanOptionalAction, default=True,
                         help="Понижать частоту выходного LPCM выше 48 кГц до 48 кГц (включено по умолчанию); "
                              "--no-convert-48k сохраняет частоту выше 48 кГц")
    convert.add_argument("--normalize-channels", "--downmix-5-1", dest="normalize_channels",
                         action=argparse.BooleanOptionalAction, default=True,
                         help="Назначать каналы в 5.1/7.1, заполняя отсутствующие тишиной (включено по умолчанию; "
                              "--downmix-5-1 — прежнее имя опции)")
    convert.add_argument("--max-channels", type=int, choices=(6, 8), default=6,
                         help="Предел при нормализации: 6 — совместимый 5.1 (по умолчанию), 8 — разрешить 7.1")
    convert.add_argument("--cue", default="")
    convert.add_argument("--album", default="")
    convert.add_argument("--title", default="Full Album")
    convert.add_argument("--layout", choices=LAYOUTS,
                         help="Оформление визуализации: color — только цвет, left — обложка слева, "
                              "background — изображение на фоне, video — видеодорожка на фоне")
    convert.add_argument("--image", default="", help="JPG, PNG или WebP. Без --layout выбирается left. "
                         "Если путь пуст, в режимах left и background действует автопоиск")
    convert.add_argument("--video-file", default="",
                         help="Отдельный видеофайл для фона визуализации; --video-track выбирает дорожку в нём. "
                              "Если путь пуст, используется видеодорожка исходного файла")
    convert.add_argument("--video-track", type=int, default=1,
                         help="Номер видеодорожки (с 1) для копирования или фона визуализации")
    convert.add_argument("--mix-video-color", action=argparse.BooleanOptionalAction, default=False,
                         help="Смешивать видео на фоне с цветом трека (по умолчанию выключено); "
                              "--no-mix-video-color оставляет исходные цвета видео")
    convert.add_argument("--resolution", default="1280x720")
    convert.add_argument("--bitrate", default="448k")
    convert.add_argument("--fps", type=int, default=10)
    convert.add_argument("--crf", type=int, default=23, help="CRF H.264 (по умолчанию 23)")
    convert.add_argument("--preset", default="ultrafast", help="Preset H.264 (по умолчанию ultrafast)")
    convert.add_argument("--flac-level", type=int, default=8)
    convert.add_argument("--overwrite", action="store_true")
    convert.add_argument("--ffmpeg")
    convert.add_argument("--ffprobe")
    convert.add_argument("--font")
    args = parser.parse_args(argv)
    if args.command in (None, "gui"):
        from .gui import main as gui_main
        gui_main()
        return 0
    if args.video_track < 1:
        parser.error("--video-track должен быть положительным числом")
    if args.image and args.layout in ("color", "video"):
        parser.error(f"--image несовместим с --layout {args.layout}")
    if (args.image or args.layout in ("left", "background")) and args.video != "visual":
        parser.error("Для изображения укажите --video visual")
    if args.layout == "video" and args.video != "visual":
        parser.error("Для видеодорожки на фоне укажите --video visual")
    if args.video_file and not (args.video == "visual" and args.layout == "video"):
        parser.error("Для --video-file укажите --video visual --layout video")
    if args.mix_video_color and not (args.video == "visual" and args.layout == "video"):
        parser.error("Для --mix-video-color укажите --video visual --layout video")
    if not args.layout:
        args.layout = "left" if args.image else "color"
    stop = threading.Event()
    try:
        engine = Converter(args.ffmpeg, args.ffprobe, args.font, stop_event=stop)
        options = Options(**{key: getattr(args, key) for key in Options.__dataclass_fields__})
        destination = default_output(args.source) if args.destination is None else Path(args.destination).expanduser()
        if destination.is_dir():
            destination = default_output(args.source, destination)
        engine.convert(args.source, destination, options)
        return 0
    except (KeyboardInterrupt, Cancelled):
        stop.set()
        print("Обработка остановлена.", file=sys.stderr)
        return 130
    except (OSError, RuntimeError, ValueError) as error:
        print(f"Ошибка: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

"""Immutable conversion requests. Directory scans and probing run off the UI thread."""
from dataclasses import dataclass, replace
from pathlib import Path

from .audio import audio_codec_name, audio_format, detect_bit_depth
from .core import Cancelled, Options, SUPPORTED_EXTS, default_output


def stream_info(data):
    lines = []
    video_number = 0
    for stream in data.get("streams", []):
        kind = stream.get("codec_type")
        codec = stream.get("codec_name", "")
        if kind == "video":
            video_number += 1
            lines.append(f"VIDEO {video_number}: {codec} | {stream.get('width')}x{stream.get('height')}")
        elif kind == "audio":
            if audio_codec_name(codec) == "DSD":
                lines.append("AUDIO: " + audio_format(codec, int(stream["sample_rate"]),
                                                     stream["channels"], layout=stream.get("channel_layout")))
                continue
            depth = f"{detect_bit_depth(stream)} bit"
            if not any(int(stream.get(key) or 0) > 0 for key in ("bits_per_raw_sample", "bits_per_sample")):
                depth += " (Auto)"
            lines.append(f"AUDIO: {codec} | {stream.get('sample_rate')} Hz | {stream.get('channels')} ch | {depth}")
    return "\n".join(lines)


@dataclass(frozen=True)
class Job:
    source: Path
    output: Path
    options: Options
    batch: bool = False

    def items(self):
        if not self.batch:
            return [self]
        if not self.source.is_dir():
            raise ValueError("Выберите корректную исходную папку")
        files, cues = [], {}
        background = Path(self.options.video_file).expanduser().resolve() if self.options.video_file else None
        for path in self.source.iterdir():
            if not path.is_file() or (background and path.resolve() == background):
                continue
            if path.suffix.lower() == ".cue":
                cues[path.stem.casefold()] = str(path)
            elif path.suffix.lower() in SUPPORTED_EXTS:
                files.append(path)
        if self.source.resolve() == self.output.resolve():
            generated = {default_output(p) for p in files if p.suffix.lower() != ".mkv"}
            files = [p for p in files if p not in generated]
            if any(p.suffix.lower() == ".mkv" for p in files):
                raise ValueError("Для входных MKV выберите другую папку сохранения: имя результата сохраняется.")
        destinations = {}
        items = []
        for path in sorted(files):
            target = default_output(path, self.output)
            key = target.resolve()
            if key in destinations:
                raise ValueError(f"Совпадает выходное имя: {destinations[key]} и {path.name} → {target.name}")
            destinations[key] = path.name
            options = replace(self.options, album=path.stem, cue=cues.get(path.stem.casefold(), ""))
            items.append(Job(path, target, options))
        return items

    def run(self, engine, on_file=None):
        items = self.items()
        if self.batch:
            engine.log(f"Найдено файлов: {len(items)}")
        errors = 0
        progress = engine.on_progress
        for index, item in enumerate(items):
            if engine.stop_event.is_set():
                raise Cancelled()
            if self.batch:
                engine.log(f"[{index + 1}/{len(items)}] {item.source.name}")
                if self.options.video != "visual" and progress is not None:
                    def report(percent, i=index):
                        progress((100 * i + (percent or 0)) / len(items))
                    engine.on_progress = report
            if on_file:
                on_file(index + 1, len(items))
            try:
                engine.convert(item.source, item.output, item.options)
            except Cancelled:
                raise
            except Exception as error:
                if not self.batch:
                    raise
                errors += 1
                engine.log(f"Ошибка {item.source.name}: {error}")
            finally:
                engine.on_progress = progress
        if self.batch:
            engine.log(f"Пакетная обработка завершена. Ошибок: {errors}")
        return len(items), errors

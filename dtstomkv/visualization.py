"""Prepare artwork, text and timing for FFmpeg visualization filters."""
import shutil

from .analysis import analyze, sound_color
from .artwork import prepare_artwork
from .runtime import font_path
from .video import background_graph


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


def track_colors(engine, source, tracks, duration, work):
    boxes = []
    engine.log("Вычисление цветов треков")
    if engine.on_progress is not None:
        engine.on_progress(0.0)
    for i, track in enumerate(tracks):
        end = tracks[i + 1]["start"] if i + 1 < len(tracks) else duration
        engine.log(f"Анализ трека {track['num']}: {track['title']}")
        features = analyze(engine, source, track["start"], end - track["start"], work)
        color = sound_color(features)
        start = 0 if i == 0 else track["start"]
        enable = f"gte(t,{start})*lt(t,{end})"
        boxes.append(f"drawbox=color={color}:t=fill:enable='{enable}'")
        if engine.on_progress is not None:
            engine.on_progress(100.0 * (i + 1) / len(tracks))
    return boxes


def visualization(engine, source, tracks, duration, options, work, format_label):
    shutil.copyfile(font_path(engine.font), work / "font.ttf")
    width, height = map(int, options.resolution.split("x"))
    layout = prepare_artwork(source, options.layout, options.image, (width, height), work, engine.log)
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
    boxes = track_colors(engine, source, tracks, duration, work) if options.needs_colors else []
    texts = []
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
        graph = background_graph(options, duration, boxes, texts)
    else:
        position = "x=W*0.235-w/2:y=(H-h)/2" if side else "x=0:y=0"
        graph = (",".join(boxes) + "[base];movie=artwork.png,format=yuva420p[art];"
                 f"[base][art]overlay={position}:repeatlast=1," + ",".join(texts))
    (work / "visual.txt").write_text(graph, encoding="utf-8")
    return layout

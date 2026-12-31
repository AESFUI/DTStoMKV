"""Video input selection, AV1 encoding and moving backgrounds."""
from pathlib import Path

VIDEO_PATTERNS = ("*.mkv", "*.mp4", "*.mov", "*.avi", "*.webm", "*.m4v",
                  "*.mpg", "*.mpeg", "*.ts", "*.m2ts", "*.wmv")

AV1_PRESET = 8
AV1_CRF = {"color": 24, "left": 24, "background": 28, "video": 32, "mixed": 28}


def av1_encoding(options, layout, log, encoder):
    profile = "mixed" if layout == "video" and options.mix_video_color else layout
    crf = AV1_CRF[profile] if options.crf is None else options.crf
    args = ["-c:v", encoder, "-crf", str(crf), "-pix_fmt", "yuv420p"]
    if encoder == "libaom-av1":
        speed = min(options.preset, 8)
        log(f"Видео: AV1 — {encoder}, cpu-used {speed}, CRF {crf}")
        return args + ["-cpu-used", str(speed), "-row-mt", "1", "-b:v", "0"]
    log(f"Видео: AV1 — {encoder}, preset {options.preset}, CRF {crf}")
    return args + ["-preset", str(options.preset)]


def background_source(engine, source, destination, data, video_file):
    path = source
    if video_file:
        path = Path(video_file).expanduser().resolve()
        if not path.is_file():
            raise ValueError(f"Видеофайл не найден: {path}")
        if destination == path or (destination.exists() and destination.samefile(path)):
            raise ValueError("Видеофайл и выходной файл совпадают. Выберите другое имя результата MKV.")
        if path != source:
            data = engine.probe(path)
    if not any(stream.get("codec_type") == "video" and not stream.get("disposition", {}).get("attached_pic")
               for stream in data.get("streams", [])):
        if video_file:
            raise ValueError("В выбранном видеофайле нет видеодорожек")
        raise ValueError("В исходном файле нет видеодорожки для фона. Выберите видеофайл.")
    engine.log(f"Видео на фоне: {path.name}")
    return path


def video_arguments(engine, options, source, destination, data, duration):
    """Return extra input and output arguments. Input 0 always supplies the audio."""
    if options.video == "none":
        return [], []
    if options.video == "copy":
        return [], ["-map", "0:V:0?", "-c:v", "copy"]

    if options.layout == "video":
        path = background_source(engine, source, destination, data, options.video_file)
        inputs = ["-stream_loop", "-1", "-i", str(path)]
        mapping = "[v]"
    else:
        inputs = ["-f", "lavfi", "-i", color_source(options, duration)]
        mapping = "1:v:0"
    return inputs, ["-map", mapping]


def color_source(options, duration):
    return f"color=c=black:s={options.resolution}:r={options.fps}:d={duration}"


def background_graph(options, duration, boxes, texts):
    width, height = options.resolution.split("x")
    # Trim only the looped video; never cut audio packets based on an estimate.
    video = (f"[1:V:0]setpts=PTS-STARTPTS,fps={options.fps},trim=duration={duration},"
             f"scale={width}:{height}:force_original_aspect_ratio=increase,"
             f"crop={width}:{height},setsar=1,")
    if options.mix_video_color:
        base = color_source(options, duration) + "," + ",".join(boxes)
        video = (base + "[base];" + video + "format=yuva420p,colorchannelmixer=aa=0.47[bg];"
                 "[base][bg]overlay=shortest=1,")
    return video + ",".join(texts) + "[v]"

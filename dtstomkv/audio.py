"""Audio stream metadata, channel mapping and encoding settings."""
import math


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


def audio_duration(stream, container):
    """Prefer the selected audio stream, including Matroska's DURATION tag."""
    tags = stream.get("tags", {})
    for value in (stream.get("duration"), tags.get("DURATION"), container.get("duration")):
        try:
            seconds = 0.0
            for field in str(value).split(":"):
                seconds = seconds * 60 + float(field)
            if math.isfinite(seconds) and seconds > 0:
                return seconds
        except ValueError:
            continue
    return 0.0


def audio_encoding(audio, options, log):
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
    log("Исходный звук: " + audio_format(source_codec, source_rate, channels, detect_bit_depth(audio), layout))
    channel_filter = ""
    if copy_audio:
        log("AC3: прямое копирование без перекодирования; частота, битрейт и каналы сохраняются.")
    elif options.normalize_channels:
        channels, layout, channel_filter = normalized_channel_map(layout, channels, options.codec,
                                                                  options.max_channels)
    if channel_filter:
        log("Назначение каналов: " + channel_filter)
    format_label = audio_format("ac3" if copy_audio else options.codec, rate, channels,
                                depth if options.codec == "lpcm" else None, layout)
    log("Выходной звук: " + format_label)
    codec = "copy" if copy_audio else options.codec
    if codec == "lpcm":
        codec = "pcm_s32le" if depth >= 32 else "pcm_s24le" if depth >= 24 else "pcm_s16le"
    if codec in ("ac3", "truehd") and channels > 6:
        raise ValueError(f"{codec}: поддерживается максимум 6 каналов. Для сохранения 7.1 выберите LPCM или FLAC.")
    if codec == "ac3" and rate not in (32000, 44100, 48000):
        raise ValueError("Для AC3 выберите частоту 32000, 44100 или 48000")
    if codec == "truehd" and rate not in (44100, 48000):
        raise ValueError("Для TrueHD выберите частоту 44100 или 48000")
    arguments = ["-c:a", codec]
    if not copy_audio:
        arguments += ["-ar", str(rate), "-ac", str(channels)]
    if channel_filter:
        arguments += ["-filter:a", channel_filter]
        arguments += ["-channel_layout:a", layout]
    if codec == "flac":
        arguments += ["-compression_level", str(options.flac_level)]
    elif codec == "ac3":
        arguments += ["-b:a", options.bitrate]
    elif codec == "truehd":
        arguments += ["-strict", "experimental"]
    return arguments, audio_codec_name(source_codec) + " -> " + format_label

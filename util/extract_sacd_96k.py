"""Extract the best TACET D154 program to one verified PCM WAV and Russian CUE.

Native source technical data preserved: MLP 5.1 24-bit 96000 Hz -> LPCM 5.1
24-bit 96000 Hz, without any resampling.
"""
from pathlib import Path
import hashlib
import importlib.util
import json
import shutil
import struct
import subprocess
import tempfile

ROOT = Path(r"D:\Torrents\Tacet[torrents.ru]")
OUT = ROOT / "out"
TEMP = Path(r"C:\Users\home2\AppData\Local\Temp\opencode")
FFMPEG = r"C:\progs\ffmpeg\bin\ffmpeg.exe"
FFPROBE = r"C:\progs\ffmpeg\bin\ffprobe.exe"
STEM = "TACET D154 - More power and ideas - 5.1 24-96"
WAV = OUT / (STEM + ".wav")
CUE = OUT / (STEM + ".cue")
TITLES = [
    "Джингл Welte — механическое фортепиано",
    "Звуковые эффекты — взрыв в карьере",
    "Звуковые эффекты — вертолёт",
    "Звуковые эффекты — футбольный стадион",
    "Джингл Welte",
    "Бетховен — Симфония №7 — IV. Allegro con brio",
    "Равель — Отражения: Лодка в океане",
    "Бах — Пойте Господу новую песнь, BWV 225 (фрагмент)",
    "Сен-Санс — Карнавал животных: Аквариум",
    "Бах — Бранденбургский концерт №4 соль мажор, BWV 1049 — III. Presto",
    "Сен-Санс — Карнавал животных: Лебедь",
    "Моцарт — Дивертисмент ре мажор, K.136 — III. Presto",
    "Бетховен — Струнный квартет си-бемоль мажор, op.18 №6 — I. Allegro con brio",
    "Шуберт — Октет фа мажор, D 803, op.166 — IV. Andante",
    "Мусоргский — Картинки с выставки: Избушка на курьих ножках (Баба-яга) — Real Surround Sound",
    "Мусоргский — Картинки с выставки: Избушка на курьих ножках (Баба-яга) — Moving Real Surround Sound",
    "Джингл Welte — начало тестовой программы",
    "Проверка каналов: Бетховен, Симфония №8 — центральный, C",
    "Проверка каналов: Бетховен, Симфония №8 — передний левый, FL",
    "Проверка каналов: Бетховен, Симфония №8 — тыловой левый, BL",
    "Проверка каналов: Бетховен, Симфония №8 — тыловой правый, BR",
    "Проверка каналов: Бетховен, Симфония №8 — передний правый, FR",
    "Проверка каналов: Бетховен, Симфония №8 — низкочастотный канал, LFE",
    "Низкочастотный тест: взрыв — центральный, C",
    "Низкочастотный тест: взрыв — передний левый, FL",
    "Низкочастотный тест: взрыв — тыловой левый, BL",
    "Низкочастотный тест: взрыв — тыловой правый, BR",
    "Низкочастотный тест: взрыв — передний правый, FR",
    "Низкочастотный тест: взрыв — низкочастотный канал, LFE",
    "Проверка задержек: разбивающаяся бутылка — передняя пара",
    "Проверка задержек: разбивающаяся бутылка — правая пара",
    "Проверка задержек: разбивающаяся бутылка — тыловая пара",
    "Проверка задержек: разбивающаяся бутылка — левая пара",
    "Баланс и локализация: Бетховен, Симфония №8 — центральный, C",
    "Баланс и локализация: Бетховен, Симфония №8 — моно спереди",
    "Баланс и локализация: Бетховен, Симфония №8 — моно слева",
    "Баланс и локализация: Бетховен, Симфония №8 — моно сзади",
    "Баланс и локализация: Бетховен, Симфония №8 — моно справа",
    "Сравнение фронта и тыла — одинаковое стерео в передней и тыловой парах",
    "Бетховен — Симфония №8 фа мажор, op.93 — II. Allegretto scherzando — Real Surround Sound",
    "Джингл Welte — заключение",
]


def wave_payload(path):
    stream = path.open("rb")
    try:
        header = stream.read(12)
        assert header[:4] in (b"RIFF", b"RF64") and header[8:] == b"WAVE", header
        is_rf64 = header[:4] == b"RF64"
        riff_size = None if is_rf64 else int.from_bytes(header[4:8], "little")
        ds64 = None
        fmt = None
        while True:
            header = stream.read(8)
            assert len(header) == 8, "WAV data chunk missing"
            tag, length = struct.unpack("<4sI", header)
            if tag == b"ds64":
                data = stream.read(length)
                ds64 = (
                    int.from_bytes(data[0:8], "little"),
                    int.from_bytes(data[8:16], "little"),
                    int.from_bytes(data[16:24], "little"),
                )
            elif tag == b"fmt ":
                fmt = stream.read(length)
            elif tag == b"data":
                assert fmt is not None
                channels = int.from_bytes(fmt[2:4], "little")
                rate = int.from_bytes(fmt[4:8], "little")
                align = int.from_bytes(fmt[12:14], "little")
                bits = int.from_bytes(fmt[14:16], "little")
                assert (channels, rate, bits, align) == (6, 96000, 24, 18)
                if is_rf64:
                    assert ds64 is not None, "RF64 ds64 chunk missing"
                    riff_size, data_size, sample_count = ds64
                    assert length == 0xFFFFFFFF or length == data_size
                    length = data_size
                    assert sample_count == length // align
                else:
                    assert length != 0xFFFFFFFF
                assert path.stat().st_size == riff_size + 8, (
                    path.stat().st_size, riff_size,
                )
                assert length % align == 0
                remaining = length
                digest = hashlib.sha256()
                while remaining:
                    block = stream.read(min(4 * 1024 * 1024, remaining))
                    assert block, "Truncated WAV"
                    digest.update(block)
                    remaining -= len(block)
                return length // align, length, digest.hexdigest()
            else:
                stream.seek(length, 1)
            if length & 1:
                stream.seek(1, 1)
    finally:
        stream.close()


def cue_time(pts):
    # Round the IFO boundary to the nearest CUE frame (1/75 second).
    frames = (pts + 600) // 1200
    minutes, rest = divmod(frames, 4500)
    seconds, frame = divmod(rest, 75)
    return f"{minutes:02}:{seconds:02}:{frame:02}"


def performer(number):
    if number in (6, 12, 40) or 18 <= number <= 23 or 34 <= number <= 39:
        return "Польский камерный филармонический оркестр; Войцех Райский"
    if number in (7, 15, 16):
        return "Маркус Ширмер, фортепиано"
    if number == 8:
        return "Саксонский вокальный ансамбль; Маттиас Юнг"
    if number == 10:
        return "Штутгартский камерный оркестр"
    if number == 11:
        return "Клаус Каннгиссер, виолончель; ансамбль исполнителей"
    if number == 13:
        return "Квартет Аурин (Auryn Quartet)"
    if number == 14:
        return "Камерата Фреден (camerata freden)"
    if number == 9:
        return "Ансамбль исполнителей"
    return "TACET"


def main():
    assert ROOT.joinpath("TACETD15.iso").is_file()
    structure = json.loads((TEMP / "tacet-d154-structure.json").read_text())[0]
    tracks = structure["tracks"]
    assert len(tracks) == len(TITLES) == 41
    assert not WAV.exists() and not CUE.exists(), "Existing outputs will not be overwritten"
    OUT.mkdir(exist_ok=True)
    assert shutil.disk_usage(OUT).free > 9_000_000_000
    sources = sorted(Path("G:/AUDIO_TS").glob("ATS_01_?.AOB"))
    source_sizes = {str(p): p.stat().st_size for p in sources}
    concat = "concat:" + "|".join(str(p) for p in sources)
    with tempfile.TemporaryDirectory(prefix="tacet-d154-hash-", dir=TEMP) as directory:
        hashfile = Path(directory) / "converted-pcm.sha256"
        command = [
            FFMPEG, "-hide_banner", "-v", "warning", "-nostdin", "-nostats",
            "-xerror", "-n", "-probesize", "100M", "-analyzeduration", "100M",
            "-i", concat, "-filter_complex",
            "[0:a:0]asetpts=N/SR/TB,asplit=2[pcm][audit]",
            "-map", "[pcm]", "-c:a", "pcm_s24le", "-rf64", "auto",
            "-map_metadata", "-1",
            "-metadata", "title=More power and ideas — TACET D154",
            "-metadata", "album=More power and ideas — TACET D154",
            "-metadata", "artist=Разные исполнители",
            "-metadata", "date=2006", str(WAV),
            "-map", "[audit]", "-c:a", "pcm_s24le",
            "-f", "hash", "-hash", "sha256", str(hashfile),
        ]
        print("START: MLP 5.1 24/96 -> LPCM 5.1 24/96 (native, no resampling)", flush=True)
        subprocess.run(command, check=True)
        expected_hash = hashfile.read_text().strip().split("=", 1)[1].lower()
    samples, pcm_bytes, actual_hash = wave_payload(WAV)
    assert actual_hash == expected_hash, (actual_hash, expected_hash)
    assert source_sizes == {str(p): p.stat().st_size for p in sources}
    probe = subprocess.run([
        FFPROBE, "-v", "error", "-show_streams", "-show_format",
        "-of", "json", str(WAV),
    ], capture_output=True, encoding="utf-8", check=True)
    info = json.loads(probe.stdout)
    audio = info["streams"][0]
    assert audio["codec_name"] == "pcm_s24le"
    assert audio["channels"] == 6 and audio["channel_layout"] == "5.1"
    assert audio["sample_rate"] == "96000" and audio["bits_per_sample"] == 24
    duration = samples / 96000
    assert abs(duration - structure["duration_pts"] / 90000) < 0.1
    lines = [
        "REM GENRE Classical",
        "REM DATE 2006",
        "REM CATALOG TACET_D154",
        'REM COMMENT "Best source: DVD-Audio ATS 01, lossless MLP 5.1 24-bit 96000 Hz"',
        'REM COMMENT "Converted to LPCM 5.1 24-bit 96000 Hz; native technical data preserved, no resampling"',
        'REM COMMENT "No normalization, gain changes, downmixing or added channels"',
        'REM COMMENT "All 41 original programs retained, including tests and distinct surround mixes"',
        'REM COMMENT "Names from the booklet; timing from ATS_01_0.IFO, first program used as origin"',
        'PERFORMER "Разные исполнители"',
        'TITLE "TACET D154 — More power and ideas — Музыка, эффекты и настройка системы"',
        f'FILE "{WAV.name}" WAVE',
    ]
    origin = tracks[0]["start_pts"]
    for track, title in zip(tracks, TITLES):
        number = track["track"]
        lines += [
            f"  TRACK {number:02} AUDIO",
            f'    TITLE "{title}"',
            f'    PERFORMER "{performer(number)}"',
            f"    INDEX 01 {cue_time(track['start_pts'] - origin)}",
        ]
    with CUE.open("x", encoding="utf-8-sig", newline="\r\n") as stream:
        stream.write("\n".join(lines) + "\n")
    spec = importlib.util.spec_from_file_location(
        "tacet_cue_validation", r"C:\progs\DTStoMKV\dtstomkv\cue.py"
    )
    cue_module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cue_module)
    parsed = cue_module.parse_cue(CUE)
    assert len(parsed) == 41 and parsed[0]["start"] == 0
    assert [t["title"] for t in parsed] == TITLES
    for track, chapter in zip(tracks, parsed):
        assert abs((track["start_pts"] - origin) / 90000 - chapter["start"]) <= 1 / 150 + 1e-8
    cue_module.write_chapters(TEMP / "tacet-d154-96k-checked-chapters.ffmetadata", parsed, duration)
    cover = OUT / "cover.jpg"
    if not cover.exists():
        shutil.copyfile(ROOT / "Covers" / "front1_resize.jpg", cover)
    manifest = {
        "disc": "TACET D154 — More power and ideas (2006)",
        "input": concat,
        "source_codec": "MLP",
        "source_channels": 6,
        "source_layout": "5.1",
        "source_rate": 96000,
        "source_bits": 24,
        "rejected_duplicate": "DVD-Video AC-3 5.1 448 kbit/s 48000 Hz",
        "output": str(WAV),
        "cue": str(CUE),
        "samples": samples,
        "seconds": duration,
        "wav_bytes": WAV.stat().st_size,
        "pcm_bytes": pcm_bytes,
        "pcm_sha256": actual_hash,
        "resampling": "none",
        "verification": "WAV PCM matches the SHA-256 calculated on the decoded native 24/96000 stream during extraction; no resampling",
        "channels": 6,
        "layout": "5.1",
        "rate": 96000,
        "bits": 24,
        "track_count": 41,
        "ifo_origin_pts": origin,
        "tracks": [dict(t, title=title, cue_time=cue_time(t["start_pts"] - origin))
                   for t, title in zip(tracks, TITLES)],
    }
    (TEMP / "tacet-d154-96k-extraction-result.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8",
    )
    print(json.dumps({k: v for k, v in manifest.items() if k != "tracks"},
                     ensure_ascii=False, indent=2), flush=True)
    print("DONE: WAV, 41-track Russian CUE and cover.jpg", flush=True)


if __name__ == "__main__":
    main()

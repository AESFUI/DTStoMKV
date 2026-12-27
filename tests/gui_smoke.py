"""Exercise real controls, selections and the event loop on each platform."""
import sys
import tempfile
from pathlib import Path

from dtstomkv.core import Converter
from dtstomkv.gui import CHOICES, TITLE

if sys.platform == "win32":
    from dtstomkv.win32_gui import (Window, w, WM_COMMAND, BM_GETCHECK, CB_SETCURSEL,
                                    EM_GETFIRSTVISIBLELINE, EM_SETSEL)
else:
    from dtstomkv.tk_gui import Window


def check_win32(window):
    assert "tkinter" not in sys.modules
    assert w.text(window.hwnd) == TITLE
    log = window.handles["log"]
    w.send(log, 0x115, 6, 0)  # WM_VSCROLL, SB_TOP
    assert not window.controller.values["follow"]
    w.send(log, EM_SETSEL, 2, 12)
    window.append("Строка во время чтения")
    assert window.selection() == (2, 12)
    assert w.send(log, EM_GETFIRSTVISIBLELINE, 0, 0) == 0
    w.send(log, EM_SETSEL, 12, 12)
    w.send(log, 0x115, 7, 0)  # SB_BOTTOM
    assert window.controller.values["follow"]
    assert w.send(log, EM_GETFIRSTVISIBLELINE, 0, 0) > 0
    assert w.send(window.handles["progress"], 0x408, 0, 0) == 500  # PBM_GETPOS
    w.set_text(window.handles["source"], "Альбом.wav")
    assert w.text(window.handles["output"]) == "Альбом.mkv"
    mode = window.handles["mode"]
    ident = next(k for k, v in window.keys.items() if v == "mode")
    w.send(mode, CB_SETCURSEL, 2, 0)
    w.send(window.hwnd, WM_COMMAND, ident | (1 << 16), mode)
    assert window.controller.batch


def check_tk(window):
    assert window.root.title() == TITLE
    window.root.update()
    assert window.fields["progress"]["value"] == 500
    log = window.log
    log.event_generate("<ButtonPress-1>", x=10, y=10)
    log.event_generate("<ButtonRelease-1>", x=10, y=10)
    log.yview_moveto(0)
    log.tag_add("sel", "1.0", "1.2")
    window.append("Строка во время чтения")
    assert not window.controller.values["follow"]
    assert log.index("@0,0") == "1.0" and log.tag_ranges("sel")
    window.resume(None)
    assert window.controller.values["follow"] and log.yview()[1] == 1
    window.variables["source"].set("Альбом.wav")
    assert window.variables["output"].get() == "Альбом.mkv"
    window.variables["mode"].set(CHOICES["mode"]["batch"])
    assert window.controller.batch


def main():
    window = Window()
    assert "PySide6" not in sys.modules
    model = window.controller
    assert model.values["convert_48k"] is True
    if hasattr(window, "handles"):
        assert w.send(window.handles["convert_48k"], BM_GETCHECK, 0, 0) == 1
        w.set_text(window.handles["image"], "Обложка.jpg")
    else:
        assert window.variables["convert_48k"].get() is True
        window.variables["image"].set("Обложка.jpg")
    assert model.values["video"] == "visual" and model.values["layout"] == "left"
    model.assign("image", "")
    model.assign("layout", "color")
    model.assign("video", "none")
    for mode in CHOICES["mode"]:
        model.assign("mode", mode)
        model.assign("source", "test.wav")
        if mode == "visual":
            model.assign("cue", "test.cue")
        model.assign("video", "visual")
        model.assign("layout", "left")
        model.assign("image", "Фон.png")
        assert model.snapshot().options.image == "Фон.png"
        model.assign("layout", "video")
        assert model.values["mix_video_color"] is False
        model.assign("video_file", "Фон.mp4")
        model.assign("video_track", 2)
        options = model.snapshot().options
        assert (options.layout, options.video_file, options.video_track) == ("video", "Фон.mp4", 2)
        model.assign("video_file", "")
        model.assign("video_track", 1)
        model.assign("video", "copy")
        assert not model.snapshot().options.image
        assert not model.snapshot().options.video_file
        model.assign("video", "none")
    model.assign("mode", "simple")
    model.show_progress(50)
    for number in range(120):
        window.append(f"Строка {number}")
    if sys.platform == "win32":
        check_win32(window)
    else:
        check_tk(window)
    model.assign("mode", "simple")
    assert model.values["source"] == "Альбом.wav"
    errors = []
    window.error = errors.append
    pump = model.pump

    def tick():
        pump()
        if not model.running:
            model.close()

    model.pump = tick
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "Звук.wav"
        engine = Converter(log=lambda _: None)
        engine.run([engine.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "sine=duration=0.4", str(source)])
        model.assign("source", str(source))
        model.click("start")
        window.run()
        assert not errors, errors
        assert source.with_suffix(".mkv").is_file()


if __name__ == "__main__":
    main()

"""Run under a display (or xvfb-run); asserts construction of all three tabs."""
import tkinter as tk
from pathlib import Path

from dtstomkv import __version__
from dtstomkv.gui import App

root = tk.Tk()
root.withdraw()
app = App(root)
assert __version__ in root.title()
root.update()
assert len(app.nb.tabs()) == 3
bar = app.progress
assert bar.grid_info()["sticky"] == "ew"
assert bar.winfo_reqheight() > bar.percent_font.metrics("linespace")
assert bar.itemcget(bar.label, "text") == "0%"
app.report_progress(100.0)
app.pump()
assert bar.animation is not None
assert bar.value < 100.0
finished = tk.BooleanVar(master=root)
root.after(400, finished.set, True)
root.wait_variable(finished)
assert bar.itemcget(bar.label, "text") == "100%"
assert bar.coords(bar.label) == [bar.winfo_width() / 2, bar.winfo_height() / 2]
bar.reset()
assert bar.itemcget(bar.label, "text") == "0%"
for prefix in ("s", "v", "b"):
    assert app.options(prefix).codec == "lpcm"
    assert app.options(prefix, video="visual").layout == "color"
    getattr(app, prefix + "_layout").set("Изображение на фоне")
    getattr(app, prefix + "_image").set("Альбом.jpg")
    visual = app.options(prefix, video="visual")
    assert (visual.layout, visual.image) == ("background", "Альбом.jpg")
    assert not app.options(prefix, video="copy").image
    getattr(app, prefix + "_layout").set("Только цвет")
    assert not app.options(prefix, video="visual").image
    assert not hasattr(app, prefix + "_video_profile")
    assert app.options(prefix).normalize_channels is True
    assert app.options(prefix).copy_ac3 is True
    app.copy_ac3.set(False)
    assert app.options(prefix).copy_ac3 is False
    app.copy_ac3.set(True)
    assert app.options(prefix).max_channels == 6
    app.max_channels.set("7.1")
    assert app.options(prefix).max_channels == 8
    app.max_channels.set("5.1")
    app.normalize_channels.set(False)
    assert app.options(prefix).normalize_channels is False
    app.normalize_channels.set(True)
for prefix in ("s", "v"):
    getattr(app, prefix + "_in").set(str(Path("music") / "Альбом.dts"))
    assert Path(getattr(app, prefix + "_out").get()) == Path("music/Альбом.mkv")
root.deiconify()
root.update()
for i in range(100):
    app.log_msg(str(i))
app.pump()
root.update_idletasks()
assert app.log.yview()[1] == 1.0
app.log.event_generate("<ButtonPress-1>", x=10, y=10)
app.log.event_generate("<ButtonRelease-1>", x=10, y=10)
top = app.log.index("@0,0")
app.log_msg("new line")
app.pump()
assert app.log.index("@0,0") == top
app.log.yview_moveto(0)
app.log_msg("still reading")
app.pump()
assert app.log.index("@0,0") == "1.0"
app.log.event_generate("<MouseWheel>", delta=-12000)
root.update()
assert app.follow_log
app.log_msg("following again")
app.pump()
assert app.log.yview()[1] == 1.0
app.on_close()

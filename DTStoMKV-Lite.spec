# Build a folder containing only the interface required by the host OS.
import sys

excluded = ["PySide6", "PyQt6", "PyQt5"]
if sys.platform == "win32":
    excluded += ["dtstomkv.tk_gui", "tkinter", "_tkinter"]
else:
    excluded += ["dtstomkv.win32_gui", "dtstomkv.winapi"]

app = Analysis(["DTStoMKV_gui.py"], excludes=excluded)
pyz = PYZ(app.pure)
exe = EXE(pyz, app.scripts, [], exclude_binaries=True, name="DTStoMKV-Lite", console=False, upx=False)
bundle = COLLECT(exe, app.binaries, app.datas, name="DTStoMKV-Lite", upx=False)

"""Native Win32 controls and message loop, with no GUI toolkit dependency."""
import ctypes as c
import traceback
from ctypes import wintypes
from pathlib import Path

from . import winapi as w
from .artwork import IMAGE_EXTENSIONS
from .gui import BUTTONS, CHECKS, CHOICES, LABELS, TITLE, Controller

WM_COMMAND, WM_TIMER, WM_CLOSE, WM_SIZE = 0x111, 0x113, 0x10, 5
WM_DROPFILES, WM_GETMINMAXINFO, WM_SETFONT = 0x233, 0x24, 0x30
CB_ADDSTRING, CB_GETCURSEL, CB_SETCURSEL = 0x143, 0x147, 0x14E
BM_GETCHECK, BM_SETCHECK = 0xF0, 0xF1
EM_GETSEL, EM_SETSEL, EM_REPLACESEL = 0xB0, 0xB1, 0xC2
EM_GETFIRSTVISIBLELINE, EM_LINESCROLL, EM_SCROLL = 0xCE, 0xB6, 0xB5
PBM_SETRANGE32, PBM_SETPOS = 0x406, 0x402
WS_CHILD, WS_TABSTOP, WS_BORDER = 0x40000000, 0x10000, 0x800000
WS_VSCROLL, WS_CLIPCHILDREN = 0x200000, 0x2000000


class Window:
    def __init__(self):
        w.user.SetProcessDPIAware()
        self.scale = w.user.GetDpiForSystem() / 96 if hasattr(w.user, "GetDpiForSystem") else 1
        self.ole_initialized = w.ole.OleInitialize(None) >= 0
        w.common.InitCommonControls()
        self.controller = Controller(self)
        self.handles = {}
        self.keys = {}
        self.updating = True
        self.closed = False
        self.hwnd = None
        self.instance = w.module(None)
        self.class_name = f"DTStoMKV_{id(self)}"
        self.proc = w.WNDPROC(self._proc)
        self.log_proc = w.SUBCLASS(self._log_proc)
        cls = w.WindowClass(proc=self.proc, instance=self.instance, cursor=w.load_cursor(None, 32512),
                            background=16, name=self.class_name)
        if not w.register(c.byref(cls)):
            raise c.WinError(c.get_last_error())
        self.hwnd = w.create(0, self.class_name, TITLE, 0xCF0000 | WS_CLIPCHILDREN, -2147483648, 0,
                             self.px(780), self.px(632), None, None, self.instance, None)
        if not self.hwnd:
            raise c.WinError(c.get_last_error())
        self.font = w.font(-self.px(14), 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI")
        for key in ("mode", "video", "source", "pick_source", "output", "pick_output", "use_cue",
                    "cue", "pick_cue", "album", "title", "layout", "resolution", "image", "pick_image",
                    "video_file", "pick_video_file", "video_track",
                    "codec", "bit_depth", "sample_rate", "mix_video_color", "convert_48k",
                    "copy_ac3", "bitrate", "max_channels",
                    "normalize_channels", "overwrite", "follow", "probe", "stop", "start", "progress",
                    "log", *LABELS):
            self._add(key)
        for key, value in self.controller.values.items():
            self.set(key, value)
        if not w.subclass(self.handles["log"], self.log_proc, 1, 0):
            raise RuntimeError("Не удалось настроить журнал")
        w.accept_files(self.hwnd, True)
        self.updating = False
        self.controller.refresh()
        if not w.timer(self.hwnd, 1, 50, None):
            raise c.WinError(c.get_last_error())

    def px(self, logical):
        return round(logical * self.scale)

    def _add(self, key):
        if key in LABELS:
            kind, caption, style = "STATIC", LABELS[key], 0x280  # center vertically, no mnemonic
        elif key in BUTTONS:
            kind, caption, style = "BUTTON", BUTTONS[key], WS_TABSTOP
        elif key in CHECKS:
            kind, caption, style = "BUTTON", CHECKS[key], WS_TABSTOP | 3  # BS_AUTOCHECKBOX
        elif key in CHOICES:
            kind, caption, style = "COMBOBOX", "", WS_TABSTOP | WS_VSCROLL | 3  # CBS_DROPDOWNLIST
        elif key == "progress":
            kind, caption, style = "msctls_progress32", "", 1
        elif key == "log":
            kind, caption = "EDIT", ""
            style = WS_BORDER | WS_TABSTOP | WS_VSCROLL | 0x844  # readonly multiline, auto vertical scroll
        else:
            kind, caption, style = "EDIT", "", WS_TABSTOP | WS_BORDER | 0x80
        ident = 100 + len(self.handles)
        hwnd = w.create(0, kind, caption, WS_CHILD | style, 0, 0, 0, 0,
                        self.hwnd, ident, self.instance, None)
        if not hwnd:
            raise c.WinError(c.get_last_error())
        self.handles[key] = hwnd
        self.keys[ident] = key
        w.send(hwnd, WM_SETFONT, self.font, 0)
        if key in CHOICES:
            for item in CHOICES[key].values():
                label = c.create_unicode_buffer(item)
                w.send(hwnd, CB_ADDSTRING, 0, c.addressof(label))
        elif key == "progress":
            w.send(hwnd, PBM_SETRANGE32, 0, 1000)
        elif key == "log":
            w.send(hwnd, 0xC5, 0, 0)  # EM_SETLIMITTEXT: allow long batch logs

    def set(self, key, value):
        hwnd = self.handles[key]
        previous, self.updating = self.updating, True
        try:
            if key in CHOICES:
                w.send(hwnd, CB_SETCURSEL, list(CHOICES[key]).index(value), 0)
            elif key in CHECKS:
                w.send(hwnd, BM_SETCHECK, int(value), 0)
            elif key == "progress":
                w.send(hwnd, PBM_SETPOS, value, 0)
            else:
                w.set_text(hwnd, value)
        finally:
            self.updating = previous

    def enable(self, key, enabled):
        w.enable(self.handles[key], enabled)

    def layout(self):
        rect = wintypes.RECT()
        w.client_rect(self.hwnd, c.byref(rect))
        margin, gap, height = self.px(12), self.px(7), self.px(25)
        y = margin
        rows = list(self.controller.rows())
        visible = {key for row in rows for key, _ in row}
        for key in self.handles.keys() - visible:
            w.show(self.handles[key], 0)
        for row in rows:
            space = rect.right - 2 * margin - gap * (len(row) - 1)
            space -= sum(self.px(width) for _, width in row if width > 0)
            available = sum(-width for _, width in row if width < 0)
            x = margin
            for key, width in row:
                width = self.px(width) if width > 0 else max(1, space * -width // available)
                h = height
                if key in CHOICES:
                    h = self.px(210)
                elif key == "log":
                    h = max(1, rect.bottom - y - margin)
                hwnd = self.handles[key]
                w.move(hwnd, x, y, width, h, True)
                w.show(hwnd, 5)
                x += width + gap
            y += height + gap

    def _command(self, ident, code):
        key = self.keys.get(ident)
        if not key or self.updating:
            return
        hwnd = self.handles[key]
        if key in BUTTONS and code == 0:
            self.controller.click(key)
        elif key in CHECKS and code == 0:
            self.controller.change(key, bool(w.send(hwnd, BM_GETCHECK, 0, 0)))
        elif key in CHOICES and code == 1:
            index = w.send(hwnd, CB_GETCURSEL, 0, 0)
            if index >= 0:
                self.controller.change(key, list(CHOICES[key])[index])
        elif code == 0x300 and key in self.controller.values:  # EN_CHANGE
            self.controller.change(key, w.text(hwnd))

    def _drop(self, handle):
        try:
            if w.query_file(handle, 0xFFFFFFFF, None, 0) != 1:
                return
            buf = c.create_unicode_buffer(32768)
            w.query_file(handle, 0, buf, len(buf))
            path = Path(buf.value)
            if path.is_dir():
                self.controller.assign("mode", "batch")
            elif self.controller.values["mode"] == "simple" and path.suffix.lower() in IMAGE_EXTENSIONS:
                self.controller.assign("image", str(path))
                return
            elif self.controller.batch:
                self.controller.assign("mode", "simple")
            self.controller.assign("source", str(path))
        finally:
            w.finish_drop(handle)

    def _proc(self, hwnd, msg, wp, lp):
        try:
            if msg == WM_GETMINMAXINFO:
                points = c.cast(lp, c.POINTER(w.POINT))
                points[3] = w.POINT(self.px(730), self.px(577))
            elif msg == WM_SIZE and self.hwnd and not self.updating and wp != 1:
                self.layout()
            elif msg == WM_COMMAND:
                self._command(wp & 0xFFFF, wp >> 16)
            elif msg == WM_TIMER and wp == 1:
                self.controller.pump()
            elif msg == WM_CLOSE:
                self.controller.close()
            elif msg == WM_DROPFILES:
                self._drop(wp)
            else:
                return w.def_proc(hwnd, msg, wp, lp)
        except Exception:
            self.error(traceback.format_exc())
        return 0

    def _log_proc(self, hwnd, msg, wp, lp, ident, data):
        # Let the standard edit control handle selection, copying and navigation.
        if msg in (0x201, 0x204, 0xA1, 0x100, 0x20A):  # mouse, scrollbar, key, wheel
            self.controller.assign("follow", False)
        result = w.def_subclass(hwnd, msg, wp, lp)
        if msg in (0x115, 0x20A) or (msg == 0x100 and wp in (0x23, 0x22, 0x28)):
            info = w.ScrollInfo(size=c.sizeof(w.ScrollInfo), mask=7)
            if w.scroll_info(hwnd, 1, c.byref(info)):
                end = info.position + max(info.page, 1) > info.maximum
                start, stop = self.selection()
                self.controller.assign("follow", end and start == stop)
        return result

    def selection(self):
        start, end = w.DWORD(), w.DWORD()
        w.send(self.handles["log"], EM_GETSEL, c.addressof(start), c.addressof(end))
        return start.value, end.value

    def bottom(self):
        w.send(self.handles["log"], EM_SCROLL, 7, 0)  # SB_BOTTOM

    def append(self, text):
        log = self.handles["log"]
        start, end = self.selection()
        first = w.send(log, EM_GETFIRSTVISIBLELINE, 0, 0)
        length = w.text_length(log)
        buf = c.create_unicode_buffer(text.replace("\r\n", "\n").replace("\n", "\r\n") + "\r\n")
        w.send(log, EM_SETSEL, length, length)
        w.send(log, EM_REPLACESEL, 0, c.addressof(buf))
        if self.controller.values["follow"]:
            self.bottom()
        else:
            w.send(log, EM_SETSEL, start, end)
            w.send(log, EM_LINESCROLL, 0, first - w.send(log, EM_GETFIRSTVISIBLELINE, 0, 0))

    def clear_log(self):
        w.set_text(self.handles["log"], "")

    def browse(self, kind, current):
        return w.select_path(self.hwnd, kind, current)

    def error(self, text):
        w.message_box(self.hwnd, text, "Ошибка", 0x10)

    def destroy(self):
        if not self.closed:
            self.closed = True
            w.destroy(self.hwnd)
            w.delete(self.font)
            w.unregister(self.class_name, self.instance)
            if self.ole_initialized:
                w.ole.OleUninitialize()

    def run(self):
        w.show(self.hwnd, 5)
        msg = wintypes.MSG()
        while not self.closed:
            result = w.get_message(c.byref(msg), None, 0, 0)
            if result == -1:
                raise c.WinError(c.get_last_error())
            if result == 0:
                break
            if not w.dialog_message(self.hwnd, c.byref(msg)):
                w.translate(c.byref(msg))
                w.dispatch(c.byref(msg))

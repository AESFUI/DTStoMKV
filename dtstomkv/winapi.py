"""Unicode, pointer-sized Win32 declarations used by the Lite window."""
import ctypes as c
from ctypes.wintypes import (BOOL, DWORD, HBRUSH, HINSTANCE, HWND, LPARAM, LPCWSTR,
                             LPWSTR, POINT, UINT, WORD, WPARAM)
from pathlib import Path

PTR, INT = c.c_void_p, c.c_int
WNDPROC = c.WINFUNCTYPE(c.c_ssize_t, HWND, UINT, WPARAM, LPARAM)
SUBCLASS = c.WINFUNCTYPE(c.c_ssize_t, HWND, UINT, WPARAM, LPARAM, WPARAM, WPARAM)


class WindowClass(c.Structure):
    _fields_ = [("style", UINT), ("proc", WNDPROC), ("class_extra", INT), ("window_extra", INT),
                ("instance", HINSTANCE), ("icon", PTR), ("cursor", PTR), ("background", HBRUSH),
                ("menu", LPCWSTR), ("name", LPCWSTR)]


class OpenFile(c.Structure):
    _fields_ = [("size", DWORD), ("owner", HWND), ("instance", HINSTANCE), ("filter", LPCWSTR),
                ("custom", LPWSTR), ("max_custom", DWORD), ("filter_index", DWORD),
                ("file", LPWSTR), ("max_file", DWORD), ("file_title", LPWSTR), ("max_title", DWORD),
                ("directory", LPCWSTR), ("title", LPCWSTR), ("flags", DWORD), ("offset", WORD),
                ("extension_offset", WORD), ("extension", LPCWSTR), ("data", LPARAM), ("hook", PTR),
                ("template", LPCWSTR), ("reserved", PTR), ("reserved_size", DWORD), ("flags_ex", DWORD)]


class BrowseInfo(c.Structure):
    _fields_ = [("owner", HWND), ("root", PTR), ("display", LPWSTR), ("title", LPCWSTR),
                ("flags", UINT), ("callback", PTR), ("data", LPARAM), ("image", INT)]


class ScrollInfo(c.Structure):
    _fields_ = [("size", UINT), ("mask", UINT), ("minimum", INT), ("maximum", INT),
                ("page", UINT), ("position", INT), ("track", INT)]


def api(dll, name, result, *args):
    fn = getattr(dll, name)
    fn.argtypes = args
    fn.restype = result
    return fn


user = c.WinDLL("user32", use_last_error=True)
common = c.WinDLL("comctl32", use_last_error=True)
shell = c.WinDLL("shell32", use_last_error=True)
ole = c.WinDLL("ole32")
dialogs = c.WinDLL("comdlg32")
gdi = c.WinDLL("gdi32")
module = api(c.windll.kernel32, "GetModuleHandleW", HINSTANCE, LPCWSTR)
register = api(user, "RegisterClassW", WORD, PTR)
unregister = api(user, "UnregisterClassW", BOOL, LPCWSTR, HINSTANCE)
load_cursor = api(user, "LoadCursorW", PTR, HINSTANCE, PTR)
create = api(user, "CreateWindowExW", HWND, DWORD, LPCWSTR, LPCWSTR, DWORD, INT, INT, INT, INT,
             HWND, PTR, HINSTANCE, PTR)
def_proc = api(user, "DefWindowProcW", c.c_ssize_t, HWND, UINT, WPARAM, LPARAM)
send = api(user, "SendMessageW", c.c_ssize_t, HWND, UINT, WPARAM, LPARAM)
set_text = api(user, "SetWindowTextW", BOOL, HWND, LPCWSTR)
text_length = api(user, "GetWindowTextLengthW", INT, HWND)
get_text = api(user, "GetWindowTextW", INT, HWND, LPWSTR, INT)
enable = api(user, "EnableWindow", BOOL, HWND, BOOL)
show = api(user, "ShowWindow", BOOL, HWND, INT)
move = api(user, "MoveWindow", BOOL, HWND, INT, INT, INT, INT, BOOL)
client_rect = api(user, "GetClientRect", BOOL, HWND, PTR)
scroll_info = api(user, "GetScrollInfo", BOOL, HWND, INT, PTR)
destroy = api(user, "DestroyWindow", BOOL, HWND)
timer = api(user, "SetTimer", WPARAM, HWND, WPARAM, UINT, PTR)
get_message = api(user, "GetMessageW", INT, PTR, HWND, UINT, UINT)
dialog_message = api(user, "IsDialogMessageW", BOOL, HWND, PTR)
translate = api(user, "TranslateMessage", BOOL, PTR)
dispatch = api(user, "DispatchMessageW", c.c_ssize_t, PTR)
message_box = api(user, "MessageBoxW", INT, HWND, LPCWSTR, LPCWSTR, UINT)
font = api(gdi, "CreateFontW", PTR, *([INT] * 5), *([DWORD] * 8), LPCWSTR)
delete = api(gdi, "DeleteObject", BOOL, PTR)
subclass = api(common, "SetWindowSubclass", BOOL, HWND, SUBCLASS, WPARAM, WPARAM)
def_subclass = api(common, "DefSubclassProc", c.c_ssize_t, HWND, UINT, WPARAM, LPARAM)
accept_files = api(shell, "DragAcceptFiles", None, HWND, BOOL)
query_file = api(shell, "DragQueryFileW", UINT, PTR, UINT, LPWSTR, UINT)
finish_drop = api(shell, "DragFinish", None, PTR)
choose_folder = api(shell, "SHBrowseForFolderW", PTR, PTR)
get_path = api(shell, "SHGetPathFromIDListW", BOOL, PTR, LPWSTR)
free = api(ole, "CoTaskMemFree", None, PTR)
open_file = api(dialogs, "GetOpenFileNameW", BOOL, PTR)
save_file = api(dialogs, "GetSaveFileNameW", BOOL, PTR)


def text(hwnd):
    buf = c.create_unicode_buffer(text_length(hwnd) + 1)
    get_text(hwnd, buf, len(buf))
    return buf.value


def select_path(owner, kind, current):
    buf = c.create_unicode_buffer(32768)
    if kind == "folder":
        # BIF_RETURNONLYFSDIRS | BIF_NEWDIALOGSTYLE | BIF_EDITBOX
        info = BrowseInfo(owner=owner, title="Выберите папку", flags=0x51)
        pidl = choose_folder(c.byref(info))
        if pidl:
            try:
                if get_path(pidl, buf):
                    return buf.value
            finally:
                free(pidl)
        return ""
    filters = {"cue": "CUE\0*.cue\0", "image": "Изображения\0*.jpg;*.jpeg;*.webp;*.png\0",
               "video_file": "Видео\0*.mkv;*.mp4;*.mov;*.avi;*.webm;*.m4v;*.mpg;*.mpeg;*.ts;*.m2ts;*.wmv\0",
               "output": "Matroska\0*.mkv\0"}
    saving = kind == "output"
    if saving and len(current) < len(buf):
        buf.value = str(Path(current))
    # Explorer, preserve working directory, require a valid path and existing input.
    info = OpenFile(size=c.sizeof(OpenFile), owner=owner, file=c.cast(buf, LPWSTR), max_file=len(buf),
                    filter=filters.get(kind, "") + "Все файлы\0*.*\0\0", filter_index=1,
                    flags=0x80808 | (2 if saving else 0x1000), extension="mkv" if saving else None)
    if (save_file if saving else open_file)(c.byref(info)):
        return buf.value
    code = dialogs.CommDlgExtendedError()
    if code:
        raise OSError(f"Ошибка выбора файла: {code:#x}")
    return ""

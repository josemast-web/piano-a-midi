"""Look and Windows integration shared by the converter and the player."""

import ctypes
from ctypes import wintypes
from pathlib import Path
import sys
import tkinter as tk
from tkinter import ttk

PROJECT = Path(__file__).resolve().parent.parent
# Dark palette, matching the player (widgets.py).
WINDOW = "#0C151A"
PANEL = "#121E24"
PANEL_HI = "#1B2B33"
PANEL_PRESS = "#233740"
INK = "#E4EDEF"
MUTED = "#8DA4AE"
DISABLED = "#5A737E"
ACCENT = "#3FD0B6"
ACCENT_HI = "#62DEC8"
ACCENT_PRESS = "#2FB29B"
ON_ACCENT = "#08241F"
BORDER = "#2A3F49"
GOOD = "#5FD39A"
BAD = "#FF8A7A"


def clock_text(seconds):
    minutes, seconds = divmod(int(max(0, seconds)), 60)
    return f"{minutes:02d}:{seconds:02d}"


def pythonw():
    """The windowless interpreter of this installation."""
    return str(Path(sys.executable).with_name("pythonw.exe"))


def python():
    """The console interpreter of this installation, for worker processes."""
    return str(Path(sys.executable).with_name("python.exe"))


def make_root(title, width, height, min_width, min_height, background=None):
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass
    root = tk.Tk()
    root.title(title)
    root.geometry(f"{min(width, root.winfo_screenwidth() - 40)}x{min(height, root.winfo_screenheight() - 90)}")
    root.minsize(min_width, min_height)
    icon = PROJECT / "piano.ico"
    if icon.exists():
        root.iconbitmap(str(icon))
    style_window(root)
    if background:
        root.configure(background=background)
        dark_title_bar(root)
    return root


def dark_title_bar(root):
    """Ask Windows 10/11 for a dark title bar to match a dark window."""
    try:
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        value = ctypes.c_int(1)
        for attribute in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE, and its pre-20H1 number.
            if not ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(value), 4):
                break
    except (AttributeError, OSError):
        pass


def style_window(root):
    root.configure(background=WINDOW)
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(
        ".", background=WINDOW, foreground=INK, font=("Segoe UI", 10), bordercolor=BORDER,
        lightcolor=WINDOW, darkcolor=WINDOW, troughcolor=PANEL, focuscolor=ACCENT,
        fieldbackground=PANEL, insertcolor=INK, selectbackground=ACCENT, selectforeground=ON_ACCENT,
    )
    style.configure("Heading.TLabel", font=("Segoe UI Semibold", 22))
    style.configure("Muted.TLabel", foreground=MUTED)
    style.configure("Time.TLabel", foreground=MUTED, font=("Consolas", 10))
    style.configure("Hint.TLabel", foreground=MUTED, font=("Segoe UI", 9))
    style.configure("TLabelframe", bordercolor=BORDER, lightcolor=WINDOW, darkcolor=WINDOW)
    style.configure("TLabelframe.Label", foreground=MUTED)
    style.configure("TEntry", fieldbackground=PANEL, foreground=INK, lightcolor=PANEL, padding=4)
    style.map("TEntry", bordercolor=[("focus", ACCENT)])

    def button(name, padding, normal, hover, press, text, **extra):
        style.configure(
            name, padding=padding, background=normal, foreground=text, bordercolor=normal,
            darkcolor=normal, lightcolor=normal, **extra,
        )
        states = [("disabled", PANEL), ("pressed", press), ("active", hover)]
        for option in ("background", "bordercolor", "darkcolor", "lightcolor"):
            style.map(name, **{option: states})
        style.map(name, foreground=[("disabled", DISABLED)])

    button("TButton", (12, 7), PANEL_HI, PANEL_PRESS, BORDER, INK)
    button("Small.TButton", (8, 4), PANEL_HI, PANEL_PRESS, BORDER, INK)
    button("Accent.TButton", (16, 8), ACCENT, ACCENT_HI, ACCENT_PRESS, ON_ACCENT, font=("Segoe UI Semibold", 10))

    for name in ("TRadiobutton", "TCheckbutton"):
        style.configure(
            name, padding=(0, 3), indicatorbackground=PANEL, indicatorforeground=ON_ACCENT,
            upperbordercolor=MUTED, lowerbordercolor=MUTED,
        )
        style.map(
            name, background=[("active", WINDOW)], foreground=[("disabled", DISABLED)],
            indicatorbackground=[("disabled", WINDOW), ("selected", ACCENT)],
            upperbordercolor=[("disabled", BORDER), ("selected", ACCENT)],
            lowerbordercolor=[("disabled", BORDER), ("selected", ACCENT)],
        )
    style.configure(
        "Horizontal.TProgressbar", background=ACCENT, troughcolor=PANEL_HI,
        bordercolor=PANEL_HI, lightcolor=ACCENT, darkcolor=ACCENT,
    )
    style.configure(
        "Vertical.TScrollbar", background=PANEL_PRESS, troughcolor=PANEL, bordercolor=PANEL,
        lightcolor=PANEL_PRESS, darkcolor=PANEL_PRESS, arrowcolor=MUTED,
    )
    style.map("Vertical.TScrollbar", background=[("disabled", PANEL), ("active", BORDER)])
    style.configure(
        "Treeview", background=PANEL, fieldbackground=PANEL, foreground=INK, bordercolor=BORDER,
        lightcolor=PANEL, darkcolor=PANEL, rowheight=30, font=("Segoe UI", 10),
    )
    style.configure(
        "Treeview.Heading", background=PANEL_HI, foreground=MUTED, font=("Segoe UI Semibold", 9),
        bordercolor=BORDER, lightcolor=PANEL_HI, darkcolor=PANEL_HI, padding=(6, 5),
    )
    style.map("Treeview.Heading", background=[("active", PANEL_PRESS)])
    style.map("Treeview", background=[("selected", PANEL_PRESS)], foreground=[("selected", INK)])


# Windows file drop. Tk has no drag-and-drop of its own, so the top-level
# window is told to accept files and its window procedure is wrapped.
WM_DROPFILES = 0x0233
GWLP_WNDPROC = -4
LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


def _windows_api():
    user32 = ctypes.WinDLL("user32")
    shell32 = ctypes.WinDLL("shell32")
    user32.GetParent.argtypes = [wintypes.HWND]
    user32.GetParent.restype = wintypes.HWND
    user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
    user32.SetWindowLongPtrW.restype = ctypes.c_void_p
    user32.CallWindowProcW.argtypes = [
        ctypes.c_void_p, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
    ]
    user32.CallWindowProcW.restype = LRESULT
    shell32.DragAcceptFiles.argtypes = [wintypes.HWND, wintypes.BOOL]
    shell32.DragQueryFileW.argtypes = [ctypes.c_void_p, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
    shell32.DragQueryFileW.restype = wintypes.UINT
    shell32.DragFinish.argtypes = [ctypes.c_void_p]
    return user32, shell32


def enable_file_drop(root, callback):
    """Call callback(paths) when files are dropped on the window. Returns False if unavailable."""
    try:
        user32, shell32 = _windows_api()
        root.update_idletasks()
        hwnd = user32.GetParent(root.winfo_id())
        if not hwnd:
            return False
    except (AttributeError, OSError):
        return False

    def procedure(window, message, wparam, lparam):
        if message == WM_DROPFILES:
            drop = ctypes.c_void_p(wparam)
            paths = []
            for index in range(shell32.DragQueryFileW(drop, 0xFFFFFFFF, None, 0)):
                size = shell32.DragQueryFileW(drop, index, None, 0) + 1
                buffer = ctypes.create_unicode_buffer(size)
                shell32.DragQueryFileW(drop, index, buffer, size)
                paths.append(Path(buffer.value))
            shell32.DragFinish(drop)
            root.after(0, callback, paths)
            return 0
        return user32.CallWindowProcW(previous, window, message, wparam, lparam)

    wrapped = WNDPROC(procedure)
    previous = user32.SetWindowLongPtrW(hwnd, GWLP_WNDPROC, ctypes.cast(wrapped, ctypes.c_void_p))
    if not previous:
        return False
    root._file_drop = wrapped  # The callback must outlive this function.
    shell32.DragAcceptFiles(hwnd, True)
    return True

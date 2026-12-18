"""Dark controls for the player: icon buttons, tooltips and the timeline."""

from bisect import bisect_left
import tkinter as tk
import tkinter.font as tkfont

from .ui import clock_text

BG = "#0C151A"
PANEL = "#121E24"
PANEL_HI = "#1B2B33"
PANEL_PRESS = "#233740"
LINE = "#1F2F37"
TEXT = "#E4EDEF"
MUTED = "#8DA4AE"
FAINT = "#5A737E"
ACCENT = "#3FD0B6"
ACCENT_HI = "#62DEC8"
ACCENT_PRESS = "#2FB29B"
ON_ACCENT = "#08241F"
LOOP = "#C9963F"
TIP = "#22333C"

ICONS = {
    "play": "", "pause": "", "start": "", "back": "", "forward": "",
    "repeat": "", "volume": "", "mute": "", "zoom_in": "", "zoom_out": "",
    "open": "", "recent": "", "fullscreen": "", "window": "", "help": "",
    "note": "", "add": "", "remove": "", "close": "",
}
_icon_font = None


def icon_font(widget):
    """Windows 11 ships Segoe Fluent Icons; Windows 10 has the same glyphs in Segoe MDL2 Assets."""
    global _icon_font
    if _icon_font is None:
        families = set(tkfont.families(widget))
        _icon_font = next(
            (name for name in ("Segoe Fluent Icons", "Segoe MDL2 Assets") if name in families), "Segoe UI Symbol",
        )
    return _icon_font


class Tooltip:
    """A small label that appears above a widget after a short hover."""

    def __init__(self, widget, text):
        self.widget = widget
        self.text = text
        self.window = None
        self.pending = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self.hide, add="+")
        widget.bind("<ButtonPress>", self.hide, add="+")

    def _schedule(self, event=None):
        self.hide()
        self.pending = self.widget.after(450, self._show)

    def _show(self):
        self.pending = None
        if not self.text or not self.widget.winfo_viewable():
            return
        self.window = tk.Toplevel(self.widget)
        self.window.overrideredirect(True)
        self.window.attributes("-topmost", True)
        tk.Label(
            self.window, text=self.text, bg=TIP, fg=TEXT, font=("Segoe UI", 9), padx=8, pady=4,
        ).pack()
        self.window.update_idletasks()
        width, height = self.window.winfo_reqwidth(), self.window.winfo_reqheight()
        x = self.widget.winfo_rootx() + (self.widget.winfo_width() - width) // 2
        y = self.widget.winfo_rooty() - height - 6
        if y < 0:
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
        x = max(0, min(x, self.widget.winfo_screenwidth() - width))
        self.window.geometry(f"+{x}+{y}")

    def hide(self, event=None):
        if self.pending:
            self.widget.after_cancel(self.pending)
            self.pending = None
        if self.window:
            self.window.destroy()
            self.window = None


class Button(tk.Label):
    """A flat button: an icon glyph or short text, with hover, press, toggle and disabled looks."""

    def __init__(self, parent, text, command, *, icon=True, size=12, tip=None, primary=False,
                 padx=9, pady=6, background=PANEL):
        font = (icon_font(parent), size) if icon else ("Segoe UI Semibold", size)
        super().__init__(parent, text=text, font=font, padx=padx, pady=pady, cursor="hand2", borderwidth=0)
        self.command = command
        self.primary = primary
        self.base = background
        self.enabled = True
        self.selected = False
        self.hover = False
        self.pressed = False
        self.tooltip = Tooltip(self, tip) if tip else None
        self.bind("<Enter>", lambda event: self._set(hover=True), add="+")
        self.bind("<Leave>", lambda event: self._set(hover=False, pressed=False), add="+")
        self.bind("<ButtonPress-1>", lambda event: self._set(pressed=True), add="+")
        self.bind("<ButtonRelease-1>", self._release, add="+")
        self._paint()

    def _set(self, **state):
        for key, value in state.items():
            setattr(self, key, value)
        self._paint()

    def _release(self, event):
        clicked = self.pressed and self.hover
        self._set(pressed=False)
        if clicked and self.enabled and self.command:
            self.command()

    def _paint(self):
        if not self.enabled:
            background, foreground = (PANEL_HI if self.primary else self.base), FAINT
        elif self.primary or self.selected:
            background = ACCENT_PRESS if self.pressed else ACCENT_HI if self.hover else ACCENT
            foreground = ON_ACCENT
        else:
            background = PANEL_PRESS if self.pressed else PANEL_HI if self.hover else self.base
            foreground = TEXT
        self.configure(background=background, foreground=foreground, cursor="hand2" if self.enabled else "arrow")

    def set_enabled(self, enabled):
        if enabled != self.enabled:
            self.enabled = enabled
            self._paint()

    def set_selected(self, selected):
        if selected != self.selected:
            self.selected = selected
            self._paint()

    def set_tip(self, text):
        if self.tooltip:
            self.tooltip.text = text


class Slider(tk.Canvas):
    """A compact horizontal slider from 0 to 100: click, drag or use the mouse wheel."""

    def __init__(self, parent, command, length=96, background=PANEL):
        super().__init__(parent, width=length, height=22, background=background, highlightthickness=0, cursor="hand2")
        self.command = command
        self.value = 100
        self.track = self.create_rectangle(0, 0, 0, 0, fill="#26383F", width=0)
        self.fill = self.create_rectangle(0, 0, 0, 0, fill=ACCENT, width=0)
        self.knob = self.create_oval(0, 0, 0, 0, fill=TEXT, outline=background, width=2)
        self.bind("<Configure>", lambda event: self._draw())
        self.bind("<ButtonPress-1>", self._pointer)
        self.bind("<B1-Motion>", self._pointer)
        self.bind("<MouseWheel>", lambda event: self._change(self.value + (5 if event.delta > 0 else -5)))

    def get(self):
        return self.value

    def set(self, value):
        self.value = int(min(100, max(0, value)))
        self._draw()

    def _change(self, value):
        self.set(value)
        self.command(self.value)

    def _pointer(self, event):
        width = self.winfo_width()
        self._change(round((event.x - 7) / max(1, width - 14) * 100))

    def _draw(self):
        width, middle = self.winfo_width(), self.winfo_height() / 2
        x = 7 + (width - 14) * self.value / 100
        self.coords(self.track, 7, middle - 2, width - 7, middle + 2)
        self.coords(self.fill, 7, middle - 2, x, middle + 2)
        self.coords(self.knob, x - 7, middle - 7, x + 7, middle + 7)


class Timeline(tk.Canvas):
    """A seek bar that also shows where the notes are, the played part and the A–B loop.

    Click or drag to move; Shift + drag selects a loop."""

    PAD = 8
    BAR = 3
    GAP = 1
    UNPLAYED = "#2A3F49"
    PLAYED = "#2E9E8A"
    TRACK = "#233740"
    BAND = "#33301C"

    def __init__(self, parent, on_seek_start, on_seek, on_seek_end, on_loop):
        super().__init__(parent, height=48, background=PANEL, highlightthickness=0, cursor="hand2")
        self.on_seek_start = on_seek_start
        self.on_seek = on_seek
        self.on_seek_end = on_seek_end
        self.on_loop = on_loop
        self.score = None
        self.position = 0.0
        self.loop = None
        self.bars = []
        self.played = 0
        self.mode = None
        self.loop_anchor = 0.0
        self.items = {}
        self.bind("<Configure>", lambda event: self._layout())
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<B1-Motion>", self._drag)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Motion>", self._hover)
        self.bind("<Leave>", lambda event: self._hide_hover())

    @property
    def duration(self):
        return self.score.duration if self.score else 0.0

    # Geometry

    def _span(self):
        return self.PAD, max(self.PAD + 1, self.winfo_width() - self.PAD)

    def _x(self, seconds):
        left, right = self._span()
        return left + (right - left) * (seconds / self.duration if self.duration else 0)

    def _seconds(self, x):
        left, right = self._span()
        return min(1.0, max(0.0, (x - left) / (right - left))) * self.duration

    def _layout(self):
        self.delete("all")
        self.bars.clear()
        self.items.clear()
        self.played = 0
        width, height = self.winfo_width(), self.winfo_height()
        if width < 30:
            return
        left, right = self._span()
        self.base = height - 17
        self.track_y = height - 10
        top = 5

        self.items["band"] = self.create_rectangle(0, -10, 0, -10, fill=self.BAND, width=0)
        if self.score and self.score.notes and self.duration:
            step = self.BAR + self.GAP
            count = max(1, int((right - left) / step))
            starts = self.score.note_starts
            edges = [self.duration * index / count for index in range(count + 1)]
            counts = [bisect_left(starts, edges[i + 1]) - bisect_left(starts, edges[i]) for i in range(count)]
            busiest = max(counts) or 1
            for index, notes in enumerate(counts):
                x = left + index * step
                bar = (notes / busiest) ** .6 * (self.base - top) if notes else 1
                self.bars.append(self.create_rectangle(
                    x, self.base - bar, x + self.BAR, self.base, fill=self.UNPLAYED, width=0,
                ))
        self.items["track"] = self.create_rectangle(
            left, self.track_y - 2, right, self.track_y + 2, fill=self.TRACK, width=0,
        )
        self.items["progress"] = self.create_rectangle(
            left, self.track_y - 2, left, self.track_y + 2, fill=ACCENT, width=0,
        )
        self.items["loop_a"] = self.create_line(0, -10, 0, -10, fill=LOOP, width=2)
        self.items["loop_b"] = self.create_line(0, -10, 0, -10, fill=LOOP, width=2)
        self.items["head"] = self.create_line(left, top, left, self.track_y, fill=TEXT, width=1)
        self.items["knob"] = self.create_oval(0, 0, 0, 0, fill=TEXT, outline=PANEL, width=2)
        self.items["hover_line"] = self.create_line(0, -10, 0, -10, fill=MUTED, dash=(2, 2))
        self.items["hover_box"] = self.create_rectangle(0, -10, 0, -10, fill=TIP, width=0)
        self.items["hover_text"] = self.create_text(0, -10, text="", fill=TEXT, font=("Segoe UI", 8))
        self._place_loop()
        self.set_position(self.position, force=True)

    # State

    def set_score(self, score):
        self.score = score
        self.position = 0.0
        self.loop = None
        self._layout()

    def set_position(self, position, force=False):
        if not self.items or (position == self.position and not force):
            return
        self.position = position
        x = self._x(position) if self.duration else self.PAD
        left, _ = self._span()
        self.coords(self.items["progress"], left, self.track_y - 2, x, self.track_y + 2)
        self.coords(self.items["head"], x, 5, x, self.track_y)
        self.coords(self.items["knob"], x - 6, self.track_y - 6, x + 6, self.track_y + 6)
        played = 0
        if self.bars and self.duration:
            played = min(len(self.bars), int(len(self.bars) * position / self.duration + .5))
        if played != self.played:
            low, high = sorted((played, self.played))
            colour = self.PLAYED if played > self.played else self.UNPLAYED
            for bar in self.bars[low:high]:
                self.itemconfigure(bar, fill=colour)
            self.played = played

    def set_loop(self, loop):
        self.loop = loop
        self._place_loop()

    def _place_loop(self):
        if not self.items:
            return
        if not self.loop or not self.duration:
            for name in ("band", "loop_a", "loop_b"):
                self.coords(self.items[name], 0, -10, 0, -10)
            return
        a, b = (self._x(value) for value in self.loop)
        self.coords(self.items["band"], a, 3, b, self.track_y + 3)
        self.coords(self.items["loop_a"], a, 3, a, self.track_y + 3)
        self.coords(self.items["loop_b"], b, 3, b, self.track_y + 3)

    # Mouse

    def _press(self, event):
        if not self.duration:
            return
        seconds = self._seconds(event.x)
        if event.state & 0x0001:  # Shift: choose a loop.
            self.mode = "loop"
            self.loop_anchor = seconds
            self.set_loop((seconds, seconds))
        else:
            self.mode = "seek"
            self.on_seek_start()
            self.on_seek(seconds)

    def _drag(self, event):
        self._hover(event)
        seconds = self._seconds(event.x)
        if self.mode == "seek":
            self.on_seek(seconds)
        elif self.mode == "loop":
            self.set_loop(tuple(sorted((self.loop_anchor, seconds))))

    def _release(self, event):
        if self.mode == "seek":
            self.on_seek(self._seconds(event.x))
            self.on_seek_end()
        elif self.mode == "loop":
            a, b = sorted((self.loop_anchor, self._seconds(event.x)))
            self.on_loop((a, b) if b - a >= .3 else None)
        self.mode = None

    def _hover(self, event):
        if not self.duration or not self.items:
            return
        x = min(max(event.x, self._span()[0]), self._span()[1])
        text = clock_text(self._seconds(x))
        self.coords(self.items["hover_line"], x, 3, x, self.track_y)
        self.itemconfigure(self.items["hover_text"], text=text)
        half = 18
        bx = min(max(x, half + 1), self.winfo_width() - half - 1)
        self.coords(self.items["hover_box"], bx - half, 1, bx + half, 15)
        self.coords(self.items["hover_text"], bx, 8)
        self.tag_raise(self.items["hover_box"])
        self.tag_raise(self.items["hover_text"])

    def _hide_hover(self):
        if self.items:
            for name in ("hover_line", "hover_box"):
                self.coords(self.items[name], 0, -10, 0, -10)
            self.coords(self.items["hover_text"], 0, -10)

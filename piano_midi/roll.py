"""The falling-note view and its 88-key piano."""

from bisect import bisect_left, bisect_right
from math import ceil, floor
import tkinter as tk

FIELD = "#101B21"
FIELD_LINE = "#1F3139"
OCTAVE_LINE = "#263A44"
DARK_LANE = "#14232A"
WHITE_KEY = "#EEF3F4"
WHITE_KEY_EDGE = "#9AA9AE"
BLACK_KEY = "#162229"
BLACK_KEY_EDGE = "#0B1419"
KEY_LABEL = "#7D8E95"
HIT_LINE = "#3FD0B6"
LOOP_BAND = "#1A2019"
LOOP_EDGE = "#C9963F"
MESSAGE = "#8DA4AE"
PEDAL = "#7E6BC9"
PEDAL_WIDTH = 5
BLACK_PITCHES = {1, 3, 6, 8, 10}
PIANO = range(21, 109)
SPLIT = 60  # Middle C: below it is drawn as the left hand when hands are coloured.
LOOK_AHEAD = 4.0
MIN_LOOK_AHEAD = 1.5
MAX_LOOK_AHEAD = 12.0
BAR_LINE = "#3A5561"
BAR_LABEL = "#6F8A95"
BEAT_LINE = "#172830"
NOTE_TEXT = "#08151A"
KEY_LABEL_DARK = "#8FA3AB"
NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
FLAT_NAMES = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"]


def pitch_name(pitch, flats=False):
    return f"{(FLAT_NAMES if flats else NOTE_NAMES)[pitch % 12]}{pitch // 12 - 1}"


def _blend(low, high, amount):
    low = [int(low[index:index + 2], 16) for index in (1, 3, 5)]
    high = [int(high[index:index + 2], 16) for index in (1, 3, 5)]
    return "#" + "".join(f"{round(a + (b - a) * amount):02X}" for a, b in zip(low, high))


def _shades(soft, loud, count=8):
    return [_blend(soft, loud, level / (count - 1)) for level in range(count)]


# Eight shades per colour: soft notes are dimmer, loud notes brighter.
# Notes on black keys are a little darker so neighbouring lanes stay apart.
PALETTES = {
    "right": (_shades("#2B6E66", "#8DF2DE"), _shades("#235A54", "#5FCDB9")),
    "left": (_shades("#3A4F96", "#A9BDFF"), _shades("#2F407C", "#7F98F0")),
}


def note_fill(pitch, velocity, hands=False):
    hand = "left" if hands and pitch < SPLIT else "right"
    white, black = PALETTES[hand]
    shades = black if pitch % 12 in BLACK_PITCHES else white
    return shades[min(len(shades) - 1, max(0, velocity) * len(shades) // 128)]


def tail_fill(pitch, hands=False):
    """The dim colour of the part of a note that only sounds because of the pedal."""
    hand = "left" if hands and pitch < SPLIT else "right"
    white, black = PALETTES[hand]
    return black[1] if pitch % 12 in BLACK_PITCHES else white[1]


def key_fill(pitch, hands=False):
    """The colour of a key while it sounds: the brightest shade of its hand."""
    hand = "left" if hands and pitch < SPLIT else "right"
    white, black = PALETTES[hand]
    return black[-1] if pitch % 12 in BLACK_PITCHES else white[-2]


class PianoRoll(tk.Canvas):
    def __init__(self, parent):
        super().__init__(parent, background=FIELD, borderwidth=0, highlightthickness=0, height=300)
        self.score = None
        self.position = 0.0
        self.key_top = 0
        self.key_width = 0
        self.lanes = {}
        self.key_faces = {}
        self.hit_marks = {}
        self.lit = {}
        # Note rectangles stay on the canvas while visible and are moved, not redrawn.
        self.note_items = {}
        self.drawn_position = None
        self.grid_lines = []
        self.message_item = None
        self.look_ahead = LOOK_AHEAD
        self.hands = False
        self.loop = None
        self.loop_items = ()
        self.analysis = None
        self.flats = False
        self.names = True
        self.bind("<Configure>", self._layout)

    def _layout(self, event=None):
        width, height = self.winfo_width(), self.winfo_height()
        self.delete("all")
        for collection in (self.lanes, self.key_faces, self.hit_marks, self.lit, self.note_items):
            collection.clear()
        self.grid_lines.clear()
        self.message_item = None
        self.loop_items = ()
        self.drawn_position = None
        if width < 2 or height < 78:
            return

        white = [pitch for pitch in PIANO if pitch % 12 not in BLACK_PITCHES]
        self.key_width = width / len(white)
        keyboard_height = min(96, max(46, height * .17))
        self.key_top = height - keyboard_height

        # The A–B repeat region sits under the lanes, so they stay visible inside it.
        band = self.create_rectangle(0, -10, width, -10, fill=LOOP_BAND, width=0)

        white_index = 0
        for pitch in PIANO:
            left = white_index * self.key_width
            if pitch % 12 in BLACK_PITCHES:
                half_black = self.key_width * .31
                self.lanes[pitch] = (left - half_black, left + half_black)
                self.create_rectangle(
                    left - half_black, 0, left + half_black, self.key_top, fill=DARK_LANE, width=0,
                )
            else:
                self.lanes[pitch] = (left, left + self.key_width)
                if pitch % 12 == 0:
                    self.create_line(left, 0, left, self.key_top, fill=OCTAVE_LINE)
                white_index += 1

        # One line per second of the widest zoom, parked off screen until needed.
        for _ in range(ceil(MAX_LOOK_AHEAD) + 1):
            self.grid_lines.append(self.create_line(0, -10, width, -10, fill=FIELD_LINE))

        # The loop edges go above the second lines, which they often coincide with.
        self.loop_items = (
            band,
            self.create_line(0, -10, width, -10, fill=LOOP_EDGE, dash=(6, 4), width=2),
            self.create_line(0, -10, width, -10, fill=LOOP_EDGE, dash=(6, 4), width=2),
        )

        names = FLAT_NAMES if self.flats else NOTE_NAMES
        for pitch in white:
            left, right = self.lanes[pitch]
            self.key_faces[pitch] = self.create_rectangle(
                left, self.key_top, right, height, fill=WHITE_KEY, outline=WHITE_KEY_EDGE, tags="keys",
            )
            # Every white key carries its letter; each C also its octave (C4 is middle C).
            if self.key_width > 9:
                label = pitch_name(pitch) if pitch % 12 == 0 and self.key_width > 15 else names[pitch % 12]
                self.create_text(
                    (left + right) / 2, height - 9, text=label,
                    font=("Segoe UI Semibold" if pitch % 12 == 0 else "Segoe UI", 7), fill=KEY_LABEL, tags="keys",
                )
        for pitch in PIANO:
            if pitch % 12 in BLACK_PITCHES:
                left, right = self.lanes[pitch]
                black_bottom = self.key_top + keyboard_height * .62
                self.key_faces[pitch] = self.create_rectangle(
                    left, self.key_top, right, black_bottom,
                    fill=BLACK_KEY, outline=BLACK_KEY_EDGE, tags="keys",
                )
                if right - left > 13:
                    self.create_text(
                        (left + right) / 2, black_bottom - 8, text=names[pitch % 12],
                        font=("Segoe UI", 6), fill=KEY_LABEL_DARK, tags="keys",
                    )
        self.create_line(0, self.key_top, width, self.key_top, fill=HIT_LINE, width=2, tags="keys")

        # A short glow above each key while it sounds, parked off screen.
        for pitch, (left, right) in self.lanes.items():
            self.hit_marks[pitch] = self.create_rectangle(
                left + 1, -10, right - 1, -10, width=0, tags="keys",
            )
        self.render(self.position)

    # Settings

    def set_score(self, score):
        self.score = score
        self._clear_notes()
        self.render(0.0)

    def set_look_ahead(self, seconds):
        """Zoom: how many seconds of music fit above the keyboard."""
        seconds = min(MAX_LOOK_AHEAD, max(MIN_LOOK_AHEAD, seconds))
        if seconds != self.look_ahead:
            self.look_ahead = seconds
            self._clear_notes()
            self.render(self.position)
        return self.look_ahead

    def set_analysis(self, analysis):
        """Measures for the grid and the key's spelling (sharps or flats) for the names."""
        self.analysis = analysis
        flats = bool(analysis and analysis.flats)
        if flats != self.flats:
            self.flats = flats
            self._layout()
        else:
            self._clear_notes()
            self.render(self.position)

    def set_names(self, names):
        if names != self.names:
            self.names = names
            self._clear_notes()
            self.render(self.position)

    def set_hands(self, hands):
        if hands != self.hands:
            self.hands = hands
            self._layout()

    def set_loop(self, loop):
        self.loop = loop
        self.render(self.position)

    def _clear_notes(self):
        self.delete("notes")
        self.delete("pedal")
        self.delete("bars")
        self.note_items.clear()
        self.drawn_position = None

    # Drawing

    def render(self, position):
        self.position = position
        if not self.lanes:
            return
        active = {}
        if self.score and self.score.notes:
            if self.message_item is not None:
                self.delete(self.message_item)
                self.message_item = None
            self._draw_notes(position, active)
        else:
            self._clear_notes()
            self._place_grid([])
            self._place_loop(position, 1)
            if self.score and self.message_item is None:
                self.message_item = self.create_text(
                    self.winfo_width() / 2, self.key_top * .45, text="Este MIDI no tiene notas",
                    fill=MESSAGE, font=("Segoe UI", 13),
                )
        self._light_keys(active)

    def _light_keys(self, active):
        for pitch in self.lit.keys() - active.keys():
            fill = BLACK_KEY if pitch % 12 in BLACK_PITCHES else WHITE_KEY
            self.itemconfigure(self.key_faces[pitch], fill=fill)
            self.coords(self.hit_marks[pitch], 0, -10, 0, -10)
        for pitch, fill in active.items():
            if self.lit.get(pitch) != fill:
                self.itemconfigure(self.key_faces[pitch], fill=fill)
                self.itemconfigure(self.hit_marks[pitch], fill=fill)
                left, right = self.lanes[pitch]
                self.coords(self.hit_marks[pitch], left + 1, self.key_top - 5, right - 1, self.key_top)
        self.lit = active

    def _create_note(self, note, sound_end, position, pixels_per_second):
        left, right = self.lanes[note.pitch]

        def y(seconds):
            return self.key_top - (seconds - position) * pixels_per_second

        items = []
        if sound_end > note.end + .01:
            # A narrow, dim tail while the pedal keeps the string ringing.
            inset = (right - left) * .3
            items.append(self.create_rectangle(
                left + inset, y(sound_end), right - inset, y(note.end),
                fill=tail_fill(note.pitch, self.hands), width=0, tags="notes",
            ))
        # The field-coloured outline keeps repeated notes on one key apart.
        items.append(self.create_rectangle(
            left + 1, y(note.end), right - 1, y(note.start),
            fill=note_fill(note.pitch, note.velocity, self.hands), outline=FIELD, tags="notes",
        ))
        # The note's name at its foot, where it meets the key, when there is room.
        if self.names and right - left >= 11 and (note.end - note.start) * pixels_per_second >= 13:
            name = (FLAT_NAMES if self.flats else NOTE_NAMES)[note.pitch % 12]
            size = 7 if right - left >= 16 or len(name) == 1 else 6
            items.append(self.create_text(
                (left + right) / 2, y(note.start) - 7, text=name, fill=NOTE_TEXT,
                font=("Segoe UI Semibold", size), tags="notes",
            ))
        return tuple(items)

    def _draw_pedals(self, position, horizon, pixels_per_second):
        """A thin strip on the left edge while the sustain pedal is down."""
        self.delete("pedal")
        for start, end in self.score.pedals_between(position, horizon):
            top = self.key_top - (end - position) * pixels_per_second
            bottom = min(self.key_top, self.key_top - (start - position) * pixels_per_second)
            self.create_rectangle(0, max(0, top), PEDAL_WIDTH, bottom, fill=PEDAL, width=0, tags="pedal")

    def _place_grid(self, heights):
        width = self.winfo_width()
        for index, line in enumerate(self.grid_lines):
            y = heights[index] if index < len(heights) else -10
            self.coords(line, 0, y, width, y)

    def _place_loop(self, position, pixels_per_second):
        if not self.loop_items:
            return
        band, start_edge, end_edge = self.loop_items
        width = self.winfo_width()
        if not self.loop or not self.score or not self.score.notes:
            for item in self.loop_items:
                self.coords(item, 0, -10, 0, -10)
            return
        start, end = self.loop
        top = self.key_top - (end - position) * pixels_per_second
        bottom = self.key_top - (start - position) * pixels_per_second
        self.coords(band, 0, max(-10, top), width, min(self.key_top, bottom))
        self.coords(end_edge, 0, top, width, top)
        y = bottom if bottom < self.key_top else -10
        self.coords(start_edge, 0, y, width, y)

    def _draw_bars(self, position, horizon, pixels_per_second):
        """Measure lines with their numbers, and faint beat lines, when the measures are known."""
        self.delete("bars")
        analysis = self.analysis
        width = self.winfo_width()
        first = bisect_left(analysis.beats, position)
        last = bisect_right(analysis.beats, horizon)
        for beat in analysis.beats[first:last]:
            y = self.key_top - (beat - position) * pixels_per_second
            self.create_line(PEDAL_WIDTH, y, width, y, fill=BEAT_LINE, tags="bars")
        first = bisect_left(analysis.measures, position)
        last = bisect_right(analysis.measures, horizon)
        for index in range(first, min(last, len(analysis.measures) - 1)):
            y = self.key_top - (analysis.measures[index] - position) * pixels_per_second
            self.create_line(PEDAL_WIDTH, y, width, y, fill=BAR_LINE, tags="bars")
            self.create_text(
                PEDAL_WIDTH + 5, y - 2, text=str(index + 1), anchor="sw", fill=BAR_LABEL,
                font=("Segoe UI Semibold", 8), tags="bars",
            )
        if self.find_withtag("notes"):
            self.tag_lower("bars", "notes")

    def _draw_notes(self, position, active):
        pixels_per_second = self.key_top / self.look_ahead
        horizon = position + self.look_ahead
        self._place_loop(position, pixels_per_second)
        if self.analysis and self.analysis.measures:
            self._place_grid([])
        else:
            self._place_grid([
                self.key_top - (second - position) * pixels_per_second
                for second in range(floor(position) + 1, floor(horizon) + 1)
            ])

        # Shift every drawn note with one canvas call; the keyboard covers what
        # passes below the key line.
        if self.note_items and self.drawn_position is not None:
            self.move("notes", 0, (position - self.drawn_position) * pixels_per_second)
        self.drawn_position = position
        self._draw_pedals(position, horizon, pixels_per_second)

        notes = self.score.notes
        sound_ends = self.score.sound_ends
        first, last = self.score.sounding_range(position, horizon)
        visible = {}
        created = False
        for index in range(first, last):
            note = notes[index]
            sound_end = sound_ends[index]
            if note.pitch not in self.lanes or sound_end <= position:
                continue
            if note.start <= position < note.end:
                active[note.pitch] = key_fill(note.pitch, self.hands)
            items = self.note_items.pop(index, None)
            if items is None:
                if note.end <= note.start:
                    continue
                items = self._create_note(note, sound_end, position, pixels_per_second)
                created = True
            visible[index] = items

        for items in self.note_items.values():
            for item in items:
                self.delete(item)
        self.note_items = visible
        if self.analysis and self.analysis.measures:
            self._draw_bars(position, horizon, pixels_per_second)
        if created:
            self.tag_raise("keys")

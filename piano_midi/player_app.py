"""Reproductor MIDI: a falling-note piano roll that plays MIDI files."""

from pathlib import Path
import sys
from threading import Thread
import tkinter as tk
from tkinter import filedialog, messagebox

import re

from .audio import OriginalAudio
from .harmony import analyze, read_timing
from .conversion import AUDIO_EXTENSIONS
from .midi import Player, Score
from .roll import FIELD, PianoRoll, pitch_name
from .settings import Settings
from .ui import PROJECT, clock_text, enable_file_drop, make_root
from .widgets import (
    ACCENT, BG, FAINT, ICONS, LINE, LOOP, MUTED, PANEL, PANEL_HI, TEXT, TIP, Button, Slider, Timeline, Tooltip, icon_font,
)

TITLE = "Reproductor MIDI"
MIDI_EXTENSIONS = (".mid", ".midi", ".kar")
SPEEDS = [.25, .5, .6, .75, .9, 1.0, 1.1, 1.25, 1.5, 2.0]
SEEK_STEP = 5.0
MAX_TRANSPOSE = 12  # Semitones up or down.
RECENT_LIMIT = 6
SHORTCUTS = [
    ("Espacio", "Reproducir o pausar"),
    ("← / →", "Retroceder o avanzar 5 s"),
    ("Mayús + ← / →", "Retroceder o avanzar 1 s"),
    ("Inicio", "Ir al principio (o al de la repetición)"),
    ("↑ / ↓", "Más o menos velocidad"),
    ("Re Pág / Av Pág", "Subir o bajar el tono un semitono"),
    ("+ / − o rueda", "Acercar o alejar las notas"),
    ("Mayús + A / B", "Repetir desde / hasta el compás actual"),
    ("C", "Repetir compases…"),
    ("N", "Mostrar u ocultar el nombre de las notas"),
    ("Esc", "Quitar la repetición o salir de pantalla completa"),
    ("M", "Colorear mano izquierda y derecha"),
    ("O", "Escuchar la grabación original junto al MIDI"),
    ("F11", "Pantalla completa"),
    ("Ctrl+O", "Abrir un MIDI"),
    ("F1 o ?", "Mostrar u ocultar esta ayuda"),
]


# Shown the first time the player is opened: (icon name or None, button text, what it does).
EXPLANATIONS = [
    [
        ("open", None, "Abrir un archivo MIDI"),
        ("recent", None, "Volver a un archivo abierto antes"),
        ("zoom_out", None, "Ver más segundos de notas"),
        ("zoom_in", None, "Ver menos segundos, notas más grandes"),
        (None, "Notas", "Mostrar u ocultar el nombre de las notas"),
        (None, "Manos", "Un color para cada mano"),
        ("help", None, "Atajos de teclado y esta explicación"),
        ("fullscreen", None, "Pantalla completa"),
        ("start", None, "Volver al principio"),
        ("back", None, "Retroceder 5 segundos"),
        ("play", None, "Reproducir o pausar"),
        ("forward", None, "Avanzar 5 segundos"),
    ],
    [
        (None, "Compases", "Repetir unos compases o quitar la repetición"),
        (None, "Tono − +", "Subir o bajar la canción por semitonos"),
        (None, "Velocidad − +", "Tocar más lento o más rápido"),
        ("volume", None, "Silenciar el MIDI; la barra ajusta el volumen"),
        (None, "Original", "Oír la grabación original junto al MIDI"),
    ],
]


def transpose_label(semitones):
    return f"{semitones:+d}".replace("-", "−") if semitones else "0"


def find_original(midi):
    """The recording a MIDI came from: same name beside it, as the converter leaves it."""
    stem = re.sub(r" \(\d+\)$", "", midi.stem)  # "song (2).mid" came from "song.mp3".
    for name in (stem, midi.stem):
        for extension in AUDIO_EXTENSIONS:
            candidate = midi.with_name(name + extension)
            if candidate.is_file():
                return candidate
    return None


def speed_label(speed):
    return f"{speed:g}×".replace(".", ",")


class PlayerApp:
    def __init__(self, root):
        self.root = root
        self.player = Player()
        self.settings = Settings("reproductor")
        self.resume_after_seek = False
        self.seeking = False
        self.rendered = None
        self.toast_job = None
        self.fullscreen = False
        self.muted_volume = None
        self.original = None  # Decoded only while it is wanted: a long recording takes hundreds of MB.
        self.original_path = None
        self.original_on = False
        self.speed_notice = False
        self.analysis = None
        self.analysis_job = None  # The thread analysing the score now open.
        self.guide_shown = None
        self.base_score = None  # The score as written; player.score may be transposed.
        self.timing = {}  # Its beats and measures once read; transposing does not change them.
        self.transpose = 0
        self.transpose_notice = False
        self.controls_wrapped = False

        self._build()
        self._bind_keys()
        self._apply_saved()
        enable_file_drop(root, self._dropped)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self._show_welcome()
        if not self.settings.get("explicaciones_vistas"):
            self.show_explanations()
            self.settings["explicaciones_vistas"] = True
            self.settings.save()
        root.after(15, self._frame)

    # Layout

    def _build(self):
        root = self.root
        root.configure(background=BG)

        top = tk.Frame(root, background=PANEL, padx=14, pady=8)
        top.pack(fill="x")
        names = tk.Frame(top, background=PANEL)
        names.pack(side="left", fill="x", expand=True)
        self.title_label = tk.Label(
            names, text=TITLE, background=PANEL, foreground=TEXT, font=("Segoe UI Semibold", 13), anchor="w",
        )
        self.title_label.pack(fill="x")
        self.info_label = tk.Label(
            names, text="Abre un MIDI o arrástralo a esta ventana", background=PANEL, foreground=MUTED,
            font=("Segoe UI", 9), anchor="w",
        )
        self.info_label.pack(fill="x")
        self.info_tip = Tooltip(self.info_label, "")

        actions = tk.Frame(top, background=PANEL)
        actions.pack(side="right")
        self.fullscreen_button = Button(actions, ICONS["fullscreen"], self.toggle_fullscreen, tip="Pantalla completa (F11)")
        self.fullscreen_button.pack(side="right", padx=(4, 0))
        Button(actions, ICONS["help"], self.toggle_help, tip="Atajos de teclado (F1)").pack(side="right", padx=(4, 0))
        self.hands_button = Button(
            actions, "Manos", self.toggle_hands, icon=False, size=9, padx=10,
            tip="Colorear mano izquierda (azul) y derecha (verde) desde el Do central (M)",
        )
        self.hands_button.pack(side="right", padx=(4, 8))
        self.names_button = Button(
            actions, "Notas", self.toggle_names, icon=False, size=9, padx=10,
            tip="Escribir el nombre de cada nota (cifrado americano) en las notas que caen (N)",
        )
        self.names_button.pack(side="right", padx=(4, 0))
        self.zoom_in_button = Button(actions, ICONS["zoom_in"], lambda: self.zoom_by(1 / 1.25), tip="Ver menos segundos (+)")
        self.zoom_in_button.pack(side="right", padx=(2, 0))
        self.zoom_out_button = Button(actions, ICONS["zoom_out"], lambda: self.zoom_by(1.25), tip="Ver más segundos (−)")
        self.zoom_out_button.pack(side="right", padx=(4, 0))
        self.recent_button = Button(actions, ICONS["recent"], self.show_recent_menu, tip="Abiertos recientemente")
        self.recent_button.pack(side="right", padx=(4, 0))
        Button(actions, ICONS["open"], self.choose_midi, tip="Abrir MIDI (Ctrl+O)").pack(side="right")

        tk.Frame(root, background=LINE, height=1).pack(fill="x")
        self._build_guide(root)

        bottom = tk.Frame(root, background=PANEL, padx=14, pady=8)
        bottom.pack(side="bottom", fill="x")
        tk.Frame(root, background=LINE, height=1).pack(side="bottom", fill="x")

        self.stage = tk.Frame(root, background=FIELD)
        self.stage.pack(fill="both", expand=True)
        self.roll = PianoRoll(self.stage)
        self.roll.pack(fill="both", expand=True)
        self.roll.bind("<MouseWheel>", self._wheel)
        self.roll.bind("<Button-1>", lambda event: self.root.focus_set())

        seek = tk.Frame(bottom, background=PANEL)
        seek.pack(fill="x")
        self.time_label = tk.Label(seek, text="00:00", background=PANEL, foreground=TEXT, font=("Consolas", 10), width=6)
        self.time_label.pack(side="left", anchor="s", pady=(0, 2))
        self.duration_label = tk.Label(
            seek, text="00:00", background=PANEL, foreground=MUTED, font=("Consolas", 10), width=6,
        )
        self.duration_label.pack(side="right", anchor="s", pady=(0, 2))
        self.timeline = Timeline(seek, self._seek_start, self._seek_to, self._seek_end)
        self.timeline.pack(side="left", fill="x", expand=True, padx=6)

        controls = tk.Frame(bottom, background=PANEL)
        controls.pack(fill="x", pady=(6, 0))

        transport = tk.Frame(controls, background=PANEL)
        transport.grid(row=0, column=0, sticky="w")
        self.start_button = Button(transport, ICONS["start"], lambda: self.seek_to(self._start_point()), tip="Al principio (Inicio)")
        self.back_button = Button(transport, ICONS["back"], lambda: self.skip(-SEEK_STEP), tip="Retroceder 5 s (←)")
        self.play_button = Button(
            transport, ICONS["play"], self.toggle_play, size=15, primary=True, padx=16, pady=7,
            tip="Reproducir (Espacio)",
        )
        self.forward_button = Button(transport, ICONS["forward"], lambda: self.skip(SEEK_STEP), tip="Avanzar 5 s (→)")
        for widget, pad in ((self.start_button, 0), (self.back_button, 2), (self.play_button, 6), (self.forward_button, 6)):
            widget.pack(side="left", padx=(pad, 0))

        right = tk.Frame(controls, background=PANEL)
        right.grid(row=0, column=1, sticky="e")
        sound = tk.Frame(controls, background=PANEL)
        sound.grid(row=0, column=2, sticky="e")
        controls.columnconfigure(1, weight=1)
        controls.bind("<Configure>", lambda event: self._arrange_controls(transport, right, sound, event.width))

        loop = self._group(right, "Repetir")
        self.measures_button = Button(
            loop, "Compases", self.show_measure_menu, icon=False, size=9, padx=9,
            tip="Repetir por compases (C)",
        )
        self.loop_label = tk.Label(loop, text="", background=PANEL, foreground=LOOP, font=("Segoe UI", 9), width=15)
        self.measures_button.pack(side="left", padx=(0, 2))
        self.loop_label.pack(side="left", padx=(4, 0))

        tone = self._group(right, "Tono")
        self.lower_button = Button(
            tone, ICONS["remove"], lambda: self.step_transpose(-1), size=9, tip="Bajar un semitono (Av Pág)",
        )
        self.tone_label = tk.Label(
            tone, text="0", background=PANEL, foreground=TEXT, font=("Segoe UI Semibold", 10), width=4,
            cursor="hand2",
        )
        Tooltip(self.tone_label, "Semitonos respecto al original. Clic: volver al tono original")
        self.tone_label.bind("<Button-1>", lambda event: self.set_transpose(0))
        self.higher_button = Button(
            tone, ICONS["add"], lambda: self.step_transpose(1), size=9, tip="Subir un semitono (Re Pág)",
        )
        for widget in (self.lower_button, self.tone_label, self.higher_button):
            widget.pack(side="left")

        speed = self._group(right, "Velocidad")
        self.slower_button = Button(speed, ICONS["remove"], lambda: self.step_speed(-1), size=9, tip="Más lento (↓)")
        self.speed_label = tk.Label(
            speed, text="1×", background=PANEL, foreground=TEXT, font=("Segoe UI Semibold", 10), width=5,
            cursor="hand2",
        )
        Tooltip(self.speed_label, "Clic: volver a 1×")
        self.speed_label.bind("<Button-1>", lambda event: self.set_speed(1.0))
        self.faster_button = Button(speed, ICONS["add"], lambda: self.step_speed(1), size=9, tip="Más rápido (↑)")
        for widget in (self.slower_button, self.speed_label, self.faster_button):
            widget.pack(side="left")

        volume = self._group(sound, "MIDI")
        self.volume_button = Button(volume, ICONS["volume"], self.toggle_mute, size=12, tip="Silenciar el MIDI")
        self.volume_button.pack(side="left")
        self.volume = Slider(volume, lambda value: self._volume_changed(), length=80)
        self.volume.pack(side="left", padx=(2, 0))
        Tooltip(self.volume, "Volumen del MIDI (rueda del ratón para ajustar)")

        original = self._group(sound, None)
        self.original_button = Button(
            original, "Original", self.toggle_original, icon=False, size=9, padx=10,
            tip="Escuchar la grabación original junto al MIDI (O)",
        )
        self.original_button.pack(side="left")
        self.original_volume = Slider(original, lambda value: self._original_volume_changed(), length=80)
        self.original_volume.pack(side="left", padx=(2, 0))
        Tooltip(self.original_volume, "Volumen de la grabación original")

        self.score_controls = [
            self.start_button, self.back_button, self.play_button, self.forward_button,
            self.slower_button, self.faster_button,
            self.measures_button, self.lower_button, self.higher_button,
        ]
        self._build_overlays()
        self._set_score_controls(False)

    def _build_guide(self, root):
        """What is sounding now: chord, right-hand note, the notes that follow, and the measure."""
        guide = tk.Frame(root, background=BG, padx=14, pady=6)
        guide.pack(fill="x")
        tk.Frame(root, background=LINE, height=1).pack(fill="x")

        def cell(title, width=None, side="left"):
            frame = tk.Frame(guide, background=BG)
            frame.pack(side=side, padx=(0, 26) if side == "left" else (20, 0))
            tk.Label(frame, text=title, background=BG, foreground=FAINT, font=("Segoe UI Semibold", 8)).pack(anchor="w")
            return frame

        chord = cell("ACORDE")
        line = tk.Frame(chord, background=BG)
        line.pack(anchor="w")
        self.chord_label = tk.Label(
            line, text="—", background=BG, foreground=ACCENT, font=("Segoe UI Semibold", 20), width=11, anchor="w",
        )
        self.chord_label.pack(side="left")
        self.tones_label = tk.Label(
            line, text="", background=BG, foreground=MUTED, font=("Segoe UI", 11), width=24, anchor="w",
        )
        self.tones_label.pack(side="left", padx=(4, 0), anchor="s", pady=(0, 5))
        Tooltip(self.chord_label, "Acorde que suena ahora, en cifrado americano")
        Tooltip(self.tones_label, "Notas del acorde, desde la fundamental")

        melody = cell("MANO DERECHA")
        line = tk.Frame(melody, background=BG)
        line.pack(anchor="w")
        self.melody_label = tk.Label(
            line, text="—", background=BG, foreground=TEXT, font=("Segoe UI Semibold", 20), width=4, anchor="w",
        )
        self.melody_label.pack(side="left")
        self.next_label = tk.Label(
            line, text="", background=BG, foreground=MUTED, font=("Segoe UI", 12), anchor="w", width=30,
        )
        self.next_label.pack(side="left", padx=(6, 0), anchor="s", pady=(0, 4))
        Tooltip(self.melody_label, "Nota más aguda de la mano derecha que suena ahora")
        Tooltip(self.next_label, "Las notas que siguen en la mano derecha")

        measure = cell("COMPÁS", side="right")
        self.measure_label = tk.Label(
            measure, text="—", background=BG, foreground=TEXT, font=("Segoe UI Semibold", 14), anchor="e", width=16,
        )
        self.measure_label.pack(anchor="e")
        self.key_label = tk.Label(
            measure, text="", background=BG, foreground=MUTED, font=("Segoe UI", 9), anchor="e", width=28,
        )
        self.key_label.pack(anchor="e")
        Tooltip(self.measure_label, "Compás actual. Los compases se deducen del ritmo de las notas.")

    def _arrange_controls(self, transport, right, sound, width):
        """Narrow windows give loop, tone and speed their own row instead of cutting controls off."""
        wrapped = sum(frame.winfo_reqwidth() for frame in (transport, right, sound)) > width
        if wrapped == self.controls_wrapped:
            return
        self.controls_wrapped = wrapped
        if wrapped:
            right.grid(row=1, column=0, columnspan=3, sticky="", pady=(6, 0))
        else:
            right.grid(row=0, column=1, columnspan=1, sticky="e", pady=0)

    def _group(self, parent, title):
        frame = tk.Frame(parent, background=PANEL)
        frame.pack(side="left", padx=(18, 0))
        if title:
            tk.Label(frame, text=title, background=PANEL, foreground=FAINT, font=("Segoe UI", 9)).pack(
                side="left", padx=(0, 6),
            )
        return frame

    def _build_overlays(self):
        # Welcome card while nothing is open.
        self.welcome = tk.Frame(
            self.stage, background=PANEL, padx=44, pady=30, highlightthickness=1, highlightbackground=LINE,
        )
        tk.Label(
            self.welcome, text=ICONS["note"], background=PANEL, foreground=ACCENT,
            font=(icon_font(self.root), 34),
        ).pack(pady=(0, 6))
        tk.Label(
            self.welcome, text="Abre un MIDI para empezar", background=PANEL, foreground=TEXT,
            font=("Segoe UI Semibold", 16),
        ).pack()
        tk.Label(
            self.welcome, text="Arrástralo a esta ventana o pulsa el botón · Ctrl+O", background=PANEL,
            foreground=MUTED, font=("Segoe UI", 10),
        ).pack(pady=(2, 14))
        Button(
            self.welcome, "Abrir MIDI…", self.choose_midi, icon=False, size=10, primary=True, padx=18, pady=8,
            background=PANEL,
        ).pack()
        self.recent_box = tk.Frame(self.welcome, background=PANEL)
        self.recent_box.pack(pady=(18, 0), fill="x")

        # Keyboard help card.
        self.help = tk.Frame(
            self.root, background=TIP, padx=22, pady=16, highlightthickness=1, highlightbackground=LINE,
        )
        tk.Label(
            self.help, text="Atajos de teclado", background=TIP, foreground=TEXT, font=("Segoe UI Semibold", 12),
        ).grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 8))
        rows = (len(SHORTCUTS) + 1) // 2  # Two columns, so the card fits on small screens.
        for index, (keys, action) in enumerate(SHORTCUTS):
            side, row = divmod(index, rows)
            row += 1
            tk.Label(self.help, text=keys, background=TIP, foreground=ACCENT, font=("Segoe UI Semibold", 10)).grid(
                row=row, column=side * 2, sticky="w", padx=(28 if side else 0, 14), pady=1,
            )
            tk.Label(self.help, text=action, background=TIP, foreground=TEXT, font=("Segoe UI", 10)).grid(
                row=row, column=side * 2 + 1, sticky="w", pady=1,
            )
        tk.Label(
            self.help, text="Pulsa F1 o Esc para cerrar", background=TIP, foreground=MUTED, font=("Segoe UI", 9),
        ).grid(row=rows + 1, column=0, columnspan=4, sticky="w", pady=(10, 0))
        Button(
            self.help, "¿Para qué sirve cada botón?", self.show_explanations, icon=False, size=9, padx=10,
            background=TIP,
        ).grid(row=rows + 2, column=0, columnspan=4, sticky="w", pady=(6, 0))
        self.help.bind("<Button-1>", lambda event: self.toggle_help())

        # What every button does.
        self.explanations = tk.Frame(
            self.root, background=TIP, padx=22, pady=16, highlightthickness=1, highlightbackground=ACCENT,
        )
        tk.Label(
            self.explanations, text="Para qué sirve cada botón", background=TIP, foreground=TEXT,
            font=("Segoe UI Semibold", 13),
        ).grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 10))
        for column, entries in enumerate(EXPLANATIONS):
            for row, (icon, text, action) in enumerate(entries, start=1):
                tk.Label(
                    self.explanations, text=ICONS[icon] if icon else text, background=TIP, foreground=ACCENT,
                    font=(icon_font(self.root), 12) if icon else ("Segoe UI Semibold", 10),
                ).grid(row=row, column=column * 2, padx=(28 if column else 0, 10), pady=1)
                tk.Label(
                    self.explanations, text=action, background=TIP, foreground=TEXT, font=("Segoe UI", 10),
                ).grid(row=row, column=column * 2 + 1, sticky="w", pady=1)
        Button(
            self.explanations, "Entendido", self.hide_explanations, icon=False, size=10, primary=True, padx=18,
            background=TIP,
        ).grid(row=max(map(len, EXPLANATIONS)) + 1, column=0, columnspan=4, pady=(12, 0))

        # Short confirmations for keyboard actions.
        self.toast = tk.Label(
            self.stage, text="", background=TIP, foreground=TEXT, font=("Segoe UI Semibold", 10), padx=12, pady=5,
        )

    def _bind_keys(self):
        root = self.root
        bindings = {
            "<space>": lambda: self.toggle_play(),
            "<Left>": lambda: self.skip(-SEEK_STEP),
            "<Right>": lambda: self.skip(SEEK_STEP),
            "<Shift-Left>": lambda: self.skip(-1),
            "<Shift-Right>": lambda: self.skip(1),
            "<Home>": lambda: self.seek_to(self._start_point()),
            "<Up>": lambda: self.step_speed(1),
            "<Down>": lambda: self.step_speed(-1),
            "<Prior>": lambda: self.step_transpose(1),
            "<Next>": lambda: self.step_transpose(-1),
            "<plus>": lambda: self.zoom_by(1 / 1.25),
            "<KP_Add>": lambda: self.zoom_by(1 / 1.25),
            "<minus>": lambda: self.zoom_by(1.25),
            "<KP_Subtract>": lambda: self.zoom_by(1.25),
            "<Shift-A>": self.measure_loop_start,
            "<Shift-B>": self.measure_loop_end,
            "<c>": self.show_measure_dialog, "<C>": self.show_measure_dialog,
            "<n>": self.toggle_names, "<N>": self.toggle_names,
            "<m>": self.toggle_hands, "<M>": self.toggle_hands,
            "<o>": self.toggle_original, "<O>": self.toggle_original,
            "<Escape>": self._escape,
            "<F11>": self.toggle_fullscreen,
            "<F1>": self.toggle_help,
            "<question>": self.toggle_help,
            "<Control-o>": self.choose_midi, "<Control-O>": self.choose_midi,
        }
        for sequence, action in bindings.items():
            root.bind(sequence, lambda event, action=action: (action(), "break")[1])
        root.focus_set()

    def _apply_saved(self):
        self.volume.set(int(self.settings.get("volumen", 100)))
        self.player.set_volume(self.volume.get() / 100)
        self.roll.set_look_ahead(float(self.settings.get("zoom", 4.0)))
        hands = bool(self.settings.get("manos", False))
        self.roll.set_hands(hands)
        self.hands_button.set_selected(hands)
        names = bool(self.settings.get("nombres", True))
        self.roll.set_names(names)
        self.names_button.set_selected(names)
        self.original_volume.set(int(self.settings.get("volumen_original", 100)))
        self.original_on = bool(self.settings.get("original", False))

    def _set_score_controls(self, enabled):
        for widget in self.score_controls:
            widget.set_enabled(enabled)

    @property
    def has_notes(self):
        return bool(self.player.score and self.player.score.notes)

    # Overlays

    def _show_welcome(self):
        for child in self.recent_box.winfo_children():
            child.destroy()
        recent = self._recent_files()
        if recent:
            tk.Label(
                self.recent_box, text="RECIENTES", background=PANEL, foreground=FAINT, font=("Segoe UI Semibold", 8),
            ).pack(anchor="w", pady=(0, 4))
            for path in recent[:5]:
                row = Button(
                    self.recent_box, f"{path.stem}   ·   {path.parent.name}", lambda path=path: self.load(path),
                    icon=False, size=9, padx=10, pady=5, background=PANEL,
                )
                row.configure(anchor="w", font=("Segoe UI", 10))
                row.pack(fill="x")
                Tooltip(row, str(path))
        self.welcome.place(relx=.5, rely=.42, anchor="center")

    def toggle_help(self):
        if self.help.winfo_ismapped():
            self.help.place_forget()
        else:
            self.help.place(relx=.5, rely=.5, anchor="center")
            self.help.lift()

    def show_explanations(self):
        self.help.place_forget()
        self.explanations.place(relx=.5, rely=.5, anchor="center")
        self.explanations.lift()

    def hide_explanations(self):
        self.explanations.place_forget()
        self.root.focus_set()

    def show_toast(self, text):
        self.toast.configure(text=text)
        self.toast.place(relx=.5, y=14, anchor="n")
        self.toast.lift()
        if self.toast_job:
            self.root.after_cancel(self.toast_job)
        self.toast_job = self.root.after(1300, self.toast.place_forget)

    def _escape(self):
        if self.explanations.winfo_ismapped():
            self.hide_explanations()
        elif self.fullscreen:
            self.toggle_fullscreen()
        elif self.help.winfo_ismapped():
            self.toggle_help()
        elif self.player.loop:
            self.clear_loop()

    def toggle_fullscreen(self):
        self.fullscreen = not self.fullscreen
        self.root.attributes("-fullscreen", self.fullscreen)
        self.fullscreen_button.configure(text=ICONS["window" if self.fullscreen else "fullscreen"])
        self.fullscreen_button.set_tip("Salir de pantalla completa (Esc)" if self.fullscreen else "Pantalla completa (F11)")

    # Files

    def _recent_files(self):
        return [Path(path) for path in self.settings.get("recientes", []) if Path(path).is_file()]

    def _remember(self, path):
        recent = [str(path)] + [p for p in self.settings.get("recientes", []) if Path(p) != path]
        self.settings["recientes"] = recent[:RECENT_LIMIT]
        self.settings["carpeta"] = str(path.parent)
        self.settings.save()

    def show_recent_menu(self):
        menu = tk.Menu(
            self.root, tearoff=False, background=TIP, foreground=TEXT, activebackground=PANEL_HI,
            activeforeground=TEXT, borderwidth=0, font=("Segoe UI", 10),
        )
        recent = self._recent_files()
        for path in recent:
            menu.add_command(label=f"{path.name}   —   {path.parent}", command=lambda path=path: self.load(path))
        if not recent:
            menu.add_command(label="No hay archivos recientes", state="disabled")
        menu.add_separator()
        menu.add_command(label="Abrir otro MIDI…", command=self.choose_midi)
        button = self.recent_button
        menu.tk_popup(button.winfo_rootx(), button.winfo_rooty() + button.winfo_height())

    def choose_midi(self):
        current = self.player.score.path.parent if self.player.score else None
        selected = filedialog.askopenfilename(
            parent=self.root, title="Abrir MIDI",
            initialdir=current or self.settings.folder("carpeta", PROJECT.parent),
            filetypes=[("Archivo MIDI", " ".join(f"*{ext}" for ext in MIDI_EXTENSIONS))],
        )
        if selected:
            self.load(Path(selected))

    def _dropped(self, paths):
        midis = [path for path in paths if path.suffix.lower() in MIDI_EXTENSIONS]
        if midis:
            self.load(midis[0])
        else:
            self.show_toast("Suelta un archivo MIDI (.mid o .midi)")

    def load(self, path):
        try:
            score = Score(path)
        except Exception as exc:  # mido raises many kinds of errors for damaged files.
            messagebox.showerror(TITLE, f"No pude abrir «{path.name}».\n\n{exc}", parent=self.root)
            return
        self.seeking = False
        self.player.load(score)
        self.base_score = score
        self.timing = {}
        self.transpose = 0
        self.transpose_notice = False
        self._show_transpose()
        self.roll.set_analysis(None)
        self.roll.set_score(score)
        self._start_analysis(score)
        self.timeline.set_score(score)
        self._show_loop()
        self.duration_label.configure(text=clock_text(score.duration))
        self.rendered = None
        self.welcome.place_forget()
        self.title_label.configure(text=path.stem)
        self.root.title(f"{path.stem} — {TITLE}")
        if score.notes:
            self._show_info()
        else:
            self.info_label.configure(text=f"Sin notas  ·  carpeta {path.parent.name}")
        self.info_tip.text = str(path)
        self._set_score_controls(bool(score.notes))
        self._remember(path)
        self._attach_original(find_original(path))
        self.root.focus_set()

    def _show_info(self):
        score = self.player.score
        pitches = [note.pitch for note in score.notes]
        flats = bool(self.analysis and self.analysis.flats)
        count = f"{len(score.notes):,}".replace(",", ".")
        self.info_label.configure(
            text=f"{count} notas  ·  {clock_text(score.duration)}  ·  "
                 f"{pitch_name(min(pitches), flats)} – {pitch_name(max(pitches), flats)}  ·  carpeta {score.path.parent.name}",
        )

    # Transpose

    def set_transpose(self, semitones):
        if not self.has_notes:
            return
        semitones = min(MAX_TRANSPOSE, max(-MAX_TRANSPOSE, semitones))
        if semitones != self.transpose:
            score = self.base_score.transposed(semitones) if semitones else self.base_score
            try:
                self.player.replace_score(score)
            except OSError as exc:
                messagebox.showerror(TITLE, str(exc), parent=self.root)
                return
            self.transpose = semitones
            self.roll.set_analysis(None)
            self.roll.set_score(score)
            self._start_analysis(score)
            self._show_info()
            self.rendered = None
            self._show_transpose()
        plural = "" if abs(semitones) == 1 else "s"
        self.show_toast(f"Tono {transpose_label(semitones)} semitono{plural}" if semitones else "Tono original")

    def step_transpose(self, direction):
        self.set_transpose(self.transpose + direction)

    def _show_transpose(self):
        self.tone_label.configure(text=transpose_label(self.transpose), foreground=ACCENT if self.transpose else TEXT)

    # Harmony and measures

    def _start_analysis(self, score):
        """Chords, melody and measures take a moment on long files, so they are read on a thread."""
        self.analysis = None
        self.guide_shown = None
        self._clear_guide("Analizando…" if score.notes else "")
        if not score.notes:
            return
        job = {"score": score, "result": None, "error": None}
        base, timing = self.base_score, self.timing

        def work():
            try:
                if "read" not in timing:
                    timing["read"] = read_timing(base)
                job["result"] = analyze(score, timing["read"])
            except Exception as exc:  # A failed analysis must not stop playback.
                job["error"] = exc

        self.analysis_job = job
        Thread(target=work, name="analysis", daemon=True).start()
        self.root.after(100, self._check_analysis, job)

    def _check_analysis(self, job):
        if job is not self.analysis_job:
            return
        if job["result"] is None and job["error"] is None:
            self.root.after(100, self._check_analysis, job)
            return
        self.analysis_job = None
        if job["error"] is not None:
            self._clear_guide("No pude analizar el MIDI")
            return
        self.analysis = job["result"]
        self.roll.set_analysis(self.analysis)
        self._show_info()
        self.guide_shown = None
        analysis = self.analysis
        details = [f"Tonalidad {analysis.key_name}"]
        if analysis.tempo:
            details.append(f"{analysis.tempo:.0f} BPM")
        if analysis.measures:
            details.append(f"{analysis.beats_per_measure}/4")
        self.key_label.configure(text="  ·  ".join(details))
        self.rendered = None

    def _clear_guide(self, note):
        self.chord_label.configure(text="—")
        self.tones_label.configure(text="")
        self.melody_label.configure(text="—")
        self.next_label.configure(text="")
        self.measure_label.configure(text="—")
        self.key_label.configure(text=note)

    def _update_guide(self, position):
        analysis = self.analysis
        if analysis is None:
            return
        chord = analysis.chord_at(position)
        index = analysis.melody_index(position)
        current = analysis.melody[index] if index >= 0 else None
        sounding = current is not None and current.start <= position < current.end
        upcoming = analysis.melody[index + 1:index + 9]
        measure = analysis.measure_at(position)
        state = (chord, index, sounding, measure)
        if state == self.guide_shown:
            return
        self.guide_shown = state
        self.chord_label.configure(text=chord.name if chord else "—")
        self.tones_label.configure(text="  ".join(chord.tones) if chord else "")
        # The last note struck stays, dimmed, until the next one.
        self.melody_label.configure(
            text=analysis.pitch_name(current.pitch) if current else "—",
            foreground=TEXT if sounding else FAINT,
        )
        self.next_label.configure(text="   ".join(analysis.name(note.pitch) for note in upcoming))
        if measure is None:
            self.measure_label.configure(text="—")
        else:
            self.measure_label.configure(text=f"{measure + 1} de {analysis.measure_count}")

    def toggle_names(self):
        names = not self.roll.names
        self.roll.set_names(names)
        self.names_button.set_selected(names)
        self.settings["nombres"] = names
        self.show_toast("Nombres de las notas visibles" if names else "Nombres de las notas ocultos")

    # Original recording

    def _attach_original(self, audio_path):
        if self.original:
            self.original.close()
        self.original = None
        self.original_path = audio_path
        self.speed_notice = False
        if audio_path:
            self.original_button.set_tip(f"Escuchar «{audio_path.name}» junto al MIDI (O)")
        else:
            self.original_button.set_tip("Elegir la grabación original de este MIDI (O)")
        self._open_original()

    def _open_original(self):
        if self.original is None and self.original_path and self.original_on:
            self.original = OriginalAudio(self.original_path)
            self.original.set_volume(self.original_volume.get() / 100)
        self.original_button.set_selected(bool(self.original and self.original_on))

    def toggle_original(self):
        if not self.player.score:
            return
        if self.original_path is None:
            selected = filedialog.askopenfilename(
                parent=self.root, title="Grabación original de este MIDI",
                initialdir=self.player.score.path.parent,
                filetypes=[("Audio o vídeo", " ".join(f"*{ext}" for ext in AUDIO_EXTENSIONS))],
            )
            self.root.focus_set()
            if not selected:
                return
            self.original_on = True
            self._attach_original(Path(selected))
        else:
            self.original_on = not self.original_on
            self._open_original()
            if not self.original_on and self.original:
                self.original.stop()
        self.settings["original"] = self.original_on
        if self.original_on:
            self.show_toast("Grabación original activada · baja el volumen MIDI para oír solo el audio")
        else:
            self.show_toast("Grabación original desactivada")

    def _original_volume_changed(self):
        value = self.original_volume.get()
        self.settings["volumen_original"] = value
        if self.original:
            self.original.set_volume(value / 100)

    def _sync_original(self):
        """Keep the recording at the MIDI's position; restart it when they drift apart."""
        audio = self.original
        if audio is None:
            return
        if audio.error:
            self.show_toast("No pude leer la grabación original")
            self.original_on = False
            self.original_button.set_selected(False)
            audio.error = ""
            self.original = self.original_path = None
            return
        player = self.player
        wanted = (
            self.original_on and audio.ready and player.playing and player.speed == 1.0 and not self.transpose
        )
        if not wanted:
            if audio.playing:
                audio.stop()
            if self.original_on and player.playing and player.speed != 1.0 and not self.speed_notice:
                self.speed_notice = True
                self.show_toast("La grabación original solo suena a velocidad 1×")
            if self.original_on and player.playing and self.transpose and not self.transpose_notice:
                self.transpose_notice = True
                self.show_toast("La grabación original solo suena en el tono original")
            return
        position = player.position
        heard = audio.position()
        if position < audio.duration and (heard is None or abs(heard - position) > .06):
            try:
                audio.play_from(position)
            except OSError as exc:
                self.show_toast(str(exc))
                self.original_on = False
                self.original_button.set_selected(False)

    # Playback

    def _frame(self):
        position = self.player.position
        if position != self.rendered:
            self.time_label.configure(text=clock_text(position))
            self.timeline.set_position(position)
            self.roll.render(position)
            self._update_guide(position)
            self.rendered = position
        self._sync_original()
        playing = self.player.playing
        glyph = ICONS["pause" if playing else "play"]
        if self.play_button.cget("text") != glyph:
            self.play_button.configure(text=glyph)
            self.play_button.set_tip("Pausar (Espacio)" if playing else "Reproducir (Espacio)")
        self.root.after(15, self._frame)

    def toggle_play(self):
        if not self.has_notes:
            return
        try:
            if self.player.playing:
                self.player.pause()
            else:
                self.player.play()
        except OSError as exc:
            messagebox.showerror(TITLE, str(exc), parent=self.root)

    def seek_to(self, position):
        if self.has_notes:
            self.player.seek(position)

    def skip(self, seconds):
        if self.has_notes:
            self.player.seek(self.player.position + seconds)

    def _start_point(self):
        return self.player.loop[0] if self.player.loop else 0.0

    def _seek_start(self):
        self.seeking = True
        self.resume_after_seek = self.player.playing
        self.player.pause()

    def _seek_to(self, seconds):
        self.player.seek(seconds)

    def _seek_end(self):
        self.seeking = False
        if self.resume_after_seek and self.player.position < self.player.score.duration:
            self.toggle_play()
        self.root.focus_set()

    def set_speed(self, speed):
        if not self.has_notes:
            return
        self.player.set_speed(speed)
        self.speed_label.configure(text=speed_label(speed), foreground=TEXT if speed == 1.0 else ACCENT)
        self.show_toast(f"Velocidad {speed_label(speed)}")

    def step_speed(self, direction):
        current = min(range(len(SPEEDS)), key=lambda i: abs(SPEEDS[i] - self.player.speed))
        self.set_speed(SPEEDS[min(len(SPEEDS) - 1, max(0, current + direction))])

    def _wheel(self, event):
        self.zoom_by(1 / 1.15 if event.delta > 0 else 1.15)

    def zoom_by(self, factor):
        seconds = self.roll.set_look_ahead(self.roll.look_ahead * factor)
        self.settings["zoom"] = round(seconds, 2)
        self.show_toast(f"Se ven {seconds:.1f} s".replace(".", ","))

    def toggle_hands(self):
        hands = not self.roll.hands
        self.roll.set_hands(hands)
        self.hands_button.set_selected(hands)
        self.settings["manos"] = hands
        self.show_toast("Mano izquierda en azul, derecha en verde" if hands else "Un solo color")

    def _volume_changed(self):
        value = self.volume.get()
        self.player.set_volume(value / 100)
        self.volume_button.configure(text=ICONS["mute" if value == 0 else "volume"])
        self.volume_button.set_tip("Activar sonido" if value == 0 else "Silenciar")
        self.settings["volumen"] = value

    def toggle_mute(self):
        if self.volume.get() > 0:
            self.muted_volume = self.volume.get()
            self.volume.set(0)
        else:
            self.volume.set(self.muted_volume or 80)
        self._volume_changed()

    # Repeat by measures

    def clear_loop(self):
        self.player.set_loop(None, None)
        self._show_loop()
        self.show_toast("Repetición quitada")

    def _show_loop(self):
        loop = self.player.loop
        self.timeline.set_loop(loop)
        self.measures_button.set_selected(bool(loop))
        span = self._loop_measures(loop)
        text = ""
        if span:
            first, last = span
            text = f"Compás {first + 1}" if first == last else f"Compases {first + 1}–{last + 1}"
        self.loop_label.configure(text=text)

    def _measures_ready(self):
        if not self.has_notes:
            return False
        if self.analysis is None:
            self.show_toast("Todavía estoy leyendo los compases…")
            return False
        if not self.analysis.measures:
            self.show_toast("No encontré compases en este MIDI")
            return False
        return True

    def _current_measure(self):
        measure = self.analysis.measure_at(self.player.position)
        return 0 if measure is None else measure

    def _loop_measures(self, loop):
        """The measures a loop spans, if it starts and ends on measure lines."""
        analysis = self.analysis
        if not loop or not analysis or not analysis.measures:
            return None
        bars = analysis.measures

        def find(time):
            index = min(range(len(bars)), key=lambda i: abs(bars[i] - time))
            return index if abs(bars[index] - time) < .02 else None

        first, end = find(loop[0]), find(loop[1])
        if first is None or end is None or end <= first:
            # The player trims the loop to the score's end, which can fall inside the last measure.
            if first is not None and end is None and abs(loop[1] - self.player.score.duration) < .02:
                end = len(bars) - 1
            else:
                return None
        return first, end - 1

    def repeat_measures(self, first, last):
        analysis = self.analysis
        count = analysis.measure_count
        first = min(max(0, first), count - 1)
        last = min(max(first, last), count - 1)
        self.player.set_loop(*analysis.measure_span(first, last))
        self._show_loop()
        if self.player.loop:
            label = f"el compás {first + 1}" if first == last else f"los compases {first + 1}–{last + 1}"
            self.show_toast(f"Repitiendo {label}")

    def measure_loop_start(self):
        if not self._measures_ready():
            return
        first = self._current_measure()
        last = first
        span = self._loop_measures(self.player.loop) if self.player.loop else None
        if span and span[1] >= first:
            last = span[1]
        self.repeat_measures(first, last)

    def measure_loop_end(self):
        if not self._measures_ready():
            return
        last = self._current_measure()
        first = last
        span = self._loop_measures(self.player.loop) if self.player.loop else None
        if span and span[0] <= last:
            first = span[0]
        self.repeat_measures(first, last)

    def show_measure_menu(self):
        if not self._measures_ready():
            return
        current = self._current_measure()
        menu = tk.Menu(
            self.root, tearoff=False, background=TIP, foreground=TEXT, activebackground=PANEL_HI,
            activeforeground=TEXT, borderwidth=0, font=("Segoe UI", 10),
        )
        menu.add_command(label=f"Repetir el compás {current + 1}", command=lambda: self.repeat_measures(current, current))
        for size in (2, 4, 8):
            menu.add_command(
                label=f"Repetir {size} compases desde el {current + 1}",
                command=lambda size=size: self.repeat_measures(current, current + size - 1),
            )
        menu.add_separator()
        menu.add_command(label="Desde este compás   (Mayús+A)", command=self.measure_loop_start)
        menu.add_command(label="Hasta este compás   (Mayús+B)", command=self.measure_loop_end)
        menu.add_separator()
        menu.add_command(label="Elegir compases…   (C)", command=self.show_measure_dialog)
        if self.player.loop:
            menu.add_separator()
            menu.add_command(label="Quitar la repetición   (Esc)", command=self.clear_loop)
        button = self.measures_button
        menu.tk_popup(button.winfo_rootx(), button.winfo_rooty())

    def show_measure_dialog(self):
        if not self._measures_ready():
            return
        count = self.analysis.measure_count
        span = self._loop_measures(self.player.loop)
        first, last = span if span else (self._current_measure(), min(count - 1, self._current_measure() + 3))

        dialog = tk.Toplevel(self.root, background=PANEL, padx=20, pady=16)
        dialog.title("Repetir compases")
        dialog.resizable(False, False)
        dialog.transient(self.root)
        tk.Label(
            dialog, text="Repetir compases", background=PANEL, foreground=TEXT, font=("Segoe UI Semibold", 12),
        ).grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 10))

        def spin(column, value, label):
            tk.Label(dialog, text=label, background=PANEL, foreground=MUTED, font=("Segoe UI", 10)).grid(
                row=1, column=column, sticky="e", padx=(0, 6),
            )
            box = tk.Spinbox(
                dialog, from_=1, to=count, width=5, font=("Segoe UI", 11), justify="center",
                background=PANEL_HI, foreground=TEXT, buttonbackground=PANEL_HI, insertbackground=TEXT,
                relief="flat", highlightthickness=1, highlightbackground=LINE, highlightcolor=ACCENT,
            )
            box.delete(0, "end")
            box.insert(0, str(value + 1))
            box.grid(row=1, column=column + 1, sticky="w", padx=(0, 14))
            return box

        start_box = spin(0, first, "Desde")
        end_box = spin(2, last, "hasta")
        tk.Label(
            dialog, text=f"La canción tiene {count} compases", background=PANEL, foreground=FAINT,
            font=("Segoe UI", 9),
        ).grid(row=2, column=0, columnspan=4, sticky="w", pady=(8, 12))

        def read(box, fallback):
            try:
                return int(box.get()) - 1
            except ValueError:
                return fallback

        def accept(event=None):
            start, end = read(start_box, first), read(end_box, last)
            if end < start:
                start, end = end, start
            dialog.destroy()
            self.repeat_measures(start, end)
            self.seek_to(self.player.loop[0] if self.player.loop else 0.0)
            self.root.focus_set()

        def go(event=None):
            start = min(max(0, read(start_box, first)), count - 1)
            dialog.destroy()
            self.seek_to(self.analysis.measures[start])
            self.root.focus_set()

        buttons = tk.Frame(dialog, background=PANEL)
        buttons.grid(row=3, column=0, columnspan=4, sticky="e")
        Button(buttons, "Ir al compás", go, icon=False, size=10, padx=12, pady=5, background=PANEL).pack(side="left")
        Button(
            buttons, "Repetir", accept, icon=False, size=10, primary=True, padx=14, pady=5, background=PANEL,
        ).pack(side="left", padx=(8, 0))
        dialog.bind("<Return>", accept)
        dialog.bind("<Escape>", lambda event: dialog.destroy())
        dialog.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - dialog.winfo_reqwidth()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - dialog.winfo_reqheight()) // 2
        dialog.geometry(f"+{x}+{y}")
        dialog.grab_set()
        start_box.focus_set()
        start_box.selection_range(0, "end")

    # Closing

    def close(self):
        self.settings.save()
        self.player.close()
        if self.original:
            self.original.close()
        self.root.destroy()


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    # Let the playback thread take the interpreter sooner than the default 5 ms.
    sys.setswitchinterval(.001)
    root = make_root(TITLE, 1320, 820, 820, 500, background=BG)
    app = PlayerApp(root)
    if argv:
        root.after(50, app.load, Path(argv[0]))
    root.mainloop()


if __name__ == "__main__":
    main()

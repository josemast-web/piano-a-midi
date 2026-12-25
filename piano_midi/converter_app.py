"""Convertir a MIDI: turns audio files into piano MIDI, one after another."""

from collections import deque
import ctypes
from dataclasses import dataclass
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .conversion import AUDIO_EXTENSIONS
from .download import clip_label, downloads_folder, find_links, looks_supported, parse_time
from .settings import Settings
from .ui import (
    ACCENT, BAD, BORDER, GOOD, INK, MUTED, PANEL, PANEL_HI, PROJECT, WINDOW,
    clock_text, dark_title_bar, enable_file_drop, make_root, python, pythonw,
)

TITLE = "Convertir a MIDI"
LINK_ROWS = 6  # The link box grows up to this many lines.
HIDDEN_PROCESS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
STATE_TEXT = {
    "queued": "En cola", "downloading": "Descargando…", "running": "Convirtiendo…", "done": "Listo",
    "error": "Error", "cancelled": "Cancelado",
}


def free_path(path):
    """path, or 'name (2).ext', 'name (3).ext'… if it already exists."""
    candidate, number = path, 2
    while candidate.exists():
        candidate = path.with_name(f"{path.stem} ({number}){path.suffix}")
        number += 1
    return candidate


@dataclass
class Options:
    mode: str  # "solo", "hybrid" or "mixed", as conversion.convert takes it.
    high_quality: bool
    keep_stem: bool
    folder: Path | None  # None: beside each audio file.
    overwrite: bool


@dataclass
class Item:
    source: Path | None
    url: str = ""  # A YouTube or Instagram link: downloaded as MP3 first, everything saved in Downloads.
    start: float | None = None  # Part of the link to download, in seconds; None: from the start / to the end.
    end: float | None = None
    state: str = "queued"
    percent: int = 0
    seconds: float = 0.0
    midi: Path | None = None
    stem: Path | None = None
    error: str = ""
    notes_found: bool = True


class ConversionJob:
    """One conversion in a worker process, staged beside its destination."""

    def __init__(self, source, options, folder=None):
        self.options = options
        folder = folder or options.folder or source.parent
        self.destination = folder / f"{source.stem}.mid"
        self.stem_destination = folder / f"{source.stem} (piano).wav" if options.mode != "solo" and options.keep_stem else None
        self.events = SimpleQueue()
        self.log = deque(maxlen=18)
        self.started_at = monotonic()
        self.cancelled = False

        # Stage the results beside their destination so publication is an atomic move.
        self.stage = TemporaryDirectory(prefix=".piano-midi-", dir=folder)
        self.result = Path(self.stage.name) / "resultado.mid"
        self.stem_result = Path(self.stage.name) / "piano.wav"
        command = [python(), "-B", "-u", "-m", "piano_midi.conversion"]
        if options.mode != "solo":
            command.append(f"--{options.mode}")
            if options.high_quality:
                command.append("--high-quality")
            if self.stem_destination:
                command.extend(("--stem", str(self.stem_result)))
        command.extend((str(source), str(self.result)))
        try:
            self.process = subprocess.Popen(
                command, cwd=PROJECT,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                encoding="utf-8", errors="replace",
                env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                creationflags=HIDDEN_PROCESS,
            )
        except OSError:
            self.stage.cleanup()
            raise
        Thread(target=self._read_worker, daemon=True).start()

    def _read_worker(self):
        with self.process.stdout as output:
            for line in output:
                line = line.strip()
                if line.startswith("PIANO_STATUS "):
                    self.events.put(("status", line.removeprefix("PIANO_STATUS ")))
                elif line.startswith("PIANO_PROGRESS "):
                    try:
                        self.events.put(("progress", int(line.removeprefix("PIANO_PROGRESS "))))
                    except ValueError:
                        pass
                elif line.startswith("PIANO_ERROR "):
                    self.events.put(("error", line.removeprefix("PIANO_ERROR ")))
                elif line:
                    self.log.append(line)
        self.events.put(("done", self.process.wait()))

    def cancel(self):
        self.cancelled = True
        if self.process.poll() is None:
            # End the whole tree: the worker may be running FFmpeg.
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(self.process.pid)],
                capture_output=True, creationflags=HIDDEN_PROCESS, check=False,
            )
            if self.process.poll() is None:
                self.process.terminate()

    def _move(self, staged, destination):
        if self.options.overwrite:
            staged.replace(destination)
            return destination
        destination = free_path(destination)
        try:
            staged.rename(destination)  # Fails on Windows if the name was taken meanwhile.
        except FileExistsError:
            destination = free_path(destination)
            staged.rename(destination)
        return destination

    def publish(self):
        midi = self._move(self.result, self.destination)
        stem = None
        if self.stem_destination and self.stem_result.exists():
            stem = self._move(self.stem_result, self.stem_destination)
        return midi, stem


class DownloadJob:
    """Downloads a link as MP3 into the Downloads folder in a worker process."""

    def __init__(self, url, folder, start=None, end=None):
        self.events = SimpleQueue()
        self.log = deque(maxlen=18)
        self.started_at = monotonic()
        self.cancelled = False
        self.file = None
        command = [python(), "-B", "-u", "-m", "piano_midi.download", url, str(folder)]
        if start is not None:
            command.extend(("--start", str(start)))
        if end is not None:
            command.extend(("--end", str(end)))
        self.process = subprocess.Popen(
            command, cwd=PROJECT,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            encoding="utf-8", errors="replace",
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            creationflags=HIDDEN_PROCESS,
        )
        Thread(target=self._read_worker, daemon=True).start()

    def _read_worker(self):
        with self.process.stdout as output:
            for line in output:
                line = line.strip()
                if line.startswith("PIANO_FILE "):
                    self.file = Path(line.removeprefix("PIANO_FILE "))
                elif line.startswith("PIANO_STATUS "):
                    self.events.put(("status", line.removeprefix("PIANO_STATUS ")))
                elif line.startswith("PIANO_PROGRESS "):
                    try:
                        self.events.put(("progress", int(line.removeprefix("PIANO_PROGRESS "))))
                    except ValueError:
                        pass
                elif line.startswith("PIANO_ERROR "):
                    self.events.put(("error", line.removeprefix("PIANO_ERROR ")))
                elif line:
                    self.log.append(line)
        self.events.put(("done", self.process.wait()))

    cancel = ConversionJob.cancel


class ConverterApp:
    def __init__(self, root):
        self.root = root
        self.settings = Settings("convertidor")
        self.items = {}
        self.batch = []
        self.job = None
        self.current = None
        self.options = None
        self.closing = False
        self.batch_started = 0.0
        self.stage_text = ""
        self.worker_error = ""

        saved = self.settings
        mode = saved.get("modo", "solo")
        self.mode = tk.StringVar(value=mode if mode in ("solo", "hybrid", "mixed") else "solo")
        self.high_quality = tk.BooleanVar(value=saved.get("calidad_alta", False))
        self.keep_stem = tk.BooleanVar(value=saved.get("guardar_piano", False))
        self.output = tk.StringVar(value=saved.get("destino", "junto"))
        self.folder = saved.folder("carpeta_destino", None)
        self.overwrite = tk.BooleanVar(value=saved.get("reemplazar", False))
        self.folder_text = tk.StringVar()
        self.status_text = tk.StringVar(value="Agrega audios para empezar.")
        self.time_text = tk.StringVar()
        self.clip = tk.BooleanVar(value=False)
        self.clip_start = tk.StringVar()
        self.clip_end = tk.StringVar()

        self._build()
        self._refresh_options()
        enable_file_drop(root, self.add_files)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(100, self._poll)

    # Layout

    def _build(self):
        body = ttk.Frame(self.root, padding=(20, 14, 20, 16))
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(1, weight=1)

        heading = ttk.Frame(body)
        heading.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        heading.columnconfigure(0, weight=1)
        ttk.Label(heading, text=TITLE, style="Heading.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(
            heading, text="MP3, WAV, FLAC, M4A, OGG y más, también el audio de vídeos.", style="Muted.TLabel",
        ).grid(row=1, column=0, sticky="w")
        ttk.Button(heading, text="Agregar audios…", command=self.choose_files).grid(row=0, column=1, rowspan=2)

        link = ttk.Frame(heading)
        link.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        link.columnconfigure(1, weight=1)
        ttk.Label(link, text="Enlaces").grid(row=0, column=0, padx=(0, 10))
        self.link_box = tk.Text(
            link, height=1, width=20, wrap="none", undo=True, font=("Segoe UI", 10), foreground=INK,
            background=PANEL, insertbackground=INK,
            relief="flat", borderwidth=0, padx=6, pady=6,
            highlightthickness=1, highlightbackground=BORDER, highlightcolor=ACCENT,
        )
        self.link_box.grid(row=0, column=1, sticky="ew")
        self.link_box.bind("<Return>", self._link_return)
        self.link_box.bind("<Shift-Return>", lambda event: None)  # A new line, as usual.
        self.link_box.bind("<Tab>", self._link_tab)
        self.link_box.bind("<<Modified>>", self._fit_link_box)
        ttk.Button(link, text="Descargar y convertir", command=self.add_links).grid(row=0, column=2, padx=(8, 0))
        ttk.Label(
            link, text="Pega uno o varios enlaces de YouTube o Instagram. Se procesan en orden y se guardan en Descargas.",
            style="Hint.TLabel",
        ).grid(row=1, column=1, sticky="w", pady=(3, 0))
        ttk.Checkbutton(
            link, text="Descarga avanzada", variable=self.clip, command=self._refresh_clip,
        ).grid(row=1, column=2, sticky="e", pady=(3, 0))

        # Advanced download: only a part of the link, from one time to another.
        self.clip_frame = ttk.Frame(link)
        ttk.Label(self.clip_frame, text="Descargar solo desde").pack(side="left")
        start = ttk.Entry(self.clip_frame, textvariable=self.clip_start, width=9, font=("Segoe UI", 10))
        start.pack(side="left", padx=6, ipady=2)
        ttk.Label(self.clip_frame, text="hasta").pack(side="left")
        end = ttk.Entry(self.clip_frame, textvariable=self.clip_end, width=9, font=("Segoe UI", 10))
        end.pack(side="left", padx=6, ipady=2)
        ttk.Label(
            self.clip_frame, text="minuto:segundo, p. ej. 1:30 hasta 3:05. Vacío: desde el inicio o hasta el final.",
            style="Hint.TLabel",
        ).pack(side="left", padx=(4, 0))
        for entry in (start, end):
            entry.bind("<Return>", lambda event: self.add_links())
        self.link_frame = link

        queue = ttk.Frame(body)
        queue.grid(row=1, column=0, sticky="nsew")
        queue.columnconfigure(0, weight=1)
        queue.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(queue, columns=("state", "time"), selectmode="extended")
        self.tree.heading("#0", text="Archivo", anchor="w")
        self.tree.heading("state", text="Estado", anchor="w")
        self.tree.heading("time", text="Tiempo", anchor="e")
        self.tree.column("#0", width=380, stretch=True)
        self.tree.column("state", width=310, stretch=False)
        self.tree.column("time", width=70, stretch=False, anchor="e")
        self.tree.tag_configure("done", foreground=GOOD)
        self.tree.tag_configure("error", foreground=BAD)
        self.tree.tag_configure("cancelled", foreground=MUTED)
        self.tree.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(queue, orient="vertical", command=self.tree.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.bind("<Double-1>", lambda event: self.open_selected())
        self.tree.bind("<Return>", lambda event: self.open_selected())
        self.tree.bind("<Delete>", lambda event: self.remove_selected())
        self.tree.bind("<Button-3>", self._show_menu)
        self.tree.bind("<<TreeviewSelect>>", lambda event: self._refresh_buttons())
        self.empty_hint = tk.Label(
            self.tree, text="Arrastra aquí tus archivos de audio\no pulsa «Agregar audios…»",
            background=PANEL, foreground=MUTED, font=("Segoe UI", 12),
        )

        actions = ttk.Frame(body)
        actions.grid(row=2, column=0, sticky="ew", pady=(8, 10))
        actions.columnconfigure(2, weight=1)
        self.remove_button = ttk.Button(actions, text="Quitar", style="Small.TButton", command=self.remove_selected)
        self.remove_button.grid(row=0, column=0, padx=(0, 6))
        self.clear_button = ttk.Button(
            actions, text="Quitar terminados", style="Small.TButton", command=self.remove_finished,
        )
        self.clear_button.grid(row=0, column=1)
        self.player_button = ttk.Button(
            actions, text="Abrir en el reproductor", style="Small.TButton", command=self.open_selected,
        )
        self.player_button.grid(row=0, column=3, padx=(0, 6))
        self.folder_button = ttk.Button(
            actions, text="Mostrar en la carpeta", style="Small.TButton", command=self.show_selected,
        )
        self.folder_button.grid(row=0, column=4)

        options = ttk.LabelFrame(body, text=" Opciones ", padding=(12, 6, 12, 8))
        options.grid(row=3, column=0, sticky="ew")
        options.columnconfigure(1, weight=1)

        ttk.Label(options, text="Tipo de audio").grid(row=0, column=0, sticky="w", padx=(0, 16))
        kinds = ttk.Frame(options)
        kinds.grid(row=0, column=1, sticky="w")
        self.option_widgets = []
        for text, value in (
            ("Piano solo", "solo"),
            ("Canción: quitar la voz (recomendado)", "hybrid"),
            ("Canción: solo el piano separado", "mixed"),
        ):
            button = ttk.Radiobutton(
                kinds, text=text, variable=self.mode, value=value, command=self._refresh_options,
            )
            button.pack(side="left", padx=(0, 16))
            self.option_widgets.append(button)
        self.mode_hint = ttk.Label(options, style="Hint.TLabel")
        self.mode_hint.grid(row=1, column=1, sticky="w", pady=(0, 6))

        ttk.Label(options, text="Separación").grid(row=2, column=0, sticky="w", padx=(0, 16))
        separation = ttk.Frame(options)
        separation.grid(row=2, column=1, sticky="w")
        self.quality_check = ttk.Checkbutton(
            separation, text="Calidad alta (más lenta)", variable=self.high_quality, command=self._save_options,
        )
        self.quality_check.pack(side="left", padx=(0, 18))
        self.stem_check = ttk.Checkbutton(
            separation, text="Guardar también el piano separado (WAV)", variable=self.keep_stem,
            command=self._save_options,
        )
        self.stem_check.pack(side="left")

        ttk.Label(options, text="Guardar en").grid(row=3, column=0, sticky="w", padx=(0, 16))
        output = ttk.Frame(options)
        output.grid(row=3, column=1, sticky="ew")
        output.columnconfigure(3, weight=1)
        beside = ttk.Radiobutton(
            output, text="Junto a cada audio", variable=self.output, value="junto", command=self._refresh_options,
        )
        beside.grid(row=0, column=0, padx=(0, 18))
        elsewhere = ttk.Radiobutton(
            output, text="Esta carpeta:", variable=self.output, value="carpeta", command=self._pick_if_missing,
        )
        elsewhere.grid(row=0, column=1, padx=(0, 6))
        self.change_folder = ttk.Button(output, text="Cambiar…", style="Small.TButton", command=self.choose_folder)
        self.change_folder.grid(row=0, column=2, padx=(0, 8))
        ttk.Label(output, textvariable=self.folder_text, style="Muted.TLabel", width=10).grid(
            row=0, column=3, sticky="ew",
        )
        overwrite = ttk.Checkbutton(
            options, text="Reemplazar los MIDI que ya existan con el mismo nombre",
            variable=self.overwrite, command=self._save_options,
        )
        overwrite.grid(row=4, column=1, sticky="w")
        self.option_widgets += [beside, elsewhere, self.change_folder, overwrite]

        progress = ttk.Frame(body)
        progress.grid(row=4, column=0, sticky="ew", pady=(12, 0))
        progress.columnconfigure(0, weight=1)
        ttk.Label(progress, textvariable=self.status_text, width=20).grid(row=0, column=0, sticky="ew")
        ttk.Label(progress, textvariable=self.time_text, style="Time.TLabel").grid(row=0, column=1, padx=(8, 0))
        self.progress_bar = ttk.Progressbar(progress, mode="determinate", maximum=100)
        self.progress_bar.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(5, 0))
        self.cancel_button = ttk.Button(progress, text="Cancelar", command=self.cancel)
        self.cancel_button.grid(row=0, column=2, rowspan=2, padx=(12, 0))
        self.convert_button = ttk.Button(progress, text="Convertir", style="Accent.TButton", command=self.start)
        self.convert_button.grid(row=0, column=3, rowspan=2, padx=(8, 0))

        self.root.bind("<Control-o>", lambda event: self.choose_files())
        self._refresh_buttons()

    # Options

    def _refresh_options(self):
        mixed = self.mode.get() != "solo"
        running = self.job is not None
        self.mode_hint.configure(text={
            "solo": "Transcribe la grabación entera. Para piano solo, sin voz ni otros instrumentos.",
            "hybrid": "Quita la voz de la grabación y transcribe todo lo demás. Tarda el doble.",
            "mixed": "Separa el piano y transcribe solo eso. Puede perder notas si el piano suena flojo.",
        }[self.mode.get()])
        for widget in (self.quality_check, self.stem_check):
            widget.state(["!disabled" if mixed and not running else "disabled"])
        for widget in self.option_widgets:
            widget.state(["disabled" if running else "!disabled"])
        if self.output.get() == "carpeta" and self.folder:
            self.folder_text.set(str(self.folder))
        else:
            self.folder_text.set("")
        self._save_options()

    def _save_options(self):
        self.settings.update({
            "modo": self.mode.get(), "calidad_alta": self.high_quality.get(),
            "guardar_piano": self.keep_stem.get(), "destino": self.output.get(),
            "carpeta_destino": str(self.folder) if self.folder else "", "reemplazar": self.overwrite.get(),
        })
        self.settings.save()

    def _pick_if_missing(self):
        if not self.folder:
            self.choose_folder()
        self._refresh_options()

    def choose_folder(self):
        selected = filedialog.askdirectory(
            parent=self.root, title="Carpeta para los MIDI", initialdir=self.folder or PROJECT.parent,
        )
        if selected:
            self.folder = Path(selected)
            self.output.set("carpeta")
        elif not self.folder:
            self.output.set("junto")
        self._refresh_options()

    def _snapshot(self):
        folder = self.folder if self.output.get() == "carpeta" else None
        return Options(
            mode=self.mode.get(), high_quality=self.high_quality.get(),
            keep_stem=self.keep_stem.get(), folder=folder, overwrite=self.overwrite.get(),
        )

    # Queue

    def choose_files(self):
        patterns = " ".join(f"*{ext}" for ext in AUDIO_EXTENSIONS)
        selected = filedialog.askopenfilenames(
            parent=self.root, title="Agregar audios",
            initialdir=self.settings.folder("carpeta_audio", PROJECT.parent),
            filetypes=[("Audio o vídeo", patterns), ("Todos los archivos", "*.*")],
        )
        if selected:
            self.add_files([Path(path) for path in selected])

    def _refresh_clip(self):
        if self.clip.get():
            self.clip_frame.grid(row=2, column=1, columnspan=2, sticky="w", pady=(6, 0))
        else:
            self.clip_frame.grid_forget()

    def _clip_range(self):
        """(start, end) in seconds for an advanced download, None for the whole link; False if invalid."""
        if not self.clip.get():
            return None
        try:
            start, end = parse_time(self.clip_start.get()), parse_time(self.clip_end.get())
        except ValueError:
            self._error("Escribe los tiempos como minuto:segundo, por ejemplo 1:30, o solo segundos, como 90.")
            return False
        if start == 0:
            start = None
        if start is None and end is None:
            return None
        if end is not None and end <= (start or 0):
            self._error("El tiempo «hasta» debe ser mayor que el tiempo «desde».")
            return False
        return start, end

    def _link_return(self, event):
        self.add_links()
        return "break"  # Without adding a line.

    def _link_tab(self, event):
        event.widget.tk_focusNext().focus_set()
        return "break"

    def _fit_link_box(self, event=None):
        lines = int(self.link_box.index("end-1c").split(".")[0])
        self.link_box.configure(height=min(lines, LINK_ROWS))
        self.link_box.edit_modified(False)  # So the next change is notified too.

    def _set_links(self, text):
        self.link_box.delete("1.0", "end")
        self.link_box.insert("1.0", text)

    def add_links(self):
        """Queue every link in the box (or in the clipboard, if it is empty), in the order they appear."""
        text = self.link_box.get("1.0", "end").strip()
        if not text:
            try:
                text = self.root.clipboard_get()
            except tk.TclError:
                text = ""
        links = find_links(text)
        supported = [url for url in links if looks_supported(url)]
        if not supported:
            self._error("Pega enlaces de YouTube (youtube.com, youtu.be) o de Instagram (instagram.com).")
            return
        clip = self._clip_range()
        if clip is False:
            return
        for url in supported:
            self._queue_link(url, clip)
        rejected = [url for url in links if url not in supported]
        self._set_links("\n".join(rejected))
        self._refresh_buttons()
        if not self.job:
            self.start()
        if rejected:
            self._error(
                f"Agregué {len(supported)} enlace(s). Estos no son de YouTube ni de Instagram "
                "y siguen en el campo:\n\n" + "\n".join(rejected)
            )

    def _queue_link(self, url, clip):
        start, end = clip or (None, None)
        if any(
            item.url == url and (item.start, item.end) == (start, end)
            and item.state in ("queued", "downloading", "running")
            for item in self.items.values()
        ):
            return
        text = f"{url}  ({clip_label(start, end)})" if clip else url
        item_id = self.tree.insert("", "end", text=text, values=(STATE_TEXT["queued"], ""))
        self.items[item_id] = Item(None, url=url, start=start, end=end)
        if self.job:
            self.batch.append(item_id)

    def add_files(self, paths):
        added, skipped = 0, []
        queued = {item.source for item in self.items.values() if item.state in ("queued", "running")}
        for path in paths:
            if path.is_dir():
                children = sorted(p for p in path.iterdir() if p.suffix.lower() in AUDIO_EXTENSIONS)
                paths.extend(children)
                continue
            if path.suffix.lower() not in AUDIO_EXTENSIONS or not path.is_file():
                skipped.append(path.name)
                continue
            if path in queued:
                continue
            queued.add(path)
            item_id = self.tree.insert("", "end", text=path.name, values=(STATE_TEXT["queued"], ""))
            self.items[item_id] = Item(path)
            if self.job:
                self.batch.append(item_id)
            added += 1
        if added:
            self.settings["carpeta_audio"] = str(paths[0].parent if paths[0].is_file() else paths[0])
            self.settings.save()
            if not self.job:
                self.status_text.set(f"{self._count('queued')} en cola. Pulsa «Convertir».")
        if skipped:
            names = ", ".join(skipped[:4]) + ("…" if len(skipped) > 4 else "")
            self.status_text.set(f"Omití {len(skipped)} archivo(s) que no son audio: {names}")
        self._refresh_buttons()

    def _count(self, state):
        return sum(1 for item in self.items.values() if item.state == state)

    def _selected(self):
        return [item_id for item_id in self.tree.selection() if item_id in self.items]

    def remove_selected(self):
        for item_id in self._selected():
            if self.items[item_id].state not in ("running", "downloading"):
                self._forget(item_id)
        self._refresh_buttons()

    def remove_finished(self):
        for item_id, item in list(self.items.items()):
            if item.state in ("done", "error", "cancelled"):
                self._forget(item_id)
        self._refresh_buttons()

    def _forget(self, item_id):
        self.tree.delete(item_id)
        del self.items[item_id]
        if item_id in self.batch:
            self.batch.remove(item_id)

    def _show_item(self, item_id):
        item = self.items[item_id]
        text = STATE_TEXT[item.state]
        if item.state in ("running", "downloading"):
            text = f"{self.stage_text or text} {item.percent} %" if item.percent else (self.stage_text or text)
        elif item.state == "done":
            text = "Listo" if item.notes_found else "Listo, sin notas detectadas"
            if item.stem:
                text += " + piano WAV"
        elif item.state == "error":
            text = "Error (doble clic para ver)"
        self.tree.item(
            item_id, values=(text, clock_text(item.seconds) if item.seconds else ""), tags=(item.state,),
        )

    def _refresh_buttons(self):
        if self.items:
            self.empty_hint.place_forget()
        else:
            self.empty_hint.place(relx=.5, rely=.55, anchor="center")
        selected = [self.items[i] for i in self._selected()]
        finished = any(item.state == "done" for item in selected)
        self.player_button.state(["!disabled" if finished else "disabled"])
        self.folder_button.state(["!disabled" if finished else "disabled"])
        removable = any(item.state not in ("running", "downloading") for item in selected)
        self.remove_button.state(["!disabled" if removable else "disabled"])
        has_finished = any(item.state in ("done", "error", "cancelled") for item in self.items.values())
        self.clear_button.state(["!disabled" if has_finished else "disabled"])
        has_queue = self._count("queued") > 0
        self.convert_button.state(["!disabled" if has_queue and not self.job else "disabled"])
        waiting = self._count("queued") if not self.job else 0
        self.convert_button.configure(text=f"Convertir ({waiting})" if waiting > 1 else "Convertir")
        self.cancel_button.state(["!disabled" if self.job else "disabled"])
        if self.job:
            self.cancel_button.grid()
        else:
            self.cancel_button.grid_remove()

    def _show_menu(self, event):
        """Right click: the actions of the row under the pointer."""
        row = self.tree.identify_row(event.y)
        if not row:
            return
        if row not in self.tree.selection():
            self.tree.selection_set(row)
        self.tree.focus(row)
        self._refresh_buttons()
        menu = tk.Menu(
            self.root, tearoff=False, background=PANEL_HI, foreground=INK, activebackground=ACCENT,
            activeforeground=WINDOW, borderwidth=0, font=("Segoe UI", 10),
        )
        for label, button in (
            ("Abrir en el reproductor", self.player_button),
            ("Mostrar en la carpeta", self.folder_button),
            ("Quitar de la lista", self.remove_button),
        ):
            state = "disabled" if button.instate(["disabled"]) else "normal"
            menu.add_command(label=label, command=button.invoke, state=state)
        if self.items[row].state == "error":
            menu.add_command(label="Ver el error", command=self.open_selected)
        menu.tk_popup(event.x_root, event.y_root)

    # Results

    def open_selected(self):
        for item_id in self._selected():
            item = self.items[item_id]
            if item.state == "error":
                name = item.source.name if item.source else item.url
                self._error(f"No pude convertir «{name}».\n\n{item.error}")
                return
            if item.state == "done" and item.midi and item.midi.exists():
                subprocess.Popen(
                    [pythonw(), "-B", "-m", "piano_midi.player_app", str(item.midi)], cwd=PROJECT,
                )
                return

    def show_selected(self):
        for item_id in self._selected():
            item = self.items[item_id]
            if item.state == "done" and item.midi and item.midi.exists():
                subprocess.Popen(["explorer", "/select,", str(item.midi)])
                return

    # Conversion

    def start(self):
        if self.job or not self._count("queued"):
            return
        needs_folder = any(item.state == "queued" and not item.url for item in self.items.values())
        if needs_folder and self.output.get() == "carpeta" and not (self.folder and self.folder.is_dir()):
            self.choose_folder()
            if not self.folder:
                return
        self.options = self._snapshot()
        self.batch = [item_id for item_id, item in self.items.items() if item.state == "queued"]
        self.batch_started = monotonic()
        self._start_next()

    def _start_next(self):
        next_id = next((i for i in self.batch if self.items.get(i) and self.items[i].state == "queued"), None)
        if next_id is None:
            self._finish_batch()
            return
        item = self.items[next_id]
        self.stage_text = ""
        self.worker_error = ""
        try:
            if item.url and item.source is None:
                self.job = DownloadJob(item.url, downloads_folder(), item.start, item.end)
            else:
                self.job = ConversionJob(item.source, self.options, downloads_folder() if item.url else None)
        except OSError as exc:
            item.state, item.error = "error", f"No pude iniciar la conversión. {exc}"
            self._show_item(next_id)
            self.root.after(0, self._start_next)
            return
        self.current = next_id
        item.state = "downloading" if isinstance(self.job, DownloadJob) else "running"
        item.percent = 0
        self._show_item(next_id)
        self.tree.see(next_id)
        self._refresh_options()
        self._refresh_buttons()

    def cancel(self):
        if not self.job:
            return
        # Cancel the running file and everything still waiting in this batch.
        for item_id in self.batch:
            item = self.items.get(item_id)
            if item and item.state == "queued":
                item.state = "cancelled"
                self._show_item(item_id)
        self.job.cancel()
        self.cancel_button.state(["disabled"])
        self.status_text.set("Cancelando…")

    def _poll(self):
        if self.job:
            self._poll_job()
        if self.closing and not self.job:
            self.root.destroy()
            return
        self.root.after(100, self._poll)

    def _poll_job(self):
        job, item_id = self.job, self.current
        item = self.items[item_id]
        item.seconds = monotonic() - job.started_at
        while True:
            try:
                kind, value = job.events.get_nowait()
            except Empty:
                break
            if kind == "done":
                self._finish_job(job, item_id, value)
                return
            if kind == "error":
                self.worker_error = value
            elif kind == "status" and not job.cancelled:
                self.stage_text = value
            elif kind == "progress" and not job.cancelled:
                item.percent = value
        self._show_item(item_id)
        self._show_batch_progress()

    def _show_batch_progress(self):
        total = len(self.batch) or 1
        finished = sum(1 for i in self.batch if self.items.get(i) and self.items[i].state != "queued"
                       and i != self.current)
        item = self.items.get(self.current)
        fraction = (finished + (item.percent / 100 if item else 0)) / total
        self.progress_bar.configure(value=fraction * 100)
        position = min(finished + 1, total)
        name = (item.source.name if item.source else item.url) if item else ""
        self.status_text.set(f"Archivo {position} de {total}: {name}")
        elapsed = monotonic() - self.batch_started
        remaining = ""
        if fraction >= .03:
            remaining = f" · quedan ~{clock_text(elapsed * (1 - fraction) / fraction)}"
        self.time_text.set(f"{clock_text(elapsed)}{remaining}")

    def _finish_job(self, job, item_id, exit_code):
        self.job = None
        self.current = None
        item = self.items[item_id]
        if isinstance(job, DownloadJob):
            self._finish_download(job, item_id, exit_code)
            return
        try:
            if job.cancelled:
                item.state = "cancelled"
            elif exit_code:
                item.state = "error"
                item.error = self.worker_error or "\n".join(list(job.log)[-4:]) or "El proceso se detuvo."
            else:
                from .midi import Score

                item.notes_found = bool(Score(job.result).notes)
                item.midi, item.stem = job.publish()
                item.state = "done"
        except Exception as exc:  # A failed save must not stop the rest of the queue.
            item.state, item.error = "error", f"No pude guardar el resultado. {exc}"
        finally:
            job.stage.cleanup()
        self._show_item(item_id)
        if self.closing:
            return
        if job.cancelled:
            self._finish_batch()
        else:
            self._start_next()

    def _finish_download(self, job, item_id, exit_code):
        item = self.items[item_id]
        if job.cancelled:
            item.state = "cancelled"
        elif exit_code or not job.file or not job.file.is_file():
            item.state = "error"
            item.error = self.worker_error or "\n".join(list(job.log)[-4:]) or "La descarga se detuvo."
        else:
            # Downloaded: queue it again so the same batch converts it to MIDI next.
            item.source, item.state, item.percent = job.file, "queued", 0
            self.tree.item(item_id, text=job.file.name)
        self._show_item(item_id)
        if self.closing:
            return
        if job.cancelled:
            self._finish_batch()
        else:
            self._start_next()

    def _finish_batch(self):
        done = sum(1 for i in self.batch if self.items.get(i) and self.items[i].state == "done")
        failed = sum(1 for i in self.batch if self.items.get(i) and self.items[i].state == "error")
        total = len(self.batch)
        self.progress_bar.configure(value=100 if total and done == total else 0)
        message = f"Listo: {done} de {total} convertido(s)."
        if failed:
            message += f" {failed} con error (doble clic para ver)."
        if total and done < total and not failed:
            message = f"Detenido: {done} de {total} convertido(s)."
        self.status_text.set(message)
        if self.batch_started:
            self.time_text.set(clock_text(monotonic() - self.batch_started))
        self.batch = []
        self._refresh_options()
        self._refresh_buttons()
        if total:
            self._notify()

    def _notify(self):
        """Flash the taskbar button when the batch ends while the window is in the background."""
        self.root.bell()
        try:
            if self.root.focus_displayof() is None:
                hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
                ctypes.windll.user32.FlashWindow(hwnd, True)
        except (AttributeError, OSError, tk.TclError):
            pass

    def _error(self, message):
        messagebox.showerror(TITLE, message, parent=self.root)

    def close(self):
        if self.job:
            if not messagebox.askyesno(
                TITLE, "Hay una conversión en curso. ¿Cancelarla y salir?", parent=self.root,
            ):
                return
            self.closing = True
            self.root.withdraw()
            self.cancel()
            return
        self.root.destroy()


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    root = make_root(TITLE, 900, 740, 720, 620)
    dark_title_bar(root)
    root.state("zoomed")  # Always open maximized.
    app = ConverterApp(root)
    if argv:
        root.after(50, app.add_files, [Path(arg) for arg in argv])
    root.mainloop()


if __name__ == "__main__":
    main()

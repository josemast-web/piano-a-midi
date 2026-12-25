# Piano a MIDI

Dos programas de escritorio para Windows, escritos en Python:

- **Convertir a MIDI**: transcribe grabaciones de piano a MIDI con [Transkun](https://github.com/Yujia-Yan/Transkun). En canciones separa los instrumentos con [Demucs](https://github.com/facebookresearch/demucs) para quitar la voz. También descarga audio desde enlaces de YouTube o Instagram con yt-dlp.
- **Reproductor MIDI**: muestra el MIDI como notas que caen sobre un teclado de 88 teclas, con nombre del acorde, compases y repetición por tramos.

La guía de uso completa está en [LEEME.md](LEEME.md).

## Requisitos

- Windows
- [uv](https://docs.astral.sh/uv/) y [FFmpeg](https://ffmpeg.org/) en el PATH

## Instalación

```powershell
uv python install 3.11
uv sync
.\.venv\Scripts\python.exe -B -m piano_midi.conversion --prepare
```

El último comando descarga los pesos de Demucs en `.models/`. Las versiones de las dependencias están fijadas en `uv.lock` (PyTorch para CPU).

## Uso

```powershell
.\.venv\Scripts\pythonw.exe "Convertir a MIDI.pyw"
.\.venv\Scripts\pythonw.exe "Reproductor MIDI.pyw"
```

## Estructura

- `piano_midi/converter_app.py`, `conversion.py`: convertidor y proceso de conversión
- `piano_midi/player_app.py`, `widgets.py`, `midi.py`, `roll.py`, `audio.py`: reproductor
- `piano_midi/ui.py`, `settings.py`: estilo, arrastrar archivos y preferencias
- `iphone/index.html`: visualizador para iPhone, una sola página web sin dependencias que se abre en Safari
- `iphone/test_core.py`: comprueba que la página analiza los MIDI igual que el reproductor (necesita Node)

Las preferencias locales (`.ajustes-*.json`), el entorno `.venv`, Python embebido y los modelos no se versionan.

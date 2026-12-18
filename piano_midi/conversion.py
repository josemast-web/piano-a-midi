"""Convert a local audio file to piano MIDI in a separate process."""

import argparse
import math
from importlib.resources import files
import os
from pathlib import Path
import shutil
import subprocess
import sys
import traceback

PROJECT = Path(__file__).resolve().parent.parent
MODEL_NAME = "htdemucs_6s"
HIDDEN_PROCESS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# Anything FFmpeg can decode works; these are the formats offered in the converter.
AUDIO_EXTENSIONS = (
    ".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".opus", ".wma", ".aiff", ".aif",
    ".mp4", ".m4v", ".mov", ".mkv", ".webm",
)
# Share of the whole conversion taken by Demucs when the piano is separated first.
# Measured on a 6:16 song: Demucs 225 s, Transkun 219 s, so about half each.
SEPARATION_SHARE = .5
# Hybrid mode drops a note when, at its pitch and onset, the separated voice is
# louder than all the separated instruments together. Calibrated on a 6:16 song:
# it removed 20 % of the notes, almost all on the sung melody, and only 5 % of
# them also appeared when transcribing the separated piano alone (24 % of the kept).
VOCAL_LIMIT = .5
INSTRUMENT_STEMS = ("piano", "guitar", "other", "bass")
ENERGY_RATE = 22050
ENERGY_HOP = 441  # 20 ms
ENERGY_FFT = 4096


class ConversionError(Exception):
    """An error that the application can show directly."""


def status(message):
    print(f"PIANO_STATUS {message}", flush=True)


def info(message):
    """A short result the converter shows beside the finished file."""
    print(f"PIANO_INFO {message}", flush=True)


class Progress:
    """Maps a stage's fraction into its share of the conversion; reports whole percents."""

    def __init__(self, start=0.0, end=1.0):
        self.start = start
        self.end = end
        self.percent = -1

    def __call__(self, fraction):
        fraction = min(1.0, max(0.0, fraction))
        percent = int((self.start + (self.end - self.start) * fraction) * 100)
        if percent > self.percent:
            self.percent = percent
            print(f"PIANO_PROGRESS {percent}", flush=True)


def configure_models(*, download=False):
    os.environ["HF_HOME"] = str(PROJECT / ".models")
    os.environ["HF_HUB_OFFLINE"] = "0" if download else "1"
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

    import torch

    torch.set_num_threads(min(6, os.cpu_count() or 1))
    torch.set_num_interop_threads(1)
    return torch


def ffmpeg_path():
    installed = shutil.which("ffmpeg")
    if installed:
        return installed
    known_path = Path(r"C:\ffmpeg\bin\ffmpeg.exe")
    if known_path.is_file():
        return str(known_path)
    raise ConversionError("No se encontró FFmpeg para leer el MP3.")


def read_audio(source, sample_rate):
    import numpy as np

    decoded = subprocess.run(
        [
            ffmpeg_path(), "-nostdin", "-hide_banner", "-v", "error",
            "-i", str(source), "-map", "0:a:0", "-vn",
            "-ar", str(sample_rate), "-ac", "2", "-f", "f32le", "pipe:1",
        ],
        capture_output=True,
        creationflags=HIDDEN_PROCESS,
        check=False,
    )
    if decoded.returncode or not decoded.stdout:
        detail = decoded.stderr.decode("utf-8", errors="replace").strip()
        raise ConversionError(f"No pude leer el audio. {detail}".rstrip())
    return np.frombuffer(decoded.stdout, dtype="<f4").reshape(-1, 2).copy()


def make_separator(shifts=1):
    from demucs.api import Separator

    return Separator(model=MODEL_NAME, device="cpu", jobs=0, shifts=shifts)


def separation_progress(separator, report):
    """Turn Demucs chunk callbacks into one fraction for the whole separation."""
    models = getattr(separator.model, "models", [separator.model])
    segment = max(float(model.segment) for model in models)
    stride = (1 - separator._overlap) * segment * separator.samplerate
    shifts = max(1, separator._shifts)

    def callback(info):
        if info.get("state") != "end" or not info.get("audio_length"):
            return
        done_in_pass = min(1.0, (info["segment_offset"] + stride) / info["audio_length"])
        passes = info.get("models", 1) * shifts
        current = info.get("model_idx_in_bag", 0) * shifts + info.get("shift_idx", 0)
        report((current + done_in_pass) / passes)

    return callback


def write_wav(destination, audio, sample_rate):
    """Encode float stereo samples as a 16-bit WAV with FFmpeg."""
    import numpy as np

    samples = np.ascontiguousarray(audio, dtype="<f4")
    encoded = subprocess.run(
        [
            ffmpeg_path(), "-nostdin", "-hide_banner", "-v", "error", "-y",
            "-f", "f32le", "-ar", str(sample_rate), "-ac", str(samples.shape[1]), "-i", "pipe:0",
            "-c:a", "pcm_s16le", str(destination),
        ],
        input=samples.tobytes(), capture_output=True, creationflags=HIDDEN_PROCESS, check=False,
    )
    if encoded.returncode:
        detail = encoded.stderr.decode("utf-8", errors="replace").strip()
        raise ConversionError(f"No pude guardar el piano separado. {detail}".rstrip())


def separate(source, torch, shifts, *, energies=False):
    """Run Demucs. Returns the piano stem, its sample rate and, when asked, the
    per-pitch energy of each stem the hybrid mode compares."""
    status("Cargando el modelo de separación…")
    separator = make_separator(shifts)
    separator.update_parameter(
        callback=separation_progress(separator, Progress(0, SEPARATION_SHARE)),
    )
    status("Leyendo el audio…")
    audio = read_audio(source, separator.samplerate)
    status("Separando los instrumentos con Demucs…")
    with torch.inference_mode():
        _, stems = separator.separate_tensor(torch.from_numpy(audio.T))
    del audio
    piano = stems["piano"].transpose(0, 1).contiguous().numpy()
    pitch_energies = None
    if energies:
        import soxr

        status("Analizando qué instrumento suena en cada nota…")
        pitch_energies = {}
        for name in ("vocals", *INSTRUMENT_STEMS):
            mono = stems.pop(name).mean(0).numpy()
            pitch_energies[name] = pitch_energy(soxr.resample(mono, separator.samplerate, ENERGY_RATE))
    return piano, separator.samplerate, pitch_energies


def pitch_energy(mono):
    """88 rows (A0–C8) by 20 ms frames: magnitude at each pitch and its 2nd and 3rd
    harmonics, weighted 1, 1/2 and 1/3."""
    import numpy as np

    freqs = np.fft.rfftfreq(ENERGY_FFT, 1 / ENERGY_RATE)
    bands = []
    for pitch in range(21, 109):
        rows = []
        for harmonic, weight in ((1, 1.0), (2, .5), (3, .33)):
            frequency = 440 * 2 ** ((pitch - 69) / 12) * harmonic
            if frequency * 2 ** (.5 / 12) >= ENERGY_RATE / 2:
                continue
            low, high = np.searchsorted(freqs, [frequency * 2 ** (-.5 / 12), frequency * 2 ** (.5 / 12)])
            rows.append((low, max(high, low + 1), weight))
        bands.append(rows)

    window = np.hanning(ENERGY_FFT).astype(np.float32)
    padded = np.pad(mono.astype(np.float32), (ENERGY_FFT // 2, ENERGY_FFT // 2))
    frames = 1 + (len(padded) - ENERGY_FFT) // ENERGY_HOP
    energy = np.zeros((88, frames), np.float32)
    for first in range(0, frames, 2000):  # In blocks, to keep memory small.
        starts = np.arange(first, min(frames, first + 2000)) * ENERGY_HOP
        block = np.stack([padded[start:start + ENERGY_FFT] for start in starts]) * window
        spectrum = np.abs(np.fft.rfft(block, axis=1)).T
        for row, harmonics in enumerate(bands):
            energy[row, first:first + len(starts)] = sum(
                weight * spectrum[low:high].max(0) for low, high, weight in harmonics
            )
    return energy


def without_voice(notes, energies):
    """Drop the notes the singer produced; keep everything else, pedals included."""
    kept = []
    for note in notes:
        if note.pitch <= 0 or not 21 <= note.pitch <= 108:
            kept.append(note)
            continue
        first = int(note.start * ENERGY_RATE / ENERGY_HOP)
        last = max(first + 1, int(min(note.end, note.start + .15) * ENERGY_RATE / ENERGY_HOP) + 1)
        row = note.pitch - 21
        voice = float(energies["vocals"][row, first:last].mean()) if first < energies["vocals"].shape[1] else 0.0
        instruments = sum(
            float(energies[name][row, first:last].mean()) for name in INSTRUMENT_STEMS
            if first < energies[name].shape[1]
        )
        if voice <= VOCAL_LIMIT * (voice + instruments) or voice + instruments == 0:
            kept.append(note)
    return kept


def load_transkun(torch):
    import moduleconf

    pretrained = files("transkun").joinpath("pretrained")
    model_info = moduleconf.parseFromFile(str(pretrained.joinpath("2.0.conf")))["Model"]
    checkpoint = torch.load(
        str(pretrained.joinpath("2.0.pt")), map_location="cpu", weights_only=True
    )
    model = model_info.module.TransKun(conf=model_info.config)
    state_dict = checkpoint.get("best_state_dict")
    if state_dict is None:
        state_dict = checkpoint["state_dict"]
    # Strict, so a damaged or mismatched checkpoint fails instead of transcribing badly.
    model.load_state_dict(state_dict, strict=True)
    return model.eval()


def report_transcription(model, samples, report):
    """Count the segments Transkun transcribes; it has no progress hook of its own."""
    step_seconds = model.segmentHopSizeInSecond
    segment_seconds = model.segmentSizeInSecond
    padding = 2 * math.ceil((segment_seconds - step_seconds) * model.fs)
    step = math.ceil(step_seconds * model.fs / model.hopSize) * model.hopSize
    total = max(1, math.ceil((samples + padding) / step))
    transcribe_frames = model.transcribeFrames
    done = 0

    def counted(*args, **kwargs):
        nonlocal done
        result = transcribe_frames(*args, **kwargs)
        done += 1
        report(done / total)
        return result

    model.transcribeFrames = counted


def convert(source, destination, *, mode="solo", stem=None, shifts=1):
    """mode: "solo" transcribes the recording; "mixed" transcribes the separated
    piano; "hybrid" transcribes the recording and drops the notes of the voice."""
    torch = configure_models()

    energies = None
    if mode in ("mixed", "hybrid"):
        piano, sample_rate, energies = separate(source, torch, shifts, energies=mode == "hybrid")
        if stem is not None:
            status("Guardando el piano separado…")
            write_wav(stem, piano, sample_rate)
    status("Cargando Transkun…")
    model = load_transkun(torch)

    if mode == "mixed":
        audio = piano
        if sample_rate != model.fs:
            import soxr

            audio = soxr.resample(audio, sample_rate, model.fs)
    else:
        status("Leyendo el audio…")
        audio = read_audio(source, model.fs)

    from transkun.Data import writeMidi

    status("Transcribiendo las notas de piano…")
    report_transcription(model, len(audio), Progress(0 if mode == "solo" else SEPARATION_SHARE, 1))
    with torch.inference_mode():
        notes = model.transcribe(torch.from_numpy(audio), discardSecondHalf=False)

    if energies is not None:
        status("Quitando las notas de la voz…")
        before = sum(1 for note in notes if note.pitch > 0)
        notes = without_voice(notes, energies)
        removed = before - sum(1 for note in notes if note.pitch > 0)
        info(f"{removed} notas de la voz quitadas")

    status("Guardando el MIDI…")
    writeMidi(notes).write(str(destination))


def main():
    parser = argparse.ArgumentParser(description="Transcripción local de piano.")
    parser.add_argument("--prepare", action="store_true", help="Descarga y verifica los modelos.")
    parser.add_argument("--mixed", action="store_true", help="Transcribe solo el piano separado.")
    parser.add_argument("--hybrid", action="store_true", help="Transcribe la mezcla y quita las notas de la voz.")
    parser.add_argument("--stem", type=Path, help="Guarda también el piano separado en este WAV.")
    parser.add_argument("--high-quality", action="store_true", help="Separa dos veces y promedia.")
    parser.add_argument("source", nargs="?", type=Path)
    parser.add_argument("destination", nargs="?", type=Path)
    args = parser.parse_args()

    if not args.prepare and (args.source is None or args.destination is None):
        parser.error("Indica un audio de entrada y un archivo MIDI de salida.")

    try:
        if args.prepare:
            torch = configure_models(download=True)
            separator = make_separator()
            print(f"{MODEL_NAME}: {', '.join(separator.model.sources)}")
            del separator
            model = load_transkun(torch)
            print(f"Transkun: {model.fs} Hz, CPU")
        else:
            convert(
                args.source, args.destination, mode="hybrid" if args.hybrid else "mixed" if args.mixed else "solo",
                stem=args.stem, shifts=2 if args.high_quality else 1,
            )
    except ConversionError as exc:
        print(f"PIANO_ERROR {exc}", flush=True)
        return 1
    except Exception:
        traceback.print_exc()
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

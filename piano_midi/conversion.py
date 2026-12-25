"""Convert a local audio file to piano MIDI in a separate process."""

import argparse
import math
from importlib.resources import files
import os
from pathlib import Path
import random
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


class ConversionError(Exception):
    """An error that the application can show directly."""


def status(message):
    print(f"PIANO_STATUS {message}", flush=True)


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


def make_separator():
    from demucs.api import Separator

    return Separator(model=MODEL_NAME, device="cpu", jobs=0)


def shifted_pass(model, padded, offset, max_shift, overlap, chunk_done):
    """One Demucs pass as demucs.apply.apply_model does it, but yielding each stretch
    (stems, channels, samples) as soon as no later chunk can change it."""
    from demucs.apply import TensorChunk, apply_model
    import torch

    lead = max_shift - offset  # Silence before the audio, dropped from the result.
    mix = TensorChunk(padded, offset, padded.shape[-1] - 2 * max_shift + lead)
    segment = int(model.samplerate * model.segment)
    stride = int((1 - overlap) * segment)
    weight = torch.cat([torch.arange(1, segment // 2 + 1), torch.arange(segment - segment // 2, 0, -1)])
    weight = weight / weight.max()
    mixed = torch.zeros(len(model.sources), padded.shape[1], segment)
    weights = torch.zeros(segment)
    for start in range(0, mix.length, stride):
        chunk = apply_model(model, TensorChunk(mix, start, segment), shifts=0, split=False)[0]
        length = chunk.shape[-1]
        mixed[..., :length] += weight[:length] * chunk
        weights[:length] += weight[:length]
        chunk_done()
        ready = min(stride, mix.length - start)
        block = mixed[..., :ready] / weights[:ready]
        mixed = torch.nn.functional.pad(mixed[..., ready:], (0, ready))
        weights = torch.nn.functional.pad(weights[ready:], (0, ready))
        skipped = min(lead, ready)
        lead -= skipped
        if skipped < ready:
            yield block[..., skipped:]


def stem_blocks(separator, audio, shifts, report):
    """Separate audio (channels, samples) piece by piece, so the stems of a long
    recording never have to be in memory together. Same result as Separator."""
    import torch

    model, = getattr(separator.model, "models", [separator.model])
    max_shift = int(.5 * model.samplerate)
    reference = audio.mean(0)
    mean, std = reference.mean(), reference.std() + 1e-8
    del reference
    padded = torch.nn.functional.pad((audio - mean) / std, (max_shift, max_shift))[None]
    del audio
    offsets = [random.randint(0, max_shift) for _ in range(shifts)]
    stride = int((1 - separator._overlap) * int(model.samplerate * model.segment))
    total = sum(math.ceil((padded.shape[-1] - max_shift - offset) / stride) for offset in offsets)
    done = 0

    def chunk_done():
        nonlocal done
        done += 1
        report(done / total)

    passes = [shifted_pass(model, padded, offset, max_shift, separator._overlap, chunk_done) for offset in offsets]
    pending = [next(blocks) for blocks in passes]
    # Every pass cuts the audio at different points: average what all of them have.
    while all(block is not None for block in pending):
        length = min(block.shape[-1] for block in pending)
        yield sum(block[..., :length] for block in pending) / shifts * std + mean
        pending = [
            block[..., length:] if block.shape[-1] > length else next(blocks, None)
            for block, blocks in zip(pending, passes)
        ]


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


def separate(source, torch, shifts, *, keep_piano=True, remove_voice=False):
    """Run Demucs. Returns the piano stem (None unless kept), the recording without its
    voice (None unless asked) and their sample rate."""
    import numpy as np

    status("Cargando el modelo de separación…")
    separator = make_separator()
    sources = separator.model.sources
    status("Leyendo el audio…")
    audio = read_audio(source, separator.samplerate)
    blocks = stem_blocks(separator, torch.from_numpy(audio.T), shifts, Progress(0, SEPARATION_SHARE))
    if not remove_voice:
        del audio  # So stem_blocks can free it.
    status("Separando los instrumentos con Demucs…")
    piano = []
    position = 0
    with torch.inference_mode():
        for block in blocks:
            if keep_piano:
                piano.append(block[sources.index("piano")].T.contiguous().numpy())
            if remove_voice:
                # stem_blocks made its own copy before the first block, so this one can change.
                voice = block[sources.index("vocals")].T.numpy()
                audio[position:position + len(voice)] -= voice
                position += len(voice)
    return (
        np.concatenate(piano) if keep_piano else None, audio if remove_voice else None, separator.samplerate,
    )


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
    piano; "hybrid" transcribes the recording after subtracting the separated voice.

    Subtracting first beats dropping the voice's notes afterwards: a loud voice hides
    piano notes from Transkun, and no later filter can bring them back. On eight 24 s
    test mixes the onset F1 went from .72 to .88."""
    torch = configure_models()

    if mode == "solo":
        audio = None
    else:
        piano, audio, sample_rate = separate(
            source, torch, shifts, keep_piano=mode == "mixed" or stem is not None, remove_voice=mode == "hybrid",
        )
        if stem is not None:
            status("Guardando el piano separado…")
            write_wav(stem, piano, sample_rate)
        if mode == "mixed":
            audio = piano
        del piano
    status("Cargando Transkun…")
    model = load_transkun(torch)

    if audio is None:
        status("Leyendo el audio…")
        audio = read_audio(source, model.fs)
    elif sample_rate != model.fs:
        import soxr

        audio = soxr.resample(audio, sample_rate, model.fs)

    from transkun.Data import writeMidi

    status("Transcribiendo las notas de piano…")
    report_transcription(model, len(audio), Progress(0 if mode == "solo" else SEPARATION_SHARE, 1))
    with torch.inference_mode():
        notes = model.transcribe(torch.from_numpy(audio), discardSecondHalf=False)

    status("Guardando el MIDI…")
    writeMidi(notes).write(str(destination))


def main():
    parser = argparse.ArgumentParser(description="Transcripción local de piano.")
    parser.add_argument("--prepare", action="store_true", help="Descarga y verifica los modelos.")
    parser.add_argument("--mixed", action="store_true", help="Transcribe solo el piano separado.")
    parser.add_argument("--hybrid", action="store_true", help="Quita la voz de la mezcla y transcribe el resto.")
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

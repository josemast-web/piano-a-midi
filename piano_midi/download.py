"""Download the audio of a YouTube or Instagram link as MP3, in a separate process.

Prints the same PIANO_* lines as conversion.py, and at the end
"PIANO_FILE <path>" with the MP3 it saved.
"""

import argparse
import ctypes
import os
from pathlib import Path
import re
import shutil
import sys
import traceback
import uuid

from .conversion import ConversionError, Progress, ffmpeg_path, status

SUPPORTED_HOSTS = ("youtube.com", "youtu.be", "music.youtube.com", "instagram.com")
# A link ends at a space or where the next one starts, in case they were pasted together.
# "https://" may be missing in links to the supported sites.
LINK = re.compile(
    r"(?:https?://|(?<![\w.@/-])(?:[\w-]+\.)*(?:youtube\.com|youtu\.be|instagram\.com)/)"
    r"(?:(?!https?://)[^\s<>\"])+", re.IGNORECASE,
)


def downloads_folder():
    """The user's Downloads folder, also when Windows has it moved elsewhere."""
    try:
        folder_id = uuid.UUID("{374DE290-123F-4565-9164-39C4925E467B}")  # FOLDERID_Downloads
        guid = (ctypes.c_byte * 16).from_buffer_copy(folder_id.bytes_le)
        path = ctypes.c_wchar_p()
        if not ctypes.windll.shell32.SHGetKnownFolderPath(guid, 0, None, ctypes.byref(path)):
            folder = Path(path.value)
            ctypes.windll.ole32.CoTaskMemFree(path)
            if folder.is_dir():
                return folder
    except (AttributeError, OSError, ValueError):
        pass
    return Path.home() / "Downloads"


def looks_supported(url):
    url = url.strip().lower()
    return url.startswith(("http://", "https://")) and any(host in url for host in SUPPORTED_HOSTS)


def find_links(text):
    """The links in a pasted text, in order and without repeats; any other text is ignored."""
    links = []
    for link in LINK.findall(text):
        link = link.rstrip(",;.)]}'")
        links.append(link if link.lower().startswith("http") else f"https://{link}")
    return list(dict.fromkeys(links))


def parse_time(text):
    """Seconds from '90', '1:30' or '1:02:03'; None when empty. ValueError when unreadable."""
    text = text.strip().replace(",", ".")
    if not text:
        return None
    parts = text.split(":")
    if len(parts) > 3 or any(not part.strip() for part in parts):
        raise ValueError(text)
    seconds = 0.0
    for part in parts:
        value = float(part)
        if value < 0:
            raise ValueError(text)
        seconds = seconds * 60 + value
    return seconds


def time_label(seconds):
    """1m30s style, safe in Windows file names."""
    minutes, rest = divmod(int(round(seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    return (f"{hours}h" if hours else "") + f"{minutes}m{rest:02d}s"


def clip_label(start, end):
    return f"{time_label(start or 0)}-{time_label(end) if end is not None else 'final'}"


def free_path(path):
    candidate, number = path, 2
    while candidate.exists():
        candidate = path.with_name(f"{path.stem} ({number}){path.suffix}")
        number += 1
    return candidate


def download(url, folder, start=None, end=None):
    import yt_dlp

    stage = folder / f".piano-descarga-{uuid.uuid4().hex[:8]}"
    stage.mkdir(parents=True)
    report = Progress(0, .9)

    def hook(state):
        if state["status"] == "downloading":
            total = state.get("total_bytes") or state.get("total_bytes_estimate")
            if total:
                report(state.get("downloaded_bytes", 0) / total)
        elif state["status"] == "finished":
            status("Convirtiendo a MP3…")

    options = {
        "format": "bestaudio/best",
        "outtmpl": str(stage / "%(title).150B.%(ext)s"),
        "windowsfilenames": True,
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "ffmpeg_location": str(Path(ffmpeg_path()).parent),
        "progress_hooks": [hook],
        # YouTube needs a JavaScript runtime for some videos: Deno or Node.js, whichever is installed.
        "js_runtimes": {"deno": {}, "node": {}},
        "postprocessors": [
            {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "320"},
            {"key": "FFmpegMetadata"},
        ],
    }
    clipped = start is not None or end is not None
    if clipped:
        import yt_dlp.utils

        # Only the chosen part is downloaded; FFmpeg cuts it exactly at those times.
        options["download_ranges"] = yt_dlp.utils.download_range_func(None, [(start or 0, end or float("inf"))])
        options["force_keyframes_at_cuts"] = True
    try:
        status("Descargando el fragmento…" if clipped else "Descargando…")
        with yt_dlp.YoutubeDL(options) as downloader:
            downloader.extract_info(url, download=True)
        produced = sorted(stage.glob("*.mp3"))
        if not produced:
            raise ConversionError("La descarga terminó sin producir un MP3.")
        name = produced[0].name
        if clipped:
            # yt-dlp may already add the section to the name; keep only the plain title plus ours.
            title = produced[0].stem.split(" - section")[0]
            name = f"{title} ({clip_label(start, end)}).mp3"
        destination = free_path(folder / name)
        produced[0].rename(destination)
        report(1)
        return destination
    except yt_dlp.utils.DownloadError as exc:
        message = str(exc).removeprefix("ERROR: ").strip()
        if "instagram" in url.lower() and ("login" in message.lower() or "cookies" in message.lower()):
            message += "\n\nInstagram pide iniciar sesión para este enlace (perfil privado o contenido restringido)."
        raise ConversionError(f"No pude descargar el enlace.\n{message}") from None
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def main():
    parser = argparse.ArgumentParser(description="Descarga el audio de un enlace en MP3.")
    parser.add_argument("url")
    parser.add_argument("folder", nargs="?", type=Path)
    parser.add_argument("--start", type=float, help="Desde este segundo.")
    parser.add_argument("--end", type=float, help="Hasta este segundo.")
    args = parser.parse_args()
    try:
        path = download(args.url.strip(), args.folder or downloads_folder(), args.start, args.end)
        print(f"PIANO_FILE {path}", flush=True)
    except ConversionError as exc:
        print(f"PIANO_ERROR {exc}".replace("\n", " "), flush=True)
        return 1
    except Exception:
        traceback.print_exc()
        return 1
    return 0


if __name__ == "__main__":
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    sys.exit(main())

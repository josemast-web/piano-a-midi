"""The original recording, played beside the MIDI through the Windows wave output."""

import ctypes
from ctypes import wintypes
import subprocess
from threading import Thread

from .conversion import ffmpeg_path

SAMPLE_RATE = 44100
CHANNELS = 2
FRAME_BYTES = CHANNELS * 2  # 16-bit stereo.
HIDDEN_PROCESS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
WAVE_MAPPER = 0xFFFFFFFF
TIME_SAMPLES = 0x0002
TIME_BYTES = 0x0004


class WAVEFORMATEX(ctypes.Structure):
    _fields_ = [
        ("wFormatTag", wintypes.WORD), ("nChannels", wintypes.WORD), ("nSamplesPerSec", wintypes.DWORD),
        ("nAvgBytesPerSec", wintypes.DWORD), ("nBlockAlign", wintypes.WORD), ("wBitsPerSample", wintypes.WORD),
        ("cbSize", wintypes.WORD),
    ]


class WAVEHDR(ctypes.Structure):
    _fields_ = [
        ("lpData", ctypes.c_void_p), ("dwBufferLength", wintypes.DWORD), ("dwBytesRecorded", wintypes.DWORD),
        ("dwUser", ctypes.c_size_t), ("dwFlags", wintypes.DWORD), ("dwLoops", wintypes.DWORD),
        ("lpNext", ctypes.c_void_p), ("reserved", ctypes.c_size_t),
    ]


class MMTIME(ctypes.Structure):
    _fields_ = [("wType", wintypes.UINT), ("value", wintypes.DWORD), ("padding", wintypes.DWORD)]


def _winmm():
    api = ctypes.WinDLL("winmm")
    api.waveOutOpen.argtypes = [
        ctypes.POINTER(wintypes.HANDLE), wintypes.UINT, ctypes.POINTER(WAVEFORMATEX),
        ctypes.c_size_t, ctypes.c_size_t, wintypes.DWORD,
    ]
    for name in ("waveOutPrepareHeader", "waveOutUnprepareHeader", "waveOutWrite"):
        getattr(api, name).argtypes = [wintypes.HANDLE, ctypes.POINTER(WAVEHDR), wintypes.UINT]
    api.waveOutGetPosition.argtypes = [wintypes.HANDLE, ctypes.POINTER(MMTIME), wintypes.UINT]
    api.waveOutSetVolume.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    for name in ("waveOutReset", "waveOutClose", "waveOutPause", "waveOutRestart"):
        getattr(api, name).argtypes = [wintypes.HANDLE]
    for name in (
        "waveOutOpen", "waveOutPrepareHeader", "waveOutUnprepareHeader", "waveOutWrite", "waveOutGetPosition",
        "waveOutSetVolume", "waveOutReset", "waveOutClose",
    ):
        getattr(api, name).restype = wintypes.UINT
    return api


class OriginalAudio:
    """Decodes a recording in the background, then plays it from any point.

    All playback calls come from the window's thread; only decoding runs aside."""

    def __init__(self, path):
        self.path = path
        self.samples = None
        self.error = ""
        self.ready = False
        self.handle = None
        self.header = None
        self.offset = 0.0
        self.length = 0
        self.playing = False
        self.volume = 1.0
        Thread(target=self._decode, daemon=True).start()

    @property
    def duration(self):
        return len(self.samples) / (SAMPLE_RATE * FRAME_BYTES) if self.samples is not None else 0.0

    def _decode(self):
        try:
            decoded = subprocess.run(
                [
                    ffmpeg_path(), "-nostdin", "-hide_banner", "-v", "error", "-i", str(self.path),
                    "-map", "0:a:0", "-vn", "-ar", str(SAMPLE_RATE), "-ac", str(CHANNELS), "-f", "s16le", "pipe:1",
                ],
                capture_output=True, creationflags=HIDDEN_PROCESS, check=False,
            )
            if decoded.returncode or not decoded.stdout:
                self.error = decoded.stderr.decode("utf-8", errors="replace").strip() or "No se pudo leer el audio."
                return
            self.samples = (ctypes.c_char * len(decoded.stdout)).from_buffer_copy(decoded.stdout)
            self.ready = True
        except Exception as exc:  # FFmpeg missing, file gone, out of memory…
            self.error = str(exc)

    def _open(self):
        self.api = _winmm()
        fmt = WAVEFORMATEX(1, CHANNELS, SAMPLE_RATE, SAMPLE_RATE * FRAME_BYTES, FRAME_BYTES, 16, 0)
        handle = wintypes.HANDLE()
        result = self.api.waveOutOpen(ctypes.byref(handle), WAVE_MAPPER, ctypes.byref(fmt), 0, 0, 0)
        if result:
            raise OSError(f"Windows no pudo abrir la salida de audio (código {result}).")
        self.handle = handle
        self.set_volume(self.volume)

    def _release_header(self):
        if self.header is not None:
            self.api.waveOutUnprepareHeader(self.handle, ctypes.byref(self.header), ctypes.sizeof(WAVEHDR))
            self.header = None

    def play_from(self, seconds):
        """Start (or restart) playback at seconds into the recording."""
        if not self.ready:
            return
        if self.handle is None:
            self._open()
        self.stop()
        start = int(max(0.0, seconds) * SAMPLE_RATE) * FRAME_BYTES
        if start >= len(self.samples):
            return
        self.length = len(self.samples) - start
        self.header = WAVEHDR(ctypes.addressof(self.samples) + start, self.length, 0, 0, 0, 0, None, 0)
        self.api.waveOutPrepareHeader(self.handle, ctypes.byref(self.header), ctypes.sizeof(WAVEHDR))
        self.api.waveOutWrite(self.handle, ctypes.byref(self.header), ctypes.sizeof(WAVEHDR))
        self.offset = start / (SAMPLE_RATE * FRAME_BYTES)
        self.playing = True

    def position(self):
        """Seconds into the recording now sounding, or None when stopped or finished."""
        if not self.playing:
            return None
        when = MMTIME(TIME_SAMPLES, 0, 0)
        self.api.waveOutGetPosition(self.handle, ctypes.byref(when), ctypes.sizeof(MMTIME))
        played = when.value if when.wType == TIME_SAMPLES else when.value // FRAME_BYTES
        if played * FRAME_BYTES >= self.length:
            self.stop()
            return None
        return self.offset + played / SAMPLE_RATE

    def stop(self):
        if self.handle is not None:
            self.api.waveOutReset(self.handle)
            self._release_header()
        self.playing = False

    def set_volume(self, volume):
        self.volume = min(1.0, max(0.0, volume))
        if self.handle is not None:
            level = int(self.volume * 0xFFFF)
            self.api.waveOutSetVolume(self.handle, level | (level << 16))

    def close(self):
        self.stop()
        if self.handle is not None:
            self.api.waveOutClose(self.handle)
            self.handle = None

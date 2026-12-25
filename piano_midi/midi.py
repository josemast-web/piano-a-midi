"""MIDI timeline and playback through the Windows synthesizer."""

from bisect import bisect_left, bisect_right
from collections import defaultdict, deque
from copy import copy
import ctypes
from ctypes import wintypes
from dataclasses import dataclass, replace
from threading import Event, RLock, Thread
# time.monotonic() only advances every 15.6 ms on Windows; perf_counter() is precise.
from time import perf_counter as clock, sleep

# Thread waits on Windows can overshoot by a timer tick, so the last few
# milliseconds (up to one timer tick) before an event are slept with Python's high-resolution sleep.
FINE_WAIT = .02

import mido

DRUM_CHANNEL = 9  # Its "pitches" are different instruments, so they are never transposed.


def shift_pitch(pitch, channel, semitones):
    if channel == DRUM_CHANNEL:
        return pitch
    pitch += semitones
    while pitch > 127:
        pitch -= 12
    while pitch < 0:
        pitch += 12
    return pitch


@dataclass(frozen=True, slots=True)
class Note:
    pitch: int
    channel: int
    velocity: int
    start: float
    end: float


class Score:
    def __init__(self, path):
        self.path = path
        self.events = []
        self.event_times = []
        self.notes = []
        self.note_starts = []
        self.note_end_max = []
        self.pedals = []  # (start, end) while the sustain pedal is down, any channel.
        self.sound_ends = []  # When each note stops sounding, counting the pedal.
        self.sound_end_max = []
        self.duration = 0.0

        active = defaultdict(deque)
        pedal_down = {}
        for message in mido.MidiFile(path):
            self.duration += message.time
            if message.is_meta or message.type == "sysex":
                continue

            self.events.append(message)
            self.event_times.append(self.duration)
            if message.type == "control_change" and message.control == 64:
                if message.value >= 64:
                    pedal_down.setdefault(message.channel, self.duration)
                elif message.channel in pedal_down:
                    self.pedals.append((pedal_down.pop(message.channel), self.duration))
            elif message.type == "note_on" and message.velocity:
                active[(message.channel, message.note)].append((self.duration, message.velocity))
            elif message.type in ("note_off", "note_on"):
                key = (message.channel, message.note)
                if active.get(key):
                    start, velocity = active[key].popleft()
                    self.notes.append(Note(message.note, message.channel, velocity, start, self.duration))

        for (channel, pitch), queue in active.items():
            for start, velocity in queue:
                self.notes.append(Note(pitch, channel, velocity, start, self.duration))
        for start in pedal_down.values():
            self.pedals.append((start, self.duration))
        self.pedals.sort()
        self.notes.sort(key=lambda note: note.start)

        farthest_end = 0.0
        for note in self.notes:
            farthest_end = max(farthest_end, note.end)
            self.note_starts.append(note.start)
            self.note_end_max.append(farthest_end)
        self._sustain()

    def transposed(self, semitones):
        """A copy of the score sounding semitones higher (or lower); timing is shared."""
        other = copy(self)
        other.notes = [replace(note, pitch=shift_pitch(note.pitch, note.channel, semitones)) for note in self.notes]
        other.events = [
            message.copy(note=shift_pitch(message.note, message.channel, semitones))
            if message.type in ("note_on", "note_off", "polytouch") else message
            for message in self.events
        ]
        return other

    def _sustain(self):
        """A note released while the pedal is down keeps sounding until the pedal
        lifts or the same key is struck again."""
        pedal_starts = [start for start, _ in self.pedals]
        next_strike = {}
        sound_ends = [0.0] * len(self.notes)
        for index in range(len(self.notes) - 1, -1, -1):
            note = self.notes[index]
            end = note.end
            held = bisect_right(pedal_starts, note.end) - 1
            if held >= 0 and self.pedals[held][0] <= note.end < self.pedals[held][1]:
                end = self.pedals[held][1]
            key = (note.channel, note.pitch)
            if key in next_strike:
                end = min(end, max(note.end, next_strike[key]))
            next_strike[key] = note.start
            sound_ends[index] = end
        self.sound_ends = sound_ends
        farthest = 0.0
        for end in sound_ends:
            farthest = max(farthest, end)
            self.sound_end_max.append(farthest)

    def sounding_range(self, start, end):
        """Index range of the notes that may still sound (pedal included) between start and end."""
        return bisect_right(self.sound_end_max, start), bisect_right(self.note_starts, end)

    def pedals_between(self, start, end):
        return [pedal for pedal in self.pedals if pedal[1] > start and pedal[0] < end]

    def note_range(self, start, end):
        """Index range of the notes that may sound between start and end."""
        return bisect_right(self.note_end_max, start), bisect_right(self.note_starts, end)

    def notes_between(self, start, end):
        left, right = self.note_range(start, end)
        return self.notes[left:right]


class WindowsSynth:
    def __init__(self):
        self.api = ctypes.WinDLL("winmm")
        signature = self.api.midiOutOpen
        signature.argtypes = [
            ctypes.POINTER(wintypes.HANDLE), wintypes.UINT, ctypes.c_size_t,
            ctypes.c_size_t, wintypes.DWORD,
        ]
        signature.restype = wintypes.UINT
        self.api.midiOutShortMsg.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        self.api.midiOutReset.argtypes = [wintypes.HANDLE]
        self.api.midiOutClose.argtypes = [wintypes.HANDLE]
        self.handle = wintypes.HANDLE()
        self.volume = 1.0
        result = signature(ctypes.byref(self.handle), 0xFFFFFFFF, 0, 0, 0)
        if result:
            raise OSError(f"Windows no pudo abrir la salida MIDI (código {result}).")

    def send(self, message):
        data = message.bytes()
        # Volume scales how hard each note is struck, which every synthesizer honours.
        if self.volume != 1.0 and len(data) == 3 and data[0] & 0xF0 == 0x90 and data[2]:
            data[2] = min(127, round(data[2] * self.volume)) or (1 if self.volume else 0)
        packed = int.from_bytes(bytes(data), "little")
        self.api.midiOutShortMsg(self.handle, packed)

    def silence(self):
        self.api.midiOutReset(self.handle)
        for channel in range(16):
            self.send(mido.Message("control_change", control=121, value=0, channel=channel))
            self.send(mido.Message("program_change", program=0, channel=channel))

    def close(self):
        self.api.midiOutReset(self.handle)
        self.api.midiOutClose(self.handle)


class Player:
    """Plays a score on its own thread so note timing does not depend on the window."""

    def __init__(self):
        self.score = None
        self.synth = None
        self.playing = False
        self.speed = 1.0
        self.anchor = 0.0
        self.anchor_time = 0.0
        self.index = 0
        self.lock = RLock()
        self.wake = Event()
        self.thread = None
        self.stopping = False
        self.fine_timer = False
        self.loop = None  # (start, end) in score seconds while some measures repeat.
        self.volume = 1.0

    @property
    def position(self):
        if self.playing:
            elapsed = (clock() - self.anchor_time) * self.speed
            return min(self.score.duration, self.anchor + elapsed)
        return self.anchor

    def _start_thread(self):
        if self.thread is not None:
            return
        # Ask Windows for 1 ms timer resolution while the player exists.
        try:
            self.fine_timer = ctypes.WinDLL("winmm").timeBeginPeriod(1) == 0
        except OSError:
            self.fine_timer = False
        self.thread = Thread(target=self._run, name="midi-player", daemon=True)
        self.thread.start()

    def _run(self):
        timeout = None
        while True:
            if timeout is not None and timeout <= FINE_WAIT:
                sleep(timeout)
            else:
                self.wake.wait(None if timeout is None else timeout - FINE_WAIT)
            self.wake.clear()
            with self.lock:
                if self.stopping:
                    return
                timeout = self._advance()

    def _advance(self):
        """Send every event that is due and return the seconds until the next one."""
        if not self.playing:
            return None
        position = self.position
        score = self.score
        until = bisect_right(score.event_times, position, lo=self.index)
        for index in range(self.index, until):
            self.synth.send(score.events[index])
        self.index = until
        if self.loop and position >= self.loop[1]:
            # Jump back to the start without stopping the thread.
            self.synth.silence()
            self.anchor = self.loop[0]
            self._restore_at(self.anchor)
            self.anchor_time = clock()
            return 0.0
        if position >= score.duration:
            self.pause()
            return None
        end = self.loop[1] if self.loop else score.duration
        upcoming = score.event_times[until] if until < len(score.events) else end
        return max(0.0, (min(upcoming, end) - position) / self.speed)

    def load(self, score):
        with self.lock:
            self.pause()
            self.score = score
            self.anchor = 0.0
            self.index = 0
            self.loop = None

    def replace_score(self, score):
        """Swap in another version of the same piece, keeping position, loop and playback."""
        with self.lock:
            resume = self.playing
            self.pause()  # Silences the notes of the old version.
            self.score = score
            if resume:
                self.play()

    def _restore_at(self, position):
        self.index = bisect_left(self.score.event_times, position)
        state = {}
        sustain_from = {}
        for index in range(self.index):
            message = self.score.events[index]
            if message.type == "control_change":
                if message.control in (120, 121, 123):
                    continue
                state[(message.channel, message.type, message.control)] = message
                if message.control == 64:
                    if message.value >= 64:
                        sustain_from.setdefault(message.channel, self.score.event_times[index])
                    else:
                        sustain_from.pop(message.channel, None)
            elif message.type in ("program_change", "pitchwheel"):
                state[(message.channel, message.type)] = message
        for message in state.values():
            self.synth.send(message)

        oldest = min(sustain_from.values(), default=position)
        for note in self.score.notes_between(oldest, position):
            if note.start >= position:
                continue
            if note.end <= position:
                pedal_start = sustain_from.get(note.channel)
                if pedal_start is None or note.end < pedal_start:
                    continue
            self.synth.send(mido.Message(
                "note_on", channel=note.channel, note=note.pitch, velocity=note.velocity
            ))
            if note.end <= position:
                self.synth.send(mido.Message("note_off", channel=note.channel, note=note.pitch))

    def play(self):
        with self.lock:
            if self.playing or not self.score or not self.score.notes:
                return
            if self.synth is None:
                self.synth = WindowsSynth()
                self.synth.volume = self.volume
            self._start_thread()
            if self.anchor >= self.score.duration:
                self.anchor = 0.0
            if self.loop and not self.loop[0] <= self.anchor < self.loop[1]:
                self.anchor = self.loop[0]
            self._restore_at(self.anchor)
            self.anchor_time = clock()
            self.playing = True
        self.wake.set()

    def pause(self):
        with self.lock:
            if self.playing:
                self.anchor = self.position
                self.playing = False
                self.synth.silence()
        self.wake.set()

    def seek(self, position):
        with self.lock:
            if not self.score:
                return
            resume = self.playing
            self.pause()
            self.anchor = min(max(0.0, position), self.score.duration)
            if resume and self.anchor < self.score.duration:
                self.play()

    def set_loop(self, start, end):
        """Repeat start..end while playing; None turns repetition off."""
        with self.lock:
            if start is None or end is None or end - start < .05:
                self.loop = None
            else:
                self.loop = (max(0.0, start), min(end, self.score.duration))
                if not self.loop[0] <= self.position < self.loop[1]:
                    self.seek(self.loop[0])
        self.wake.set()

    def set_volume(self, volume):
        with self.lock:
            self.volume = min(1.0, max(0.0, volume))
            if self.synth:
                self.synth.volume = self.volume

    def set_speed(self, speed):
        with self.lock:
            self.anchor = self.position
            self.anchor_time = clock()
            self.speed = speed
        self.wake.set()

    def close(self):
        with self.lock:
            self.pause()
            self.stopping = True
        self.wake.set()
        if self.thread is not None:
            self.thread.join(timeout=1)
        if self.fine_timer:
            ctypes.WinDLL("winmm").timeEndPeriod(1)
            self.fine_timer = False
        if self.synth:
            self.synth.close()
            self.synth = None

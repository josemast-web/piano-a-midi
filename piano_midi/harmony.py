"""Musical reading of a score: key, chord names, melody and measures, all in American notation."""

from bisect import bisect_right
from dataclasses import dataclass, field

import mido
import numpy as np

SHARP_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
FLAT_NAMES = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"]
SPLIT = 60  # Middle C: notes from here up belong to the right hand.

# Krumhansl–Kessler key profiles.
MAJOR_PROFILE = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
MINOR_PROFILE = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
FLAT_MAJORS = {5, 10, 3, 8, 1, 6}  # F, Bb, Eb, Ab, Db, Gb
FLAT_MINORS = {2, 7, 0, 5, 10, 3}  # Dm, Gm, Cm, Fm, Bbm, Ebm

# (suffix, required intervals, optional intervals). The fifth is optional in
# sevenths and extensions, as pianists often leave it out.
CHORDS = [
    ("", (0, 4, 7), ()),
    ("m", (0, 3, 7), ()),
    ("dim", (0, 3, 6), ()),
    ("aug", (0, 4, 8), ()),
    ("sus4", (0, 5, 7), ()),
    ("sus2", (0, 2, 7), ()),
    ("5", (0, 7), ()),
    ("6", (0, 4, 9), (7,)),
    ("m6", (0, 3, 9), (7,)),
    ("7", (0, 4, 10), (7,)),
    ("maj7", (0, 4, 11), (7,)),
    ("m7", (0, 3, 10), (7,)),
    ("m(maj7)", (0, 3, 11), (7,)),
    ("m7b5", (0, 3, 6, 10), ()),
    ("dim7", (0, 3, 6, 9), ()),
    ("7sus4", (0, 5, 10), (7,)),
    ("add9", (0, 2, 4, 7), ()),
    ("m(add9)", (0, 2, 3, 7), ()),
    ("6/9", (0, 2, 4, 9), (7,)),
    ("9", (0, 2, 4, 10), (7,)),
    ("maj9", (0, 2, 4, 11), (7,)),
    ("m9", (0, 2, 3, 10), (7,)),
    ("7b9", (0, 1, 4, 10), (7,)),
    ("7#9", (0, 3, 4, 10), (7,)),
    ("11", (0, 2, 5, 10), (7, 4)),
    ("m11", (0, 3, 5, 10), (7, 2)),
    ("13", (0, 4, 9, 10), (7, 2)),
    ("maj13", (0, 4, 9, 11), (7, 2)),
    ("7b5", (0, 4, 6, 10), ()),
    ("7#5", (0, 4, 8, 10), ()),
]


def _template_matrices():
    """One row per (root, chord): +1 for required notes, a smaller bonus for optional ones."""
    rows, required, labels = [], [], []
    for root in range(12):
        for index, (_, needed, optional) in enumerate(CHORDS):
            row = np.full(12, -1.0)
            need = np.zeros(12)
            for interval in needed:
                row[(root + interval) % 12] = 1.0
                need[(root + interval) % 12] = 1.0
            for interval in optional:
                row[(root + interval) % 12] = .6
            rows.append(row)
            required.append(need)
            labels.append((root, index))
    return np.array(rows), np.array(required), labels


TEMPLATES, REQUIRED, LABELS = _template_matrices()
COMPLEXITY = np.array([len(CHORDS[i][1]) + .7 * len(CHORDS[i][2]) for _, i in LABELS], dtype=float)


@dataclass(frozen=True, slots=True)
class Chord:
    start: float
    end: float
    name: str
    tones: tuple  # Spelled chord tones, root first.


@dataclass
class Analysis:
    key_name: str = ""
    flats: bool = False
    chords: list = field(default_factory=list)
    chord_starts: list = field(default_factory=list)
    melody: list = field(default_factory=list)  # Right-hand notes, one per onset: Note objects.
    melody_starts: list = field(default_factory=list)
    beats: list = field(default_factory=list)  # Beat times in seconds.
    measures: list = field(default_factory=list)  # Start time of every measure, plus the end.
    beats_per_measure: int = 4
    tempo: float = 0.0
    tempo_from_file: bool = False

    def name(self, pitch_class):
        return (FLAT_NAMES if self.flats else SHARP_NAMES)[pitch_class % 12]

    def pitch_name(self, pitch):
        return f"{self.name(pitch)}{pitch // 12 - 1}"

    def chord_at(self, position):
        index = bisect_right(self.chord_starts, position) - 1
        if index >= 0 and self.chords[index].end > position:
            return self.chords[index]
        return None

    def melody_index(self, position):
        """Index of the last right-hand note struck at or before position."""
        return bisect_right(self.melody_starts, position + 1e-6) - 1

    def measure_at(self, position):
        """Zero-based measure containing position, or None before the first one."""
        if len(self.measures) < 2:
            return None
        index = bisect_right(self.measures, position) - 1
        if index < 0:
            return None
        return min(index, len(self.measures) - 2)

    @property
    def measure_count(self):
        return max(0, len(self.measures) - 1)

    def measure_span(self, first, last):
        """Seconds from the start of measure first to the end of measure last (zero-based)."""
        return self.measures[first], self.measures[last + 1]


def read_timing(score):
    """Only the beats, measures and tempo. They are the same for every transposition."""
    timing = Analysis()
    if score.notes:
        _find_measures(timing, score)
    return timing


def analyze(score, timing=None):
    """timing: what read_timing gave for this piece, to avoid reading it again."""
    timing = timing or read_timing(score)
    analysis = Analysis(
        beats=timing.beats, measures=timing.measures, beats_per_measure=timing.beats_per_measure,
        tempo=timing.tempo, tempo_from_file=timing.tempo_from_file,
    )
    notes = score.notes
    if not notes:
        return analysis
    _find_key(analysis, notes)
    _find_melody(analysis, notes)
    _find_chords(analysis, score)
    return analysis


# Key


def _find_key(analysis, notes):
    weights = np.zeros(12)
    for note in notes:
        weights[note.pitch % 12] += min(2.0, note.end - note.start) * (.5 + note.velocity / 254)
    best = (-2.0, 0, True)
    for tonic in range(12):
        rotated = np.roll(weights, -tonic)
        for profile, major in ((MAJOR_PROFILE, True), (MINOR_PROFILE, False)):
            correlation = np.corrcoef(rotated, profile)[0, 1]
            if correlation > best[0]:
                best = (correlation, tonic, major)
    _, tonic, major = best
    analysis.flats = tonic in (FLAT_MAJORS if major else FLAT_MINORS)
    analysis.key_name = analysis.name(tonic) + ("" if major else "m")


# Chords


def _onset_groups(notes, gap=.05):
    """Start times of notes struck together (within gap seconds)."""
    times = []
    for note in notes:
        if not times or note.start - times[-1] > gap:
            times.append(note.start)
    return times


def _weights(score, start, end, melody=frozenset()):
    """How much each pitch class sounds between start and end. Melody notes count
    less, as they are often passing notes outside the chord."""
    weights = np.zeros(12)
    lowest = None
    left, right = score.sounding_range(start, end)
    for index in range(left, right):
        note = score.notes[index]
        held = min(end, note.end) - max(start, note.start)
        pedal = min(end, score.sound_ends[index]) - max(start, note.end, note.start)
        amount = max(0.0, held) + .4 * max(0.0, pedal)
        if amount <= 0:
            continue
        amount *= .6 + note.velocity / 254
        if index in melody:
            amount *= .5
        weights[note.pitch % 12] += amount
        if held > 0 and (lowest is None or note.pitch < lowest):
            lowest = note.pitch
    return weights, lowest


def _scores(weights, bass):
    total = weights.sum()
    if total <= 0:
        return None
    normal = weights / total
    present = (normal > .04).astype(float)
    scores = TEMPLATES @ normal
    # Each required note that does not sound costs a lot.
    scores -= .35 * (REQUIRED @ (1 - present))
    scores -= .015 * COMPLEXITY
    if bass is not None:
        roots = np.array([root for root, _ in LABELS])
        scores += np.where(roots == bass % 12, .12, 0.0)
    return scores


def _chord_name(analysis, root, index, bass):
    suffix, needed, optional = CHORDS[index]
    name = analysis.name(root) + suffix
    if bass is not None and bass % 12 != root:
        name += "/" + analysis.name(bass)
    intervals = set(needed) | set(optional)

    def stacked(interval):
        # Ninths, elevenths and thirteenths go after the seventh.
        upper = (
            interval in (1, 2, 5)
            or (interval == 3 and 4 in intervals)
            or (interval == 9 and intervals & {10, 11})
        )
        return interval + 12 if upper else interval

    tones = tuple(analysis.name(root + interval) for interval in sorted(intervals, key=stacked))
    return name, tones


def _find_chords(analysis, score):
    onsets = _onset_groups(score.notes)
    onsets.append(score.duration)
    # Look at least one beat ahead so the name reflects the harmony, not one passing note.
    context = 60 / analysis.tempo if analysis.tempo else .5
    melody = {id(note) for note in analysis.melody}
    melody_indexes = frozenset(i for i, note in enumerate(score.notes) if id(note) in melody)
    chords = []
    previous = None  # (row, bass, tone set) of the chord now showing.
    for position, following in zip(onsets, onsets[1:]):
        end = max(following, position + context)
        weights, bass = _weights(score, position, end, melody_indexes)
        if np.count_nonzero(weights > weights.sum() * .04) < 2:
            continue
        scores = _scores(weights, bass)
        if scores is None:
            continue
        best = int(np.argmax(scores))
        if scores[best] < .25:
            continue
        root, index = LABELS[best]
        tone_set = frozenset((root + i) % 12 for i in CHORDS[index][1] + CHORDS[index][2])
        if previous is not None:
            same_family = (
                LABELS[previous[0]][0] == root
                and (previous[1] is None or bass is None or previous[1] % 12 == bass % 12)
                and (tone_set <= previous[2] or previous[2] <= tone_set)
            )
            # Keep the chord already showing when it still explains the notes almost
            # as well, or when the new one only adds or drops an extension.
            if same_family or scores[previous[0]] >= scores[best] - .1:
                last = chords[-1]
                chords[-1] = Chord(last.start, following, last.name, last.tones)
                continue
        name, tones = _chord_name(analysis, root, index, bass)
        chords.append(Chord(position, following, name, tones))
        previous = (best, bass, tone_set)

    # Drop chords too short to read, letting the previous one cover them.
    merged = []
    for chord in chords:
        if merged and (chord.end - chord.start < .25 or chord.name == merged[-1].name):
            last = merged[-1]
            merged[-1] = Chord(last.start, chord.end, last.name, last.tones)
        else:
            merged.append(chord)
    analysis.chords = merged
    analysis.chord_starts = [chord.start for chord in merged]


# Melody


def _find_melody(analysis, notes):
    """The highest right-hand note of every onset."""
    melody = []
    for note in notes:
        if note.pitch < SPLIT:
            continue
        if melody and note.start - melody[-1].start <= .05:
            if note.pitch > melody[-1].pitch:
                melody[-1] = note
            continue
        melody.append(note)
    analysis.melody = melody
    analysis.melody_starts = [note.start for note in melody]


# Beats and measures


def _grid_from_file(score):
    """Beats from the file's own tempo map, if its notes really sit on that grid."""
    midi = mido.MidiFile(score.path)
    ticks_per_beat = midi.ticks_per_beat
    tick = 0
    tempos = [(0, 500000)]
    signature = 4
    starts = []
    for message in mido.merge_tracks(midi.tracks):
        tick += message.time
        if message.type == "set_tempo":
            tempos.append((tick, message.tempo))
        elif message.type == "time_signature" and tick == 0:
            signature = message.numerator if message.denominator in (4, 2) else max(2, message.numerator // 3)
        elif message.type == "note_on" and message.velocity:
            starts.append(tick)
    if not starts:
        return None
    step = ticks_per_beat / 4
    aligned = sum(1 for value in starts if min(value % step, step - value % step) <= step * .08)
    if aligned < len(starts) * .85:
        return None

    def seconds(at):
        total, last_tick, tempo = 0.0, 0, 500000
        for change_tick, change in tempos:
            if change_tick > at:
                break
            total += (change_tick - last_tick) * tempo / 1e6 / ticks_per_beat
            last_tick, tempo = change_tick, change
        return total + (at - last_tick) * tempo / 1e6 / ticks_per_beat

    beats = []
    beat = 0
    while True:
        time = seconds(beat * ticks_per_beat)
        if time > score.duration + 1e-6:
            break
        beats.append(time)
        beat += 1
    return beats, signature


def _onset_strength(score, frame):
    size = int(score.duration / frame) + 2
    strength = np.zeros(size)
    bass = np.zeros(size)
    for note in score.notes:
        index = int(round(note.start / frame))
        loud = note.velocity / 127
        strength[index] += loud
        if note.pitch < SPLIT:
            bass[index] += loud * (1.5 if note.pitch < 48 else 1.0)
    kernel = np.exp(-.5 * (np.arange(-3, 4) / 1.2) ** 2)
    strength = np.convolve(strength + bass, kernel, mode="same")
    return strength, np.convolve(bass, kernel, mode="same")


def _track_beats(strength, frame):
    """Tempo by autocorrelation, then beats by dynamic programming (Ellis, 2007)."""
    if strength.max() <= 0:
        return [], 0.0
    lags = np.arange(int(60 / 200 / frame), int(60 / 45 / frame) + 1)
    centered = strength - strength.mean()
    correlation = np.array([np.dot(centered[:-lag], centered[lag:]) for lag in lags])
    bpm = 60 / (lags * frame)
    prior = np.exp(-.5 * (np.log2(bpm / 100) / .9) ** 2)
    period = int(lags[int(np.argmax(correlation * prior))])

    normal = strength / (strength.std() or 1)
    size = len(normal)
    best = normal.copy()
    back = np.full(size, -1)
    window = np.arange(-2 * period, -(period // 2))
    penalty = -40 * np.log(-window / period) ** 2
    for index in range(size):
        candidates = index + window
        valid = candidates >= 0
        if not valid.any():
            continue
        values = best[candidates[valid]] + penalty[valid]
        choice = int(np.argmax(values))
        if values[choice] > 0:
            best[index] = normal[index] + values[choice]
            back[index] = candidates[valid][choice]
    # Finish on the strongest beat near the end and walk back.
    tail = best[max(0, size - 2 * period):]
    index = size - len(tail) + int(np.argmax(tail))
    beats = []
    while index >= 0:
        beats.append(index * frame)
        index = int(back[index])
    beats.reverse()
    return beats, 60 / (period * frame)


def _extend(beats, duration):
    """Fill beats before the first and after the last so measures cover the whole score."""
    if len(beats) < 2:
        return beats
    first_step = beats[1] - beats[0]
    while beats[0] - first_step >= 0:
        beats.insert(0, beats[0] - first_step)
    last_step = beats[-1] - beats[-2]
    while beats[-1] < duration:
        beats.append(beats[-1] + last_step)
    return beats


def _downbeat(beats, bass, frame, meter):
    """Which beat of the bar comes first: the one where bass notes land most often."""
    values = [bass[min(len(bass) - 1, int(round(time / frame)))] for time in beats]
    totals = [sum(values[phase::meter]) for phase in range(meter)]
    return int(np.argmax(totals)), max(totals) / (sum(totals) / meter or 1)


def _find_measures(analysis, score):
    grid = _grid_from_file(score)
    if grid:
        beats, meter = grid
        phase = 0
        analysis.tempo_from_file = True
        analysis.tempo = 60 / np.median(np.diff(beats)) if len(beats) > 1 else 0.0
    else:
        frame = .02
        strength, bass = _onset_strength(score, frame)
        beats, analysis.tempo = _track_beats(strength, frame)
        beats = _extend(beats, score.duration)
        if len(beats) < 4:
            return
        phase, contrast = _downbeat(beats, bass, frame, 4)
        meter = 4
        phase3, contrast3 = _downbeat(beats, bass, frame, 3)
        if contrast3 > contrast * 1.3:
            meter, phase = 3, phase3
    if len(beats) < 2:
        return
    analysis.beats = beats
    analysis.beats_per_measure = meter
    measures = beats[phase::meter]
    if phase:
        # A pickup before the first full bar becomes a short first measure.
        measures.insert(0, beats[0])
    if measures[-1] < score.duration:
        measures.append(measures[-1] + meter * (beats[-1] - beats[-2]))
    analysis.measures = measures

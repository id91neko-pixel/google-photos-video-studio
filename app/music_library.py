"""Built-in royalty-free background music synthesizer + custom upload library.

Uses only Python stdlib (math, struct, wave) so no extra pip/apt dependencies are needed.
"""

from __future__ import annotations

import math
import struct
import wave
from dataclasses import dataclass
from pathlib import Path

SAMPLE_RATE = 44100
CHANNELS = 2
AUDIO_EXTENSIONS = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"}


@dataclass(frozen=True)
class BuiltinTrack:
    id: str
    name: str
    mood: str
    bpm: int
    duration_sec: float
    color: str


BUILTIN_TRACKS: list[BuiltinTrack] = [
    BuiltinTrack("warm_acoustic", "溫暖木質抒情", "柔和 · 生活紀錄", 84, 16.0, "#3b82f6"),
    BuiltinTrack("upbeat_vlog", "輕快旅遊 Vlog", "明亮 · 節奏感", 112, 16.0, "#00d2c3"),
    BuiltinTrack("chill_ambient", "靜謐氛圍鋼琴", "療癒 · 慢步調", 72, 16.0, "#8b5cf6"),
    BuiltinTrack("cinematic_rise", "電影感寬銀幕", "大器 · 故事感", 78, 16.0, "#f59e0b"),
    BuiltinTrack("happy_pop", "活力日常輕電音", "開心 · 快剪", 120, 16.0, "#ec4899"),
]


def _clamp_s16(val: float) -> int:
    return max(-32767, min(32767, int(val * 32767.0)))


def _synth_track(track_id: str, out_path: Path, duration_sec: float = 16.0) -> Path:
    """Synthesize a clean, pleasant, loopable stereo WAV track."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    n_samples = int(SAMPLE_RATE * duration_sec)
    buf = bytearray(n_samples * CHANNELS * 2)

    # Chord progressions in Hz
    if track_id == "warm_acoustic":
        # C - G - Am - F (warm soft triangle + gentle sine bass)
        chords = [
            (130.81, 261.63, 329.63, 392.00),
            (98.00, 246.94, 293.66, 392.00),
            (110.00, 261.63, 329.63, 440.00),
            (87.31, 220.00, 261.63, 349.23),
        ]
        bpm = 84
        pad_amp, arp_amp, kick_amp = 0.11, 0.08, 0.0
    elif track_id == "upbeat_vlog":
        # F - G - Em - Am with soft rhythmic pulse
        chords = [
            (174.61, 261.63, 329.63, 440.00),
            (196.00, 293.66, 392.00, 493.88),
            (164.81, 246.94, 329.63, 392.00),
            (110.00, 261.63, 329.63, 440.00),
        ]
        bpm = 112
        pad_amp, arp_amp, kick_amp = 0.09, 0.11, 0.14
    elif track_id == "chill_ambient":
        # Dm9 - G13 - Cmaj9 - Am9 airy pad
        chords = [
            (146.83, 220.00, 261.63, 329.63),
            (98.00, 196.00, 246.94, 329.63),
            (130.81, 196.00, 246.94, 293.66),
            (110.00, 196.00, 261.63, 329.63),
        ]
        bpm = 72
        pad_amp, arp_amp, kick_amp = 0.13, 0.06, 0.0
    elif track_id == "cinematic_rise":
        # Am - F - C - G deep swelling pad
        chords = [
            (110.00, 164.81, 220.00, 261.63),
            (87.31, 130.81, 174.61, 261.63),
            (130.81, 196.00, 261.63, 329.63),
            (98.00, 146.83, 196.00, 246.94),
        ]
        bpm = 78
        pad_amp, arp_amp, kick_amp = 0.15, 0.05, 0.09
    else:  # happy_pop
        chords = [
            (130.81, 261.63, 329.63, 523.25),
            (146.83, 293.66, 349.23, 440.00),
            (196.00, 246.94, 392.00, 493.88),
            (130.81, 261.63, 392.00, 523.25),
        ]
        bpm = 120
        pad_amp, arp_amp, kick_amp = 0.08, 0.12, 0.16

    beat_sec = 60.0 / bpm
    chord_sec = duration_sec / len(chords)
    two_pi = 2.0 * math.pi

    pack_into = struct.pack_into
    sin = math.sin
    exp = math.exp

    for i in range(n_samples):
        t = i / SAMPLE_RATE
        c_idx = int(t / chord_sec) % len(chords)
        c_pos = (t % chord_sec) / chord_sec
        chord = chords[c_idx]

        # Smooth chord envelope
        c_env = sin(min(1.0, c_pos / 0.12) * (math.pi / 2.0)) * (
            1.0 - 0.35 * max(0.0, (c_pos - 0.72) / 0.28)
        )

        # Subtle master fade at loop edges
        edge_env = 1.0
        if t < 0.08:
            edge_env = t / 0.08
        elif t > duration_sec - 0.08:
            edge_env = (duration_sec - t) / 0.08

        # Pad voices with gentle stereo detune
        bass_f = chord[0]
        left = 0.0
        right = 0.0
        left += pad_amp * c_env * 0.9 * sin(two_pi * bass_f * t)
        right += pad_amp * c_env * 0.9 * sin(two_pi * bass_f * t + 0.08)

        for n_i, freq in enumerate(chord[1:]):
            detune = 0.35 if n_i % 2 == 0 else -0.35
            s_l = sin(two_pi * (freq + detune) * t)
            s_r = sin(two_pi * (freq - detune) * t)
            left += pad_amp * c_env * 0.42 * s_l
            right += pad_amp * c_env * 0.42 * s_r

        # Arpeggio / pluck melody
        step_sec = beat_sec / 2.0
        step_idx = int(t / step_sec)
        step_t = t % step_sec
        arp_freq = chord[1 + (step_idx % 3)] * (2.0 if (step_idx % 4 == 3) else 1.0)
        pluck_env = exp(-step_t * (6.5 if kick_amp > 0 else 4.2))
        pluck = arp_amp * pluck_env * (
            sin(two_pi * arp_freq * t) + 0.25 * sin(two_pi * arp_freq * 2.0 * t)
        )
        pan = 0.35 if step_idx % 2 == 0 else -0.35
        left += pluck * (0.5 - pan * 0.45)
        right += pluck * (0.5 + pan * 0.45)

        # Optional soft rhythmic kick / pulse
        if kick_amp > 0:
            beat_t = t % beat_sec
            if beat_t < 0.22:
                k_freq = 48.0 + 95.0 * exp(-beat_t * 28.0)
                k_env = exp(-beat_t * 14.0)
                kick = kick_amp * k_env * sin(two_pi * k_freq * beat_t)
                left += kick
                right += kick

        # Slight warm limiter
        left = math.tanh(left * 1.15) * edge_env
        right = math.tanh(right * 1.15) * edge_env
        pack_into("<hh", buf, i * 4, _clamp_s16(left), _clamp_s16(right))

    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(CHANNELS)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(buf)

    return out_path


class MusicLibrary:
    def __init__(self, music_dir: Path) -> None:
        self.music_dir = music_dir
        self.music_dir.mkdir(parents=True, exist_ok=True)
        self._builtin_map = {t.id: t for t in BUILTIN_TRACKS}

    def list_tracks(self) -> list[dict]:
        tracks: list[dict] = []
        for t in BUILTIN_TRACKS:
            tracks.append(
                {
                    "id": t.id,
                    "name": t.name,
                    "mood": t.mood,
                    "bpm": t.bpm,
                    "duration_sec": t.duration_sec,
                    "color": t.color,
                    "kind": "builtin",
                    "audio_url": f"/api/music/{t.id}/audio",
                }
            )
        for f in sorted(self.music_dir.glob("custom_*")):
            if f.is_file() and f.suffix.lower() in AUDIO_EXTENSIONS:
                track_id = f.stem
                display = f.name[len("custom_") :]
                if "_" in display:
                    display = display.split("_", 1)[1]
                tracks.append(
                    {
                        "id": track_id,
                        "name": Path(display).stem,
                        "mood": "自訂上傳音樂",
                        "bpm": 0,
                        "duration_sec": 0,
                        "color": "#10b981",
                        "kind": "custom",
                        "audio_url": f"/api/music/{track_id}/audio",
                    }
                )
        return tracks

    def get_track_path(self, track_id: str) -> Path | None:
        if track_id in self._builtin_map:
            wav_path = self.music_dir / f"builtin_{track_id}.wav"
            if not wav_path.is_file():
                _synth_track(track_id, wav_path, self._builtin_map[track_id].duration_sec)
            return wav_path
        for f in self.music_dir.glob(f"{track_id}.*"):
            if f.is_file() and f.suffix.lower() in AUDIO_EXTENSIONS:
                return f
        return None

    def delete_custom_track(self, track_id: str) -> bool:
        if not track_id.startswith("custom_"):
            return False
        removed = False
        for f in self.music_dir.glob(f"{track_id}.*"):
            f.unlink(missing_ok=True)
            removed = True
        return removed

"""Music-reactive keyboard lighting.

Audio is captured with `parec` from the monitor of the default output (i.e. whatever
you are playing), downmixed to 8 kHz mono. A cheap bass filter plus an adaptive
threshold detects kicks/beats; no numpy is required.
"""

from __future__ import annotations

import array
import math
import shutil
import subprocess
import threading
import time

RATE = 8000
BLOCK = 64                   # samples per analysis block (8 ms)
BASS_HZ = 150.0
MID_HZ = 1800.0
MIN_BEAT_GAP_S = 0.20
HISTORY_BLOCKS = 125         # ~1 s of energy history
SILENCE_RMS = 0.002          # below this (0..1) we treat the input as silence


def _alpha(cutoff_hz: float) -> float:
    return 1.0 - math.exp(-2.0 * math.pi * cutoff_hz / RATE)


class BeatAnalyzer:
    """Feed it int16 samples; read `beat_count`, `bass`, `bright` and `loud` at any time."""

    def __init__(self, sensitivity: int = 50) -> None:
        self.set_sensitivity(sensitivity)
        self._a_bass = _alpha(BASS_HZ)
        self._a_mid = _alpha(MID_HZ)
        self._lp1 = self._lp2 = self._mid = 0.0
        self._hist: list[float] = []
        self._last_beat = 0.0
        self._peak = 1e-6
        self._pending: array.array = array.array("h")

        # Shared outputs (written by the audio thread, read by the animation loop).
        self.beat_count = 0
        self.bass = 0.0       # 0..1 normalised bass level
        self.bright = 0.0     # 0..1 share of energy above the bass band (treble-ness)
        self.loud = 0.0       # 0..1 overall level
        self.last_beat_time = 0.0

    def set_sensitivity(self, sensitivity: int) -> None:
        sensitivity = max(1, min(100, sensitivity))
        # A beat is a bass block louder than `ratio` x the recent average.
        self.ratio = 2.1 - 0.95 * (sensitivity - 1) / 99   # 2.1 .. 1.15

    def feed(self, data: bytes) -> None:
        samples = array.array("h")
        samples.frombytes(data[: len(data) // 2 * 2])
        self._pending.extend(samples)
        while len(self._pending) >= BLOCK:
            block = self._pending[:BLOCK]
            del self._pending[:BLOCK]
            self._analyse(block)

    def _analyse(self, block: array.array) -> None:
        bass_e = mid_e = total_e = 0.0
        lp1, lp2, mid = self._lp1, self._lp2, self._mid
        a_b, a_m = self._a_bass, self._a_mid
        for s in block:
            x = s / 32768.0
            lp1 += a_b * (x - lp1)
            lp2 += a_b * (lp1 - lp2)       # two poles: steeper bass roll-off
            mid += a_m * (x - mid)
            bass_e += lp2 * lp2
            hi = x - mid
            mid_e += hi * hi
            total_e += x * x
        self._lp1, self._lp2, self._mid = lp1, lp2, mid

        bass_e /= BLOCK
        mid_e /= BLOCK
        total_e /= BLOCK
        now = time.monotonic()

        rms = math.sqrt(total_e)
        self.loud = min(1.0, rms * 8)
        self.bright = min(1.0, mid_e / (mid_e + bass_e + 1e-9))

        hist = self._hist
        avg = sum(hist) / len(hist) if hist else 0.0
        hist.append(bass_e)
        if len(hist) > HISTORY_BLOCKS:
            hist.pop(0)

        # Slowly decaying peak gives automatic gain control for the 0..1 level.
        self._peak = max(bass_e, self._peak * 0.998, 1e-8)
        self.bass = min(1.0, bass_e / self._peak)

        if (
            rms > SILENCE_RMS
            and bass_e > avg * self.ratio
            and bass_e > self._peak * 0.25
            and now - self._last_beat > MIN_BEAT_GAP_S
        ):
            self._last_beat = now
            self.last_beat_time = now
            self.beat_count += 1


class AudioCapture:
    """Runs parec in a thread and feeds a BeatAnalyzer. Safe to stop/start."""

    def __init__(self, analyzer: BeatAnalyzer) -> None:
        self.analyzer = analyzer
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    @staticmethod
    def available() -> bool:
        return shutil.which("parec") is not None

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()
        if self._thread:
            self._thread.join(timeout=1.0)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self._proc = subprocess.Popen(
                    [
                        "parec",
                        "--device=@DEFAULT_MONITOR@",
                        f"--rate={RATE}",
                        "--channels=1",
                        "--format=s16le",
                        "--latency-msec=20",
                    ],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                )
                assert self._proc.stdout is not None
                while not self._stop.is_set():
                    data = self._proc.stdout.read(BLOCK * 2 * 4)
                    if not data:
                        break
                    self.analyzer.feed(data)
            except OSError:
                pass
            finally:
                if self._proc and self._proc.poll() is None:
                    self._proc.terminate()
            if not self._stop.is_set():
                time.sleep(1.0)  # output device changed / pipewire restarted: retry

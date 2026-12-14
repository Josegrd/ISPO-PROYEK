"""Validator kedua dari suara: lonjakan teriakan dan benturan sebagai penguat alarm kamera.

Hanya level dan sebaran frekuensi kasar yang dihitung, di memori, dari blok mikrofon yang sudah dibuka Listener. Tidak
ada suara yang disimpan dan tidak ada transkrip; yang tersisa hanya penanda waktu ("teriak" atau "benturan").

- teriak: suara keras dan tinggi (energi dominan di atas 1 kHz) yang bertahan paling sedikit ~0,45 detik di atas lantai bising;
- benturan: lonjakan mendadak yang cepat reda (< ~0,3 detik).

Cara menggabungkan dengan kamera (suara tidak pernah membunyikan alarm sendiri, dan suara tanpa kamera tidak dicatat,
karena sekolah penuh suara keras): kejadian kamera yang juga ditemani suara dalam `jendela_s` detik diberi akhiran
"+suara" pada sumbernya. Jatuh hanya ditemani "benturan"; kekerasan boleh ditemani keduanya. Seberapa berguna suara
terbaca dari Riwayat: bandingkan tanda guru pada kejadian bersumber "+suara" dengan yang tidak.

Ambang di bawah adalah tebakan awal yang BELUM divalidasi pada rekaman kelas; setel dengan rekaman sekolah sendiri.
Dinyalakan hanya bila SAHABAT_SUARA=1. Mikrofon tetap terbuka selama itu, juga bila peringatan kata kasar dimatikan.
"""
from __future__ import annotations

import os
import threading
import time
from collections import deque
from dataclasses import replace
from typing import Callable

import numpy as np

from .alarm import Event

RATE = 16000
FRAME_S = 0.03
JENDELA_S = 6.0
SUFFIX = "+suara"
FLOOR_S = 10.0                 # lantai bising: persentil rendah level beberapa detik terakhir
FLOOR_PCT = 20
FLOOR_MIN_DB = -70.0           # tanpa ini keheningan digital membuat bunyi sekecil apa pun tampak "keras"
LONJAK_DB = 15.0               # teriak: sekian dB di atas lantai ...
TERIAK_MIN_DB = -35.0          # ... dan paling sedikit sekian dBFS mutlak
TERIAK_TINGGI = 0.5            # bagian energi di atas 1 kHz
TERIAK_S = 0.45
BENTURAN_NAIK_DB = 22.0        # benturan: naik sekian dB dari rata-rata 3 bingkai sebelumnya ...
BENTURAN_MIN_DB = -30.0
BENTURAN_REDA_DB = 12.0        # ... dan 0,3 detik kemudian sudah turun ke dalam sekian dB di atas lantai
BENTURAN_TUNGGU = 10
COOLDOWN_TERIAK_S = 3.0
COOLDOWN_BENTURAN_S = 1.5
PEMANASAN_S = 1.0              # lantai bising belum terpelajari: belum ada keputusan


def _db(rms: float) -> float:
    return 20.0 * np.log10(max(rms, 1.0) / 32768.0)


class Penganalisis:
    """Mengubah aliran blok int16 menjadi penanda ("teriak"|"benturan", waktu). Tidak menyimpan sampel."""

    def __init__(self, rate: int = RATE) -> None:
        self.rate = rate
        self._frame = int(round(FRAME_S * rate))
        self._window = np.hanning(self._frame)
        self._freqs = np.fft.rfftfreq(self._frame, 1.0 / rate)
        self._pending = np.zeros(0, dtype=np.int16)
        self._levels: deque[float] = deque(maxlen=int(FLOOR_S / FRAME_S))
        self._recent: deque[float] = deque(maxlen=3)
        self._run = 0                                  # bingkai berturut-turut yang keras dan tinggi
        self._onset = False                            # lonjakan mendadak menunggu keputusan benturan
        self._after: list[float] = []
        self._last = {"teriak": float("-inf"), "benturan": float("-inf")}
        self.level_db = FLOOR_MIN_DB                   # level bingkai terakhir, untuk layar

    def _floor(self) -> float:
        if len(self._levels) < 10:
            return FLOOR_MIN_DB
        return max(float(np.percentile(self._levels, FLOOR_PCT)), FLOOR_MIN_DB)

    def feed(self, samples: np.ndarray, t_end: float) -> list[tuple[str, float]]:
        data = np.concatenate([self._pending, np.asarray(samples, dtype=np.int16).ravel()])
        whole = len(data) // self._frame * self._frame
        self._pending = data[whole:]
        count = whole // self._frame
        out: list[tuple[str, float]] = []
        for k in range(count):
            frame = data[k * self._frame:(k + 1) * self._frame].astype(np.float64)
            out.extend(self._step(frame, t_end - (count - 1 - k) * FRAME_S))
        return out

    def _step(self, frame: np.ndarray, t: float) -> list[tuple[str, float]]:
        out: list[tuple[str, float]] = []
        level = _db(float(np.sqrt(np.mean(frame ** 2))))
        self.level_db = level
        floor = self._floor()
        warm = len(self._levels) * FRAME_S >= PEMANASAN_S
        spectrum = np.abs(np.fft.rfft(frame * self._window)) ** 2
        total = float(spectrum.sum())
        high = float(spectrum[self._freqs >= 1000.0].sum()) / total if total > 0 else 0.0

        if warm and level >= floor + LONJAK_DB and level >= TERIAK_MIN_DB and high >= TERIAK_TINGGI:
            self._run += 1
        else:
            self._run = 0
        if self._run * FRAME_S >= TERIAK_S and t - self._last["teriak"] >= COOLDOWN_TERIAK_S:
            self._last["teriak"] = t
            out.append(("teriak", t))

        if self._onset:
            self._after.append(level)
            if len(self._after) >= BENTURAN_TUNGGU:
                if max(self._after[-3:]) < floor + BENTURAN_REDA_DB and t - self._last["benturan"] >= COOLDOWN_BENTURAN_S:
                    self._last["benturan"] = t
                    out.append(("benturan", t))
                self._onset, self._after = False, []
        elif (warm and len(self._recent) == 3 and level >= BENTURAN_MIN_DB
              and level - float(np.mean(self._recent)) >= BENTURAN_NAIK_DB):
            self._onset, self._after = True, []

        self._recent.append(level)
        self._levels.append(level)
        return out


class ValidatorSuara:
    def __init__(self, clock: Callable[[], float] = time.monotonic, jendela_s: float = JENDELA_S,
                 rate: int = RATE) -> None:
        self.jendela_s = jendela_s
        self._clock = clock
        self._analis = Penganalisis(rate)
        self._lock = threading.Lock()
        self._tanda: deque[tuple[float, str]] = deque(maxlen=100)

    @classmethod
    def dari_env(cls, env=os.environ) -> "ValidatorSuara | None":
        return cls() if env.get("SAHABAT_SUARA", "").strip() == "1" else None

    def terima_blok(self, block: np.ndarray, t: float | None = None) -> None:
        """Satu blok dari mikrofon (dipanggil Listener di utas mikrofon)."""
        t = self._clock() if t is None else t
        found = self._analis.feed(block, t)
        if found:
            with self._lock:
                self._tanda.extend((ft, kind) for kind, ft in found)

    def status(self) -> dict:
        """Untuk layar: level suara sekarang dan penanda terakhir (teriak atau benturan)."""
        with self._lock:
            last = self._tanda[-1] if self._tanda else None
        return {"level_db": round(float(self._analis.level_db), 1), "terakhir": last[1] if last else None,
                "umur_s": round(self._clock() - last[0], 1) if last else None}

    def padukan(self, t: float, events: list[Event]) -> list[Event]:
        """Kejadian kamera yang ditemani suara dalam `jendela_s` detik diberi akhiran "+suara" pada sumbernya."""
        with self._lock:
            tanda = list(self._tanda)
        out = []
        for e in events:
            ok = {"benturan"} if e.kind == "fall" else {"teriak", "benturan"}
            seen = any(kind in ok and abs(t - ts) <= self.jendela_s for ts, kind in tanda)
            out.append(replace(e, source=e.source + SUFFIX) if seen and SUFFIX not in e.source else e)
        return out

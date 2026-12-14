"""Pekerja latar yang meminta pendapat kedua AI atas kejadian kekerasan, tanpa pernah menghambat alarm.

Alur satu kejadian (di utas pekerja): tunggu bingkai sesudah kejadian, ambil frame dari penyangga Riwayat, SAMARKAN semua
orang (sahabat.anonim), kirim ke model, kembalikan `Hasil`. Frame tanpa orang terdeteksi atau yang tidak bisa disamarkan
TIDAK dikirim; bila tak ada satu pun frame aman, hasilnya "galat" (dan Engine tetap membunyikan alarm).

Pengaman: pemutus otomatis setelah beberapa galat beruntun, batas panggilan per hari, dan tenggat per kejadian. Semua
kegagalan berujung pada "galat" (alarm tetap berbunyi); tidak ada jalur yang meredam alarm karena kegagalan.

Dinyalakan hanya dengan SAHABAT_AI=1 dan berkas kunci. Mode anotasi (bawaan): alarm berbunyi seketika, AI hanya mencatat
pendapat. Mode redam (SAHABAT_AI_REDAM=1): alarm kekerasan ditahan sampai AI menjawab atau tenggat habis, dan hanya
diredam bila AI yakin ini BUKAN kekerasan. Jatuh tidak pernah ditahan.
"""
from __future__ import annotations

import os
import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
from typing import Callable

import cv2
import numpy as np

from . import ai_penilai
from .anonim import jumlah_tak_tersamarkan, samarkan

SEBELUM_S, SESUDAH_S = 1.5, 2.5          # jendela frame di sekitar kejadian
N_FRAME = 6
LEBAR = 640
JPEG_QUALITY = 80
GALAT_BERUNTUN_MAKS = 3
MATI_SEMENTARA_S = 300.0
TENANG_REDAM_S = 20.0                    # pasangan yang diredam tidak memicu lagi selama ini
MODEL_BAWAAN = "claude-haiku-5-5"


@dataclass
class Hasil:
    key: int
    jawaban: ai_penilai.Jawaban
    model: str


def pilih_indeks(waktu: list[float], t_event: float, n: int = N_FRAME) -> list[int]:
    """Indeks `n` frame tersebar rata di [t_event - 1,5, t_event + 2,5], tanpa ulang."""
    if not waktu:
        return []
    lo, hi = max(waktu[0], t_event - SEBELUM_S), min(waktu[-1], t_event + SESUDAH_S)
    if hi < lo:
        lo = hi = min(max(t_event, waktu[0]), waktu[-1])
    arr, picked = np.asarray(waktu), []
    for target in np.linspace(lo, hi, max(1, n)):
        i = int(np.abs(arr - target).argmin())
        if i not in picked:
            picked.append(i)
    return picked


def siapkan_frame(frames: list[tuple[float, bytes, dict | None]], t_event: float, n: int = N_FRAME,
                  lebar: int = LEBAR) -> list[bytes]:
    """JPEG tersamarkan dari frame penyangga. Frame yang tidak bisa dipastikan aman dilewati."""
    out = []
    for i in pilih_indeks([f[0] for f in frames], t_event, n):
        _, jpeg, overlay = frames[i]
        people = (overlay or {}).get("orang") or []
        if not people or jumlah_tak_tersamarkan(people):        # tanpa orang terdeteksi, wajah bisa lolos: jangan kirim
            continue
        image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            continue
        safe = samarkan(image, people, "kepala")
        if safe.shape[1] > lebar:
            safe = cv2.resize(safe, (lebar, round(safe.shape[0] * lebar / safe.shape[1])), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".jpg", safe, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
        if ok:
            out.append(buf.tobytes())
    return out


class Verifikator:
    def __init__(self, ambil_frame: Callable[[str, float, float], list], siap: Callable[[], bool], kunci: str, *,
                 model: str = MODEL_BAWAAN, url: str = ai_penilai.URL_BAWAAN, menahan: bool = False,
                 ambang: float = ai_penilai.AMBANG_REDAM, batas_s: float = 10.0, batas_hari: int = 200,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 tanya: Callable = ai_penilai.tanya, workers: int = 2) -> None:
        self.menahan, self.ambang, self.batas_s, self.model = menahan, ambang, batas_s, model
        self.tenang_s = TENANG_REDAM_S
        self._ambil, self._siap, self._kunci, self._url = ambil_frame, siap, kunci, url
        self._batas_hari, self._clock, self._sleep, self._tanya = batas_hari, clock, sleep, tanya
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="ai-verifikasi")
        self._selesai: queue.Queue[Hasil] = queue.Queue()
        self._lock = threading.Lock()
        self._menunggu = 0
        self._galat_beruntun = 0
        self._mati_sampai = float("-inf")
        self._hari, self._hitung_hari = date.today(), 0
        self._terakhir: tuple[ai_penilai.Jawaban, float] | None = None

    @classmethod
    def dari_env(cls, ambil_frame, siap, env=os.environ) -> "Verifikator | None":
        if env.get("SAHABAT_AI", "").strip() != "1":
            return None
        kunci = ai_penilai.baca_kunci(env=env)
        if kunci is None:
            return None
        def angka(name, default, cast):
            try:
                return cast(env.get(name, default))
            except (TypeError, ValueError):
                return cast(default)
        return cls(ambil_frame, siap, kunci, model=env.get("SAHABAT_AI_MODEL", MODEL_BAWAAN),
                   url=env.get("SAHABAT_AI_URL", ai_penilai.URL_BAWAAN), menahan=env.get("SAHABAT_AI_REDAM", "") == "1",
                   ambang=angka("SAHABAT_AI_AMBANG", ai_penilai.AMBANG_REDAM, float),
                   batas_s=angka("SAHABAT_AI_TUNGGU_S", 10.0, float), batas_hari=angka("SAHABAT_AI_BATAS_HARI", 200, int))

    # ---- dipakai Engine ---------------------------------------------------------------

    def siap_menerima(self) -> bool:
        """Apakah satu kejadian baru akan diterima (tidak diputus, klip aktif, belum melebihi batas harian)."""
        with self._lock:
            if self._clock() < self._mati_sampai or not self._siap():
                return False
            return not (date.today() == self._hari and self._hitung_hari >= self._batas_hari)

    def ajukan(self, key: int, kamera: str, t_event: float) -> bool:
        """Minta pendapat atas satu kejadian. False = tidak akan ada jawaban (mati, penuh, tanpa frame): Engine harus
        membunyikan alarm seperti biasa."""
        now = self._clock()
        with self._lock:
            if now < self._mati_sampai or not self._siap():
                return False
            if date.today() != self._hari:
                self._hari, self._hitung_hari = date.today(), 0
            if self._hitung_hari >= self._batas_hari:
                return False
            self._hitung_hari += 1
            self._menunggu += 1
        self._pool.submit(self._kerja, key, kamera, t_event, t_event + self.batas_s)
        return True

    def atur_mode(self, menahan: bool) -> None:
        """Ganti antara mode anotasi (False) dan redam (True). Kejadian yang sudah ditahan tetap dibatasi tenggatnya."""
        self.menahan = bool(menahan)

    def selesai(self) -> list[Hasil]:
        out = []
        while True:
            try:
                out.append(self._selesai.get_nowait())
            except queue.Empty:
                return out

    def status(self) -> dict:
        with self._lock:
            last = self._terakhir
            return {"mode": "redam" if self.menahan else "anotasi", "model": self.model, "menunggu": self._menunggu,
                    "panggilan_hari": self._hitung_hari, "mati_s": max(0.0, round(self._mati_sampai - self._clock(), 0))
                    if self._clock() < self._mati_sampai else 0.0,
                    "terakhir": None if last is None else {"kejadian": last[0].kejadian, "keyakinan": last[0].keyakinan,
                                                           "alasan": last[0].alasan,
                                                           "umur_s": round(self._clock() - last[1], 1)}}

    def tutup(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)

    # ---- utas pekerja -------------------------------------------------------------------

    def _kerja(self, key: int, kamera: str, t_event: float, deadline: float) -> None:
        try:
            jawaban = self._nilai(kamera, t_event, deadline)
        except Exception as exc:                                  # apa pun yang gagal: galat, bukan peredaman
            jawaban = ai_penilai.Jawaban("galat", galat=type(exc).__name__)
        with self._lock:
            self._menunggu = max(0, self._menunggu - 1)
            if jawaban.kejadian == "galat":
                self._galat_beruntun += 1
                if self._galat_beruntun >= GALAT_BERUNTUN_MAKS:
                    self._mati_sampai = self._clock() + MATI_SEMENTARA_S
                    self._galat_beruntun = 0
            else:
                self._galat_beruntun = 0
            self._terakhir = (jawaban, self._clock())
        self._selesai.put(Hasil(key, jawaban, self.model))

    def _nilai(self, kamera: str, t_event: float, deadline: float) -> ai_penilai.Jawaban:
        while self._clock() < min(t_event + SESUDAH_S, deadline - 4.0):          # tunggu bingkai sesudah kejadian
            self._sleep(0.1)
        frames = siapkan_frame(self._ambil(kamera, t_event - SEBELUM_S, t_event + SESUDAH_S), t_event)
        if not frames:
            return ai_penilai.Jawaban("galat", galat="tanpa_frame_aman")
        sisa = deadline - self._clock()
        if sisa < 3.0:
            return ai_penilai.Jawaban("galat", galat="terlambat")
        return self._tanya(frames, self.model, self._kunci, self._url, timeout=min(ai_penilai.TIMEOUT_S, sisa))

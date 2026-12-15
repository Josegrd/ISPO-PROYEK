"""Suara di sekitar kata kasar, supaya bisa didengar saat klip Riwayat diputar ulang.

Hanya untuk sekolah yang admin-nya menyalakan Simpan klip DAN perekaman suara (dengan pernyataan persetujuan orang tua yang menyebut
suara). Cara kerjanya sengaja sempit:
- beberapa detik terakhir suara ditampung DI MEMORI per kamera; tidak ada yang ditulis ke disk selama tidak ada kata kasar;
- ketika kata kasar terdeteksi, jendela suara di sekitarnya (sepanjang klip videonya) disimpan sebagai berkas WAV di samping klip;
- berkas ikut aturan retensi klip (dihapus bersama catatannya) dan hanya bisa diputar oleh sekolah pemiliknya.
Tidak ada rekaman terus-menerus, dan sekolah yang tidak menyalakannya tidak pernah ditampung suaranya sama sekali.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import wave
from collections import deque
from pathlib import Path
from typing import Callable

import numpy as np

RATE = 16000
SUARA_DIR = "suara"
TTL_IZIN_S = 10.0
MAKS_BYTE_WAV = 2 * RATE * 30             # paling lama 30 detik per berkas


class CincinSuara:
    def __init__(self, toko, detik: float = 15.0, clock: Callable[[], float] = time.monotonic) -> None:
        self.toko, self.detik, self._clock = toko, detik, clock
        self._cincin: dict[tuple[int, str], deque] = {}
        self._izin: dict[int, tuple[float, bool]] = {}
        self._kunci = threading.Lock()

    def _boleh(self, sekolah_id: int) -> bool:
        sekarang = self._clock()
        cache = self._izin.get(sekolah_id)
        if cache is not None and sekarang - cache[0] < TTL_IZIN_S:
            return cache[1]
        try:
            s = self.toko.sekolah(sekolah_id)
            ok = bool(s["unggah_klip"] and s["rekam_suara"])
        except Exception:
            ok = False                                       # ragu: tidak menampung apa pun
        self._izin[sekolah_id] = (sekarang, ok)
        if not ok:
            with self._kunci:
                for k in [k for k in self._cincin if k[0] == sekolah_id]:
                    self._cincin.pop(k, None)                # dimatikan: yang sudah tertampung ikut dibuang
        return ok

    def masuk(self, sekolah_id: int, kamera: str, pcm: bytes) -> None:
        """Blok PCM int16 16 kHz mono yang baru tiba. Diabaikan bila sekolah belum menyalakan perekaman suara."""
        if len(pcm) < 2 or not self._boleh(sekolah_id):
            return
        t = self._clock()
        with self._kunci:
            ring = self._cincin.setdefault((sekolah_id, kamera), deque())
            ring.append((t, bytes(pcm[: len(pcm) // 2 * 2])))
            while ring and t - ring[0][0] > self.detik:
                ring.popleft()

    def ambil(self, sekolah_id: int, kamera: str, t0: float, t1: float) -> tuple[bytes, float]:
        """(PCM, waktu awalnya) untuk jendela [t0, t1]; kosong bila tidak ada."""
        with self._kunci:
            blok = list(self._cincin.get((sekolah_id, kamera), ()))
        pilih, mulai = [], None
        for t_akhir, data in blok:
            awal = t_akhir - len(data) / 2 / RATE
            if t_akhir < t0 or awal > t1:
                continue
            if mulai is None:
                mulai = awal
            pilih.append(data)
        return (b"".join(pilih)[:MAKS_BYTE_WAV], mulai) if pilih and mulai is not None else (b"", 0.0)

    def simpan_di_sekitar(self, sekolah_id: int, kamera: str, riwayat, rec_id: str, t_event: float,
                          tunggu_s: float | None = None) -> threading.Timer:
        """Menunggu suara SESUDAH kejadian selesai ditampung, lalu menyimpan jendela [t - sebelum, t + sesudah] sepanjang klip."""
        sebelum, sesudah = float(riwayat.before_s), float(riwayat.after_s)
        folder = Path(riwayat.folder) / SUARA_DIR

        def kerja() -> None:
            try:
                pcm, mulai = self.ambil(sekolah_id, kamera, t_event - sebelum, t_event + sesudah)
                if pcm:
                    tulis_wav(folder, rec_id, pcm, max(0.0, t_event - mulai))
            except Exception:
                pass                                         # gagal menyimpan suara tidak boleh mengganggu apa pun
        timer = threading.Timer(sesudah + 0.7 if tunggu_s is None else tunggu_s, kerja)
        timer.daemon = True
        timer.start()
        return timer


def tulis_wav(folder: Path, rec_id: str, pcm: bytes, kejadian_s: float) -> None:
    """<folder>/<id>.wav dan <id>.json ({"kejadian_s": detik kejadian di dalam suara}); atomik, izin 600."""
    folder.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f, wave.open(f, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype="<i2").tobytes())
        os.chmod(tmp, 0o600)
        os.replace(tmp, folder / f"{rec_id}.wav")
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    info = folder / f"{rec_id}.json"
    info.write_text(json.dumps({"kejadian_s": round(float(kejadian_s), 3)}), encoding="utf-8")
    try:
        os.chmod(info, 0o600)
    except OSError:
        pass


def baca_info(folder: Path, rec_id: str) -> dict | None:
    """{"kejadian_s": ...} bila suara klip ini ada; None bila tidak. `folder` = folder Riwayat sekolah."""
    try:
        if not (folder / SUARA_DIR / f"{rec_id}.wav").is_file():
            return None
        return {"kejadian_s": float(json.loads((folder / SUARA_DIR / f"{rec_id}.json").read_text(encoding="utf-8"))["kejadian_s"])}
    except (OSError, ValueError, KeyError, TypeError):
        return None

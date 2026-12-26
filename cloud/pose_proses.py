"""Model pose di PROSES TERPISAH per kamera, dipasangkan ke kelompok inti miliknya sendiri.

Uji beban di VPS (8 vCPU): satu proses per kamera mencapai total 43-63 penilaian/detik, sedangkan semua model dalam SATU proses hanya 15-21
(thread OpenVINO berbagi satu kolam dalam proses, dan memasang afinitas per thread tidak menolong). Karena itu tiap sesi kamera mendapat
proses pekerjanya sendiri. Objeknya dipakai Engine persis seperti YoloPose (`detect`, `reset`); `tutup()` mengakhiri pekerjanya.
Dinyalakan dengan SAHABAT_CLOUD_POSE_PROSES=1 (bawaan mati sampai terukur di server).
"""
from __future__ import annotations

import multiprocessing as mp
import os
import threading
import weakref

SIAP_MAKS_S = 180.0                 # memuat model + pemanasan di CPU yang sedang sibuk bisa lama


class PengaturInti:
    """Membagi inti ke kelompok tetap; tiap pekerja memegang satu kelompok sampai selesai (kelompok tidak dipakai dua pekerja)."""

    def __init__(self, inti: list[int], jumlah_kelompok: int) -> None:
        from .uji_beban import bagi_inti
        self._kelompok = bagi_inti(sorted(inti), max(1, jumlah_kelompok))
        self._dipakai: set[int] = set()
        self._kunci = threading.Lock()

    def ambil(self) -> tuple[int, list[int]]:
        with self._kunci:
            for i, grup in enumerate(self._kelompok):
                if i not in self._dipakai:
                    self._dipakai.add(i)
                    return i, grup
            return -1, self._kelompok[0]                    # semua terpakai: berbagi, lebih baik daripada gagal

    def lepas(self, indeks: int) -> None:
        with self._kunci:
            self._dipakai.discard(indeks)


def _pekerja(conn, imgsz: int, inti: list[int] | None, buat) -> None:
    try:
        if inti and hasattr(os, "sched_setaffinity"):
            os.sched_setaffinity(0, set(inti))
        if buat is None:
            from sahabat.pose import YoloPose
            buat = YoloPose
        pose = buat(imgsz)
        conn.send(("siap", None))
    except BaseException as exc:                              # noqa: BLE001 - induk harus tahu gagalnya
        conn.send(("err", f"{exc.__class__.__name__}: {exc}"))
        return
    while True:
        try:
            pesan = conn.recv()
        except EOFError:
            return                                            # induk sudah tidak ada
        if pesan is None:
            return
        perintah, isi = pesan
        try:
            if perintah == "detect":
                conn.send(("ok", pose.detect(isi)))
            elif perintah == "reset":
                if hasattr(pose, "reset"):
                    pose.reset()
                conn.send(("ok", None))
        except BaseException as exc:                          # noqa: BLE001
            conn.send(("err", f"{exc.__class__.__name__}: {exc}"))


def _akhiri(proses, conn, pengatur, indeks) -> None:
    try:
        conn.send(None)
    except (OSError, ValueError):
        pass
    proses.join(timeout=3)
    if proses.is_alive():
        proses.terminate()
        proses.join(timeout=3)
    try:
        conn.close()
    except OSError:
        pass
    if pengatur is not None and indeks >= 0:
        pengatur.lepas(indeks)


class PoseProses:
    def __init__(self, imgsz: int, pengatur: PengaturInti | None = None, buat=None) -> None:
        indeks, inti = pengatur.ambil() if pengatur is not None else (-1, None)
        ctx = mp.get_context("spawn")                         # fork dari proses berutas banyak (OpenVINO, server) tidak aman
        self._conn, anak = ctx.Pipe()
        self._proses = ctx.Process(target=_pekerja, args=(anak, imgsz, inti, buat), daemon=True)
        self._proses.start()
        anak.close()
        self._kunci = threading.Lock()
        self._akhir = weakref.finalize(self, _akhiri, self._proses, self._conn, pengatur, indeks)   # sesi selesai dan mesin dibuang: pekerja ikut berhenti
        if not self._conn.poll(SIAP_MAKS_S):
            self.tutup()
            raise TimeoutError("Pekerja pose tidak siap tepat waktu.")
        status, isi = self._conn.recv()
        if status != "siap":
            self.tutup()
            raise RuntimeError(f"Pekerja pose gagal dimulai: {isi}")

    def _panggil(self, perintah: str, isi=None):
        with self._kunci:
            self._conn.send((perintah, isi))
            status, hasil = self._conn.recv()
        if status != "ok":
            raise RuntimeError(f"Pekerja pose: {hasil}")
        return hasil

    def detect(self, frame):
        return self._panggil("detect", frame)

    def reset(self) -> None:
        self._panggil("reset")

    def tutup(self) -> None:
        self._akhir()

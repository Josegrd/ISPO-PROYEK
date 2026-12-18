"""Penyiaran status kamera ke halaman guru satu sekolah (di memori; tidak ada yang ditulis ke disk).

Sumber kamera mana pun (browser atau penghubung CCTV) melaporkan statusnya ke sini; tiap halaman guru yang terbuka
mendapat gambaran awal lalu pembaruan. Aturan:
- sekolah A tidak pernah menerima status sekolah B (semua kunci diawali sekolah_id);
- pembaruan dibatasi (paling sering tiap `jeda_s` per kamera) kecuali ada perubahan yang penting: status bar berubah atau
  alarm baru, yang selalu diteruskan seketika;
- antrean penonton dibatasi; yang lambat kehilangan pembaruan lama, bukan memori server.
Semua pemanggil berjalan di satu event loop, jadi tidak perlu kunci.
"""
from __future__ import annotations

import asyncio
import time
from typing import Awaitable, Callable

MAKS_ANTREAN = 200


class Hub:
    def __init__(self, clock: Callable[[], float] = time.monotonic, jeda_s: float = 0.5,
                 pada_alarm: Callable[[int, str, str, float], object] | None = None) -> None:
        self._clock, self.jeda_s = clock, jeda_s
        self.pada_alarm = pada_alarm                           # (sekolah_id, jenis, nama kamera, waktu): mis. notifikasi WhatsApp
        self._kamera: dict[int, dict[str, dict]] = {}          # sekolah_id -> kunci -> {nama, jenis, status}
        self._penonton: dict[int, set[asyncio.Queue]] = {}
        self._terakhir: dict[tuple[int, str], tuple[float, str, int]] = {}   # (sekolah, kunci) -> (waktu, bar, alarm_seq)
        self._ack: dict[tuple[int, str], Callable[[], Awaitable[bool]]] = {}  # (sekolah, kunci) -> menutup alarm kamera itu
        self._sensor: dict[int, dict[str, dict]] = {}          # sekolah_id -> kunci -> {nama, tingkat, skor, paket, rssi}
        self._terlewat: dict[tuple[int, str], Callable[[], Awaitable[tuple[str, str]]]] = {}   # (sekolah, kunci) -> simpan kejadian terlewat

    # ---- penonton ----
    def daftar_penonton(self, sekolah_id: int) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=MAKS_ANTREAN)
        self._penonton.setdefault(sekolah_id, set()).add(q)
        return q

    def lepas_penonton(self, sekolah_id: int, q: asyncio.Queue) -> None:
        antrean = self._penonton.get(sekolah_id)
        if antrean is not None:
            antrean.discard(q)
            if not antrean:
                del self._penonton[sekolah_id]

    def jumlah_penonton(self, sekolah_id: int) -> int:
        return len(self._penonton.get(sekolah_id, ()))

    def _kirim(self, sekolah_id: int, pesan: dict) -> None:
        for q in list(self._penonton.get(sekolah_id, ())):
            if q.full():
                try:
                    q.get_nowait()                      # penonton lambat: buang yang tertua
                except asyncio.QueueEmpty:
                    pass
            try:
                q.put_nowait(pesan)
            except asyncio.QueueFull:
                pass

    # ---- kamera ----
    def snapshot(self, sekolah_id: int) -> list[dict]:
        return [{"kunci": k, "nama": v["nama"], "jenis": v["jenis"], "status": v["status"]}
                for k, v in sorted(self._kamera.get(sekolah_id, {}).items())]

    def kamera_muncul(self, sekolah_id: int, kunci: str, nama: str, jenis: str) -> None:
        self._kamera.setdefault(sekolah_id, {})[kunci] = {"nama": nama, "jenis": jenis, "status": None}
        self._kirim(sekolah_id, {"tipe": "daftar", "kamera": self.snapshot(sekolah_id)})

    def kamera_hilang(self, sekolah_id: int, kunci: str) -> None:
        if self._kamera.get(sekolah_id, {}).pop(kunci, None) is None:
            return
        if not self._kamera[sekolah_id]:
            del self._kamera[sekolah_id]
        self._terakhir.pop((sekolah_id, kunci), None)
        self._ack.pop((sekolah_id, kunci), None)
        self._terlewat.pop((sekolah_id, kunci), None)
        self._kirim(sekolah_id, {"tipe": "hilang", "kunci": kunci})

    def daftar_ack(self, sekolah_id: int, kunci: str, fn: Callable[[], Awaitable[bool]]) -> None:
        """Pemilik kamera mendaftarkan cara menutup alarmnya, supaya halaman guru mana pun bisa menekan "Sudah diperiksa"."""
        self._ack[(sekolah_id, kunci)] = fn

    def sensor(self, sekolah_id: int, kunci: str, nama: str, data: dict) -> None:
        """Ringkasan sensor WiFi dari penghubung (sudah divalidasi pemanggil). Diteruskan ke halaman guru sekolah itu saja."""
        info = {"nama": nama, **data}
        self._sensor.setdefault(sekolah_id, {})[kunci] = info
        self._kirim(sekolah_id, {"tipe": "sensor", "kunci": kunci, **info})

    def sensor_hilang(self, sekolah_id: int, kunci: str) -> None:
        if self._sensor.get(sekolah_id, {}).pop(kunci, None) is None:
            return
        if not self._sensor[sekolah_id]:
            del self._sensor[sekolah_id]
        self._kirim(sekolah_id, {"tipe": "sensor_hilang", "kunci": kunci})

    def snapshot_sensor(self, sekolah_id: int) -> list[dict]:
        return [{"kunci": k, **v} for k, v in self._sensor.get(sekolah_id, {}).items()]

    def daftar_terlewat(self, sekolah_id: int, kunci: str, fn: Callable[[], Awaitable[tuple[str, str]]]) -> None:
        self._terlewat[(sekolah_id, kunci)] = fn

    async def terlewat(self, sekolah_id: int, kunci: str) -> tuple[str, str] | None:
        """Menyimpan kejadian terlewat satu kamera: (status, id) atau None bila kameranya tidak ada (kunci dicari di sekolah pemanggil)."""
        fn = self._terlewat.get((sekolah_id, kunci))
        return None if fn is None else await fn()

    async def ack(self, sekolah_id: int, kunci: str) -> bool | None:
        """Menutup alarm satu kamera: True bila ada alarm yang ditutup, False bila tidak ada alarm, None bila kameranya tidak ada.
        Kunci selalu dicari di dalam sekolah pemanggil, jadi tidak bisa menyentuh sekolah lain."""
        fn = self._ack.get((sekolah_id, kunci))
        return None if fn is None else bool(await fn())

    def kata(self, sekolah_id: int, kunci: str, nama: str, teks: str, jenis: str = "kata_kasar") -> None:
        """Peringatan kata kasar / bullying verbal / suara darurat (SUDAH tersensor) dari audio satu kamera, ke halaman guru
        sekolah itu saja."""
        if kunci in self._kamera.get(sekolah_id, {}):
            self._kirim(sekolah_id, {"tipe": "kata", "kunci": kunci, "nama": nama, "teks": teks, "jenis": jenis})
            if self.pada_alarm is not None:
                try:
                    self.pada_alarm(sekolah_id, jenis, nama, time.time())
                except Exception:                              # pemberi kabar tidak boleh mengganggu penyiaran
                    pass

    def status(self, sekolah_id: int, kunci: str, status: dict) -> None:
        """Pembaruan dari satu kamera. Diteruskan bila ada perubahan penting, atau sudah lewat `jeda_s`."""
        info = self._kamera.get(sekolah_id, {}).get(kunci)
        if info is None or not status.get("ok") or "bar" not in status:
            return
        info["status"] = {k: status[k] for k in ("bar", "text", "fps", "people", "slow", "alarm_seq", "slow_text", "jenis_alarm",
                                                 "dikenali", "hemat") if k in status}
        sekarang = self._clock()
        waktu, bar, alarm = self._terakhir.get((sekolah_id, kunci), (-1e9, None, -1))
        penting = status["bar"] != bar or status.get("alarm_seq") != alarm
        if penting and status["bar"] in ("jatuh", "kekerasan") and self.pada_alarm is not None:
            try:
                orang = status.get("dikenali") or ()
                self.pada_alarm(sekolah_id, status.get("jenis_alarm") or status["bar"], info["nama"], time.time(), *([orang] if orang else []))
            except Exception:                                  # pemberi kabar tidak boleh mengganggu penyiaran status
                pass
        if not penting and sekarang - waktu < self.jeda_s:
            return
        self._terakhir[(sekolah_id, kunci)] = (sekarang, status["bar"], status.get("alarm_seq"))
        self._kirim(sekolah_id, {"tipe": "status", "kunci": kunci, "nama": info["nama"], "jenis": info["jenis"], **info["status"]})

"""Pemicu sensor WiFi (ESP32) untuk kamera: kamera yang dikaitkan dengan sensor dinilai penuh saat ada gerak, boleh dinilai pelan
saat ruangan benar-benar sepi (bila admin menyalakan mode hemat), dan AI penentu boleh memindai saat sensor merasakan gerak.

Aturannya sengaja berhati-hati: sensor yang hilang, basi, belum dikalibrasi, atau "tanpa data" dianggap TAK PASTI, dan tak pasti selalu
berarti laju penuh. Putus singkat (papan RuView kadang diam 3-5 dtk) hanya menjeda hitungan tenang; putus lebih lama atau gerak
mengulangnya dari nol. Mode hemat hanya berlaku bila semua sensor terkait tenang DAN kamera tidak melihat orang selama 30 dtk, jadi
selama ada orang di gambar penilaian kekerasan dan jatuh tidak berubah sama sekali.

StatusSensor ditulis dari event loop (ringkasan tiap detik dari penghubung) dan dibaca dari thread sesi kamera; kuncinya kecil.
"""
from __future__ import annotations

import re
import threading
import time
from collections import deque

GERAK_TAHAN_S = 10.0          # laporan ada_gerak dianggap masih berlaku selama ini
PUTUS_SINGKAT_S = 10.0        # data sensor putus selama paling lama ini hanya menjeda hitungan tenang (papan sering diam 3-5 dtk)
SEGAR_S = 5.0                 # laporan lebih tua dari ini = basi (penghubung melapor tiap detik)
SIMPAN_S = 120.0              # riwayat ringkasan per sensor untuk data latih
TENANG_HEMAT_S = 30.0         # sensor tenang paling sedikit selama ini sebelum hemat
KOSONG_HEMAT_S = 30.0         # tanpa orang terlihat paling sedikit selama ini sebelum hemat
HEMAT_ANTAR_S = 0.5           # jarak antar penilaian saat hemat (±2 per detik)
MAKS_TERKAIT = 4
POLA_KUNCI = re.compile(r"^sensor:\d{1,9}:[0-3]$")


def kunci_sah(nilai) -> list[str] | None:
    """Daftar kunci sensor dari halaman admin: list berisi paling banyak MAKS_TERKAIT kunci `sensor:<perangkat>:<0-3>` yang berbeda."""
    if not isinstance(nilai, list) or len(nilai) > MAKS_TERKAIT:
        return None
    if not all(isinstance(k, str) and POLA_KUNCI.match(k) for k in nilai) or len(set(nilai)) != len(nilai):
        return None
    return list(nilai)


class StatusSensor:
    def __init__(self, clock=time.monotonic) -> None:
        self._clock = clock
        self._kunci = threading.Lock()
        self._data: dict[tuple[int, str], deque] = {}          # (sekolah, kunci) -> deque[(t, ringkasan)]
        self._gerak: dict[tuple[int, str], float] = {}         # waktu laporan ada_gerak terakhir

    def catat(self, sekolah_id: int, kunci: str, data: dict, t: float | None = None) -> None:
        t = self._clock() if t is None else t
        isi = {k: data.get(k) for k in ("tingkat", "skor", "paket", "rssi")}
        with self._kunci:
            dq = self._data.setdefault((sekolah_id, kunci), deque())
            dq.append((t, isi))
            while dq and t - dq[0][0] > SIMPAN_S:
                dq.popleft()
            if isi["tingkat"] == "ada_gerak":
                self._gerak[(sekolah_id, kunci)] = t

    def hilang(self, sekolah_id: int, kunci: str) -> None:
        with self._kunci:
            self._data.pop((sekolah_id, kunci), None)
            self._gerak.pop((sekolah_id, kunci), None)

    def keadaan(self, sekolah_id: int, kunci: list[str], t: float) -> str:
        """"gerak" bila salah satu sensor terkait bergerak belum lama ini; "tenang" bila SEMUA segar dan tenang; selain itu "tak_pasti"."""
        if not kunci:
            return "tak_pasti"
        semua_tenang = True
        with self._kunci:
            for k in kunci:
                if t - self._gerak.get((sekolah_id, k), float("-inf")) <= GERAK_TAHAN_S and (sekolah_id, k) in self._data:
                    return "gerak"
                dq = self._data.get((sekolah_id, k))
                if not dq or t - dq[-1][0] > SEGAR_S or dq[-1][1]["tingkat"] != "tenang":
                    semua_tenang = False
        return "tenang" if semua_tenang else "tak_pasti"

    def ringkas(self, sekolah_id: int, kunci: list[str], t_acuan: float, t0: float, t1: float) -> list[dict]:
        hasil = []
        with self._kunci:
            for k in kunci:
                for t, isi in self._data.get((sekolah_id, k), ()):
                    if t0 <= t <= t1:
                        hasil.append({"sensor": k, "dt": round(t - t_acuan, 1), **isi})
        return sorted(hasil, key=lambda x: (x["dt"], x["sensor"]))


class PemicuSensor:
    """Kaitan satu kamera dengan sensor-sensornya (dibuat ulang tiap kali admin mengubah kaitan)."""

    def __init__(self, status: StatusSensor, sekolah_id: int, kunci: list[str], hemat: bool) -> None:
        self.status, self.sekolah_id, self.kunci, self.hemat = status, sekolah_id, list(kunci), bool(hemat)
        self._tenang_sejak: float | None = None
        self._kosong_sejak: float | None = None
        self._putus_sejak: float | None = None

    def keadaan(self, t: float) -> str:
        return self.status.keadaan(self.sekolah_id, self.kunci, t)

    def gerak(self, t: float) -> bool:
        return self.keadaan(t) == "gerak"

    def boleh_hemat(self, t: float, orang: int, alarm: bool) -> bool:
        if orang > 0 or alarm:
            self._kosong_sejak = None
        elif self._kosong_sejak is None:
            self._kosong_sejak = t
        keadaan = self.keadaan(t)
        if keadaan == "tenang":
            if self._tenang_sejak is None:
                self._tenang_sejak = t
            elif self._putus_sejak is not None:                # putus singkat selesai: lama putusnya tidak ikut dihitung tenang
                self._tenang_sejak += t - self._putus_sejak
            self._putus_sejak = None
        elif keadaan == "gerak":
            self._tenang_sejak = self._putus_sejak = None
        else:                                                  # tak pasti: laju penuh, hitungan tenang dijeda paling lama PUTUS_SINGKAT_S
            if self._putus_sejak is None:
                self._putus_sejak = t
            if t - self._putus_sejak > PUTUS_SINGKAT_S:
                self._tenang_sejak = None
            return False
        if not self.hemat or self._tenang_sejak is None or self._kosong_sejak is None:
            return False
        return t - self._tenang_sejak >= TENANG_HEMAT_S and t - self._kosong_sejak >= KOSONG_HEMAT_S

    def mode(self, t: float, orang: int, alarm: bool) -> tuple[bool, str]:
        """(hemat?, alasan) untuk rekaman aktivitas. Alasan laju penuh: ada_orang (ada objek di sekitar), alarm, gerak_sensor, hemat_mati
        (admin belum menyalakan hemat), sensor_tak_pasti (sensor hilang atau belum dikalibrasi), menunggu_sepi (sepi tetapi belum cukup lama).
        Alasan hemat: sepi."""
        hemat = self.boleh_hemat(t, orang, alarm)
        if hemat:
            return True, "sepi"
        if orang > 0:
            return False, "ada_orang"
        if alarm:
            return False, "alarm"
        keadaan = self.keadaan(t)
        if keadaan == "gerak":
            return False, "gerak_sensor"
        if not self.hemat:
            return False, "hemat_mati"
        if keadaan == "tak_pasti":
            return False, "sensor_tak_pasti"
        return False, "menunggu_sepi"

    def ringkas(self, t_acuan: float, t0: float, t1: float) -> list[dict]:
        return self.status.ringkas(self.sekolah_id, self.kunci, t_acuan, t0, t1)

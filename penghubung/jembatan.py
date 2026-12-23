"""Jembatan antara jendela Penyambung (antarmuka.py) dan Penyambung yang berjalan di latar (inti.py) untuk sensor WiFi lewat USB.

Port USB hanya boleh dipegang satu program, yaitu Penyambung di latar. Jadi jendela tidak membukanya sendiri: Penyambung menulis keadaan
sensor ke berkas status tiap detik, dan jendela menulis permintaan kalibrasi ke berkas permintaan yang dibaca Penyambung. Isinya hanya
status ringkas (tingkat, skor, paket per detik), tidak pernah data CSI mentah.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from . import inti

SEGAR_S = 5.0                         # status lebih tua dari ini dianggap Penyambung latar tidak berjalan
KALIBRASI_MIN_S, KALIBRASI_MAKS_S = 10, 120
KALIBRASI_BAWAAN_S = 60


def _jalur(nama: str) -> Path:
    return inti.folder_konfig() / nama


def jalur_status() -> Path:
    return _jalur("sensor_status.json")


def jalur_minta() -> Path:
    return _jalur("sensor_minta.json")


def _tulis(path: Path, isi: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    sementara = path.with_name(path.name + ".tmp")
    sementara.write_text(json.dumps(isi), encoding="utf-8")
    os.replace(sementara, path)                                  # atomik: pembaca tidak pernah melihat berkas setengah jadi


def _baca(path: Path) -> dict | None:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) else None


def jalur_masalah() -> Path:
    return _jalur("sambungan_masalah.json")


def tulis_masalah(pesan: str) -> None:
    """Penyambung latar berhenti selamanya (akses dicabut atau digantikan): jendela membacanya supaya tidak berbohong "tersambung"."""
    _tulis(jalur_masalah(), {"pesan": str(pesan)[:300], "waktu": time.time()})


def baca_masalah() -> str:
    d = _baca(jalur_masalah())
    return str(d.get("pesan") or "") if d else ""


def hapus_masalah() -> None:
    try:
        jalur_masalah().unlink()
    except OSError:
        pass


def tulis_status(sensor: list[dict], waktu: float | None = None) -> None:
    _tulis(jalur_status(), {"waktu": time.time() if waktu is None else waktu, "sensor": sensor})


def baca_status(sekarang: float | None = None) -> dict:
    """{"hidup": bool, "sensor": {id: {...}}}. hidup=False bila berkas tidak ada atau sudah basi (Penyambung latar tidak berjalan)."""
    d = _baca(jalur_status())
    if not d:
        return {"hidup": False, "sensor": {}}
    umur = (time.time() if sekarang is None else sekarang) - float(d.get("waktu") or 0)
    daftar = {int(x["id"]): x for x in d.get("sensor", []) if isinstance(x, dict) and isinstance(x.get("id"), int)}
    return {"hidup": 0 <= umur <= SEGAR_S, "sensor": daftar}


def minta_kalibrasi(nomor: int, detik: int = KALIBRASI_BAWAAN_S) -> None:
    detik = max(KALIBRASI_MIN_S, min(KALIBRASI_MAKS_S, int(detik)))
    _tulis(jalur_minta(), {"aksi": "kalibrasi", "id": int(nomor), "detik": detik})


def ambil_permintaan() -> dict | None:
    """Permintaan kalibrasi yang menunggu (sekali ambil, lalu dihapus), atau None."""
    d = _baca(jalur_minta())
    if d is None:
        return None
    try:
        jalur_minta().unlink()
    except OSError:
        pass
    if d.get("aksi") != "kalibrasi" or not isinstance(d.get("id"), int) or not isinstance(d.get("detik"), int):
        return None
    return {"id": d["id"], "detik": max(KALIBRASI_MIN_S, min(KALIBRASI_MAKS_S, d["detik"]))}

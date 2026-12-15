"""Mematikan pelaporan pemakaian bawaan pustaka pihak ketiga, supaya tidak ada data keluar tanpa sepengetahuan sekolah.

Ditemukan 15 Desember 2026 saat menguji layanan cloud:
- OpenVINO (`openvino_telemetry`) mengirim statistik pemakaian lewat Google Analytics. Bawaannya AKTIF: bila berkas
  persetujuan ~/intel/openvino_telemetry tidak ada, pustaka menganggapnya diizinkan, membuat ID klien, dan menjalankan
  proses anak untuk mengirim. Penolakan ditulis sebagai berkas itu berisi "0" (cara resmi pustaka itu sendiri).
- Ultralytics punya pengaturan `sync` (bawaan true) untuk statistik pemakaian dan laporan galat anonim.

Dipanggil sekali saat aplikasi atau layanan menyala. Gagal diam-diam bila pustakanya tidak terpasang. Yang TIDAK
dilakukan: berkas ID klien yang sudah terlanjur dibuat (~/intel/openvino_ga_cid) tidak dihapus; itu milik pengguna.
"""
from __future__ import annotations

import os

from .config import DATA_DIR


def matikan_telemetri() -> dict:
    """Mengembalikan {"openvino": bool, "ultralytics": bool}: True bila sudah dipastikan mati."""
    os.environ.setdefault("YOLO_CONFIG_DIR", str(DATA_DIR / "ultralytics"))   # sama dengan sahabat/pose.py
    return {"openvino": _openvino(), "ultralytics": _ultralytics()}


def _openvino() -> bool:
    try:
        from openvino_telemetry.utils.opt_in_checker import ConsentCheckResult, OptInChecker
    except Exception:
        return True                                 # pustakanya tidak ada: tidak ada yang perlu dimatikan
    try:
        checker = OptInChecker()
        if checker.check(False) != ConsentCheckResult.DECLINED:
            if not checker.update_result(ConsentCheckResult.DECLINED):
                return False
        return checker.check(False) == ConsentCheckResult.DECLINED
    except Exception:
        return False


def _ultralytics() -> bool:
    try:
        from ultralytics.utils import SETTINGS
    except Exception:
        return True
    try:
        if SETTINGS.get("sync"):
            SETTINGS.update(sync=False)
        return not SETTINGS.get("sync")
    except Exception:
        return False

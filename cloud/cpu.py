"""Jumlah thread inferensi yang sesuai dengan kuota CPU kontainer.

Docker `cpus: 6.0` hanyalah kuota waktu (CFS): proses tetap melihat SEMUA inti mesin induk, jadi OpenVINO dan PyTorch membuka thread sebanyak
inti induk lalu dikekang kuota. Hasilnya thread saling menunggu dan laju penilaian anjlok. Di sini kuota dibaca dari cgroup (v2 atau v1),
lalu afinitas CPU proses dikecilkan sebanyak itu (OpenVINO dan TBB menghormati afinitas) dan variabel OMP/OpenBLAS/MKL diisi.
Tanpa kuota (laptop, VM tanpa batas) tidak ada yang diubah. SAHABAT_CLOUD_CPU=<n> memaksa jumlahnya; Linux saja (macOS tidak punya afinitas).
"""
from __future__ import annotations

import math
import os
from pathlib import Path

_V2 = "/sys/fs/cgroup/cpu.max"
_V1_KUOTA, _V1_PERIODE = "/sys/fs/cgroup/cpu/cpu.cfs_quota_us", "/sys/fs/cgroup/cpu/cpu.cfs_period_us"


def _baca_berkas(path: str) -> str | None:
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError:
        return None


def kuota_cgroup(baca=_baca_berkas) -> float | None:
    """Kuota CPU kontainer dalam jumlah inti (mis. 6.0), atau None bila tidak dibatasi atau tidak terbaca."""
    try:
        v2 = baca(_V2)
        if v2:
            kuota, periode = v2.split()[:2]
            return None if kuota == "max" else int(kuota) / int(periode)
        kuota, periode = baca(_V1_KUOTA), baca(_V1_PERIODE)
        if kuota and periode and int(kuota) > 0:
            return int(kuota) / int(periode)
    except (ValueError, ZeroDivisionError):
        return None
    return None


def thread_efektif(env, inti_tersedia: int | None = None, baca=_baca_berkas) -> int:
    """Jumlah thread yang layak: SAHABAT_CLOUD_CPU bila sah, selain itu kuota cgroup (dibulatkan ke atas), tidak pernah melebihi inti yang ada."""
    ada = inti_tersedia or (len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or 1))
    try:
        paksa = int(env.get("SAHABAT_CLOUD_CPU", ""))
    except ValueError:
        paksa = 0
    if paksa >= 1:
        return min(paksa, ada)
    kuota = kuota_cgroup(baca)
    return ada if kuota is None else max(1, min(ada, math.ceil(kuota)))


def batasi(env=None, baca=_baca_berkas) -> int:
    """Terapkan pembatasan di atas pada proses ini. Panggil SEBELUM OpenVINO/PyTorch dimuat. Mengembalikan jumlah thread yang dipakai."""
    env = os.environ if env is None else env
    n = thread_efektif(env, baca=baca)
    ada = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or n)
    if hasattr(os, "sched_getaffinity") and hasattr(os, "sched_setaffinity"):
        sekarang = sorted(os.sched_getaffinity(0))
        if n < len(sekarang):
            try:
                os.sched_setaffinity(0, set(sekarang[:n]))
            except OSError:
                pass                                    # tidak boleh mengubah afinitas: thread tetap dibatasi lewat variabel di bawah
    if n < ada:
        for nama in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
            env.setdefault(nama, str(n))                # pilihan admin yang sudah ada tidak ditimpa
    return n

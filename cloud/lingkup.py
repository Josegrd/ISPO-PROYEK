"""Kunci kamera dan nomor kejadian untuk pemantauan gabungan satu grup akun.

Akun yang tidak tergabung dalam grup tidak terpengaruh: kunci dan nomor kejadiannya tetap apa adanya. Bila akun tergabung, kamera
dan kejadian milik ANGGOTA LAIN diberi awalan "S<id akun>_" supaya tidak bertabrakan dengan milik sendiri. Setiap awalan yang
datang dari halaman diperiksa lagi terhadap grup pengguna saat itu, jadi akun di luar grup tidak pernah bisa dijangkau.
"""
from __future__ import annotations

import re

_AWALAN = re.compile(r"^S(\d{1,9})_(.+)$")


def awali(milik: int, sekolah_id: int, kunci: str) -> str:
    """Kunci seperti yang dilihat halaman akun `milik`."""
    return kunci if sekolah_id == milik else f"S{sekolah_id}_{kunci}"


def urai(lingkup: list[int], kunci) -> tuple[int, str] | None:
    """(akun pemilik, kunci asli) untuk kunci dari halaman; None bila menunjuk akun di luar lingkup. lingkup[0] = akun sendiri."""
    if not isinstance(kunci, str) or not kunci:
        return None
    m = _AWALAN.match(kunci)
    if m is None:
        return lingkup[0], kunci
    sid = int(m.group(1))
    if sid == lingkup[0] or sid not in lingkup:
        return None
    return sid, m.group(2)

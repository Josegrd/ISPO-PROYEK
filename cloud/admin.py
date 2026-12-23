"""Perintah pengelola di server (bukan lewat web):

    python -m cloud.admin superadmin EMAIL            jadikan akun yang SUDAH ada superadmin
    python -m cloud.admin bukan-superadmin EMAIL      cabut hak superadmin
    python -m cloud.admin buat-superadmin EMAIL NAMA  buat akun baru sekaligus superadmin (kata sandi ditanyakan, tidak ditampilkan)

Di Docker: make superadmin EMAIL=nama@sekolah.id  (atau make buat-superadmin EMAIL=... NAMA="Pusat Sahabat Sekolah").
Basis data dari SAHABAT_CLOUD_DB (bawaan data/cloud.db).
"""
from __future__ import annotations

import getpass
import os
import sys
from pathlib import Path

from .store import CloudError, Toko


def jalankan(argv: list[str], toko: Toko, minta_sandi=getpass.getpass, cetak=print) -> int:
    if len(argv) >= 2 and argv[0] in ("superadmin", "bukan-superadmin"):
        if not toko.jadikan_superadmin(argv[1], argv[0] == "superadmin"):
            cetak(f"Akun {argv[1]} tidak ditemukan.")
            return 1
        cetak(f"{argv[1]}: {'sekarang superadmin' if argv[0] == 'superadmin' else 'bukan superadmin lagi'}. Masuk ulang di web.")
        return 0
    if len(argv) >= 3 and argv[0] == "buat-superadmin":
        sandi = minta_sandi("Kata sandi baru: ")
        if sandi != minta_sandi("Ulangi kata sandi: "):
            cetak("Kata sandi tidak sama.")
            return 1
        try:
            toko.daftar_sekolah(" ".join(argv[2:]), argv[1], sandi)
        except CloudError as exc:
            cetak(str(exc))
            return 1
        toko.jadikan_superadmin(argv[1])
        cetak(f"Akun superadmin {argv[1]} dibuat.")
        return 0
    cetak(__doc__)
    return 2


def main() -> int:
    toko = Toko(Path(os.environ.get("SAHABAT_CLOUD_DB", "data/cloud.db")))
    try:
        return jalankan(sys.argv[1:], toko)
    finally:
        toko.tutup()


if __name__ == "__main__":
    raise SystemExit(main())

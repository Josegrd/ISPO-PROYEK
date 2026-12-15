"""Menjalankan layanan cloud SAHABAT:  python -m cloud

Pengaturan lewat variabel lingkungan (tidak ada rahasia di baris perintah):
    SAHABAT_CLOUD_DB              jalur basis data SQLite (bawaan data/cloud.db, izin dibuat 600)
    SAHABAT_CLOUD_UNDANGAN_FILE   berkas berisi kode undangan pendaftaran (minimal 16 karakter); tanpa ini pendaftaran DITUTUP
    SAHABAT_CLOUD_HOST / _PORT    bawaan 127.0.0.1 dan 8800: biarkan di belakang proxy HTTPS, jangan dibuka langsung ke internet
    SAHABAT_CLOUD_PROXY=1         percaya X-Forwarded-For (hanya bila di belakang proxy Anda sendiri)
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from .app import create_app
from .store import Toko

UNDANGAN_MIN = 16


def bangun(env=None):
    """FastAPI app dari variabel lingkungan; SystemExit dengan pesan jelas bila pengaturannya salah."""
    env = os.environ if env is None else env
    db = Path(env.get("SAHABAT_CLOUD_DB", "data/cloud.db"))
    db.parent.mkdir(parents=True, exist_ok=True)
    kode = None
    berkas = env.get("SAHABAT_CLOUD_UNDANGAN_FILE")
    if berkas:
        try:
            kode = Path(berkas).read_text(encoding="utf-8").strip()
        except OSError:
            raise SystemExit("Berkas kode undangan tidak bisa dibaca.") from None
        if len(kode) < UNDANGAN_MIN:
            raise SystemExit(f"Kode undangan terlalu pendek (minimal {UNDANGAN_MIN} karakter).")
    existed = db.exists()
    toko = Toko(db)
    if not existed and hasattr(os, "chmod"):
        os.chmod(db, 0o600)                    # basis data memuat hash sandi dan data kejadian anak sekolah
    return create_app(toko, kode_daftar=kode, percaya_proxy=env.get("SAHABAT_CLOUD_PROXY") == "1")


def main() -> int:
    import uvicorn
    app = bangun()
    host = os.environ.get("SAHABAT_CLOUD_HOST", "127.0.0.1")
    port = int(os.environ.get("SAHABAT_CLOUD_PORT", "8800"))
    print(f"SAHABAT Cloud di http://{host}:{port} "
          f"(pendaftaran {'DIBUKA dengan kode undangan' if os.environ.get('SAHABAT_CLOUD_UNDANGAN_FILE') else 'DITUTUP'})")
    uvicorn.run(app, host=host, port=port, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())

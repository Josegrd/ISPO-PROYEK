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


def kapasitas_suara_dari_env(env):
    """Pendengar kata kasar dari mikrofon browser: total dan per sekolah (satu per perangkat/tab yang menyalakan kamera).
    Bawaan 4 total dan 2 per sekolah; angka tidak sah kembali ke bawaan, dan paling sedikit 1."""
    from .pemroses import Kapasitas

    def angka(nama, bawaan):
        try:
            return max(1, int(env.get(nama, bawaan)))
        except (TypeError, ValueError):
            return bawaan
    return Kapasitas(angka("SAHABAT_CLOUD_MAKS_SUARA", 4), angka("SAHABAT_CLOUD_MAKS_SUARA_SEKOLAH", 2))


def bangun(env=None):
    """FastAPI app dari variabel lingkungan; SystemExit dengan pesan jelas bila pengaturannya salah."""
    env = os.environ if env is None else env
    if env.get("SAHABAT_CLOUD_PEMROSES") == "1":                 # hanya perlu bila OpenVINO/Ultralytics akan dimuat
        from sahabat.privasi import matikan_telemetri
        matikan_telemetri()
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
    from .notifikasi import Pemberi                         # token Fonnte hanya dari env; tanpa token, notifikasi WhatsApp mati
    from .ai_cloud import AiCloud                           # kunci AI hanya dari env; tanpa kunci, AI mati
    from .data_latih import DataLatih                       # bahan latih dari penilaian AI (urutan kerangka + label), tanpa gambar
    app = create_app(toko, kode_daftar=kode, percaya_proxy=env.get("SAHABAT_CLOUD_PROXY") == "1", pemberi=Pemberi.dari_env(toko, env),
                     ai_cloud=AiCloud.dari_env(toko, env, data_latih=DataLatih(toko, db.parent / "latih_ai")))
    from .firmware import pasang_firmware                    # firmware RuView terverifikasi untuk halaman Pasang papan (flash dari browser), admin saja
    pasang_firmware(app, toko, Path(env.get("SAHABAT_FIRMWARE_DIR") or ("/opt/sahabat-firmware" if Path("/opt/sahabat-firmware").is_dir() else "data/esp32")))
    from .ruview import RelayRuView                           # relay paket papan ESP32 ke server RuView; mati bila env tidak diisi
    app.state.ruview = RelayRuView.dari_env(env)
    if env.get("SAHABAT_CLOUD_PEMROSES") == "1":           # kamera lewat browser: butuh paket penuh (requirements.lock)
        from . import cpu
        print(f"[cpu] thread inferensi: {cpu.batasi()} (kuota kontainer; SAHABAT_CLOUD_CPU memaksa)", flush=True)   # sebelum OpenVINO/PyTorch dimuat
        from .pemroses import Kapasitas, pasang_kamera
        from . import pemroses
        from .belajar import PenjadwalBelajar, siapkan_folder_model     # belajar di latar: model di volume data, latih tiap malam
        from sahabat.config import MODELS_DIR
        folder_model = db.parent / "model"
        (db.parent / "bekal").mkdir(exist_ok=True)                  # bekal pengganti (opsional); tanpa ini dipakai models/bekal di image
        try:
            pemroses.FOLDER_MODEL[0] = siapkan_folder_model(folder_model, MODELS_DIR)
        except Exception as e:                                   # noqa: BLE001 - kamera tetap jalan dengan model bawaan image
            print("Folder model di volume tidak bisa disiapkan, memakai model bawaan:", repr(e))
        app.state.folder_model = folder_model
        app.state.belajar = PenjadwalBelajar(db.parent, folder_model)
        if env.get("SAHABAT_BELAJAR", "1") == "1":
            app.state.belajar.mulai()
        from .wajah import dari_env as wajah_dari_env      # pengenalan wajah (YuNet + SFace di CPU); mati rapi bila berkas model tidak ada
        app.state.wajah = wajah_dari_env(toko, db.parent, env)
        pasang_kamera(app, toko, db.parent, kapasitas=Kapasitas(int(env.get("SAHABAT_CLOUD_MAKS_KAMERA", "16")),
                                                                int(env.get("SAHABAT_CLOUD_MAKS_PER_SEKOLAH", "6"))))
        if env.get("SAHABAT_PANASKAN_POSE", "1") == "1":          # model pose disiapkan di latar: kamera pertama tidak menunggu ±20 dtk
            pemroses.CADANGAN_POSE.isi()
        from .riwayat_web import pasang_riwayat              # Riwayat dan pemutar klip (skrip dan gaya lokal, per sekolah)
        pasang_riwayat(app, toko, app.state.registri)
        if env.get("SAHABAT_CLOUD_SUARA") == "1":               # peringatan kata kasar dari mikrofon browser (Whisper di server)
            from .suara import pasang_suara
            pasang_suara(app, toko, kapasitas=kapasitas_suara_dari_env(env),
                         kapasitas_cctv=Kapasitas(int(env.get("SAHABAT_CLOUD_MAKS_AUDIO_CCTV", "4")), 2))       # audio kamera CCTV
    return app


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

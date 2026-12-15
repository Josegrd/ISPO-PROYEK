"""Firmware RuView untuk halaman "Pasang papan" (flash dari browser lewat Web Serial): manifes terverifikasi dan berkas, hanya untuk admin sekolah.

Berkas berasal dari rilis resmi RuView (MIT) yang sudah diekstrak ke SAHABAT_FIRMWARE_DIR/{8mb,4mb}/ (di image Docker: /opt/sahabat-firmware, diunduh dan diperiksa
checksum-nya saat build). Server hanya menyajikan berkas yang ada di manifes dan yang SHA-256-nya cocok dengan SHA256SUMS.txt rilis; browser memeriksanya sekali lagi
sebelum menulis ke papan. Kata sandi WiFi TIDAK pernah lewat server: konfigurasi (NVS) dibuat dan ditulis di browser.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse

from .app import COOKIE_SESI
from .store import Toko

# varian -> [(nama berkas di rilis, alamat flash)]. Papan 4 MB memakai tabel partisi dan aplikasi khusus; keduanya berbagi bootloader dan otadata.
TATA_LETAK = {
    "8mb": [("bootloader.bin", 0x0), ("partition-table.bin", 0x8000), ("ota_data_initial.bin", 0xF000), ("esp32-csi-node.bin", 0x20000)],
    "4mb": [("bootloader.bin", 0x0), ("partition-table-4mb.bin", 0x8000), ("ota_data_initial.bin", 0xF000), ("esp32-csi-node-4mb.bin", 0x20000)],
}
ALAMAT_NVS, UKURAN_NVS = 0x9000, 0x6000
_NAMA = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_SUMS = re.compile(r"^([0-9a-f]{64})\s+\*?(\S+)$")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for blok in iter(lambda: f.read(1 << 20), b""):
            h.update(blok)
    return h.hexdigest()


def baca_manifes(folder: Path) -> dict:
    """{versi, varian: {nama: [{nama, alamat, ukuran, sha256}]}}. Hanya varian yang lengkap dan SEMUA berkasnya cocok dengan SHA256SUMS.txt-nya yang dimuat."""
    hasil: dict = {"versi": "", "varian": {}, "alamat_nvs": ALAMAT_NVS, "ukuran_nvs": UKURAN_NVS}
    for varian, berkas in TATA_LETAK.items():
        sub = folder / varian
        sums_path = sub / "SHA256SUMS.txt"
        if not sums_path.is_file():
            continue
        sums = {m.group(2): m.group(1) for m in (_SUMS.match(b.strip()) for b in sums_path.read_text().splitlines()) if m}
        bagian = []
        for nama, alamat in berkas:
            p = sub / nama
            if not p.is_file() or sums.get(nama) != _sha256(p):
                bagian = []
                break
            bagian.append({"nama": nama, "alamat": alamat, "ukuran": p.stat().st_size, "sha256": sums[nama]})
        if bagian:
            hasil["varian"][varian] = bagian
            if (sub / "version.txt").is_file() and not hasil["versi"]:
                hasil["versi"] = (sub / "version.txt").read_text().strip()[:20]
    return hasil


def pasang_firmware(app: FastAPI, toko: Toko, folder: Path) -> None:
    folder = Path(folder)
    cache: dict = {"manifes": None}

    def admin(request: Request):
        auth = request.headers.get("authorization", "")
        token = auth[7:].strip() if auth.lower().startswith("bearer ") else request.cookies.get(COOKIE_SESI, "")
        p = toko.pengguna_dari_token(token)
        if p is None:
            return JSONResponse({"ok": False, "error": "Belum masuk."}, status_code=401)
        if p["peran"] != "admin":
            return JSONResponse({"ok": False, "error": "Hanya admin sekolah yang boleh memasang papan."}, status_code=403)
        return p

    def manifes() -> dict:
        if cache["manifes"] is None:
            cache["manifes"] = baca_manifes(folder)
        return cache["manifes"]

    @app.get("/api/firmware/manifes")
    async def firmware_manifes(request: Request):
        p = admin(request)
        if isinstance(p, JSONResponse):
            return p
        m = manifes()
        if not m["varian"]:
            return JSONResponse({"ok": False, "error": "Firmware belum tersedia di server ini (hubungi admin server)."}, status_code=404)
        return JSONResponse({"ok": True, **m}, headers={"Cache-Control": "no-store"})

    @app.get("/api/firmware/berkas/{varian}/{nama}")
    async def firmware_berkas(varian: str, nama: str, request: Request):
        p = admin(request)
        if isinstance(p, JSONResponse):
            return p
        sah = {b["nama"] for b in manifes()["varian"].get(varian, [])}
        if not _NAMA.match(nama) or nama not in sah:
            return JSONResponse({"ok": False, "error": "Berkas tidak ada."}, status_code=404)
        return FileResponse(folder / varian / nama, media_type="application/octet-stream", headers={"Cache-Control": "private, max-age=3600"})

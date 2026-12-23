"""Paket unduhan Penyambung untuk Windows: admin sekolah mengunduh ZIP dari situs, mengekstraknya, lalu mengeklik dua kali "Mulai Penyambung".
Tidak ada perintah yang perlu diketik. ZIP berisi kode Penyambung (penghubung/ dan modul sahabat/ yang dibutuhkan), alamat situs ini
(server.txt, supaya tidak perlu mengetik alamat), dan pemicu Windows yang menyiapkan Python sendiri saat pertama kali dijalankan.
Tidak ada rahasia di dalamnya: hanya kode program (AGPL) dan alamat situs.
"""
from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

AKAR = Path(__file__).resolve().parent.parent
FOLDER = "Penyambung Sahabat Sekolah"
MODUL_SAHABAT = ("__init__", "cctv_uji", "config", "devices", "history", "jaringan", "kamera", "merek", "mic_kamera", "onvif",
                 "pair_features", "person_features", "profil_kamera", "rahasia", "source", "types")
# Python mandiri yang sama dengan scripts/siapkan_runtime.ps1 (versi dikunci supaya sama dengan yang sudah diuji)
PYTHON_TAG = "20261110"
PYTHON_VERSI = "3.12.16"

BACA_DULU = """PENYAMBUNG SAHABAT SEKOLAH
==========================

Program kecil ini menghubungkan kamera CCTV sekolah ke situs Sahabat Sekolah.
Pasang di SATU komputer sekolah yang terhubung ke jaringan yang sama dengan CCTV, dan yang menyala selama jam sekolah.

CARA PASANG (cukup sekali, tanpa mengetik apa pun)
  1. Klik kanan berkas ZIP ini, pilih "Extract All" (Ekstrak semua), lalu buka folder hasilnya.
  2. Klik dua kali  "Mulai Penyambung".
     - Pertama kali, program menyiapkan dirinya sendiri (butuh internet, 5-15 menit). Biarkan jendelanya terbuka.
     - Kalau Windows bertanya "Windows protected your PC", klik "More info" lalu "Run anyway".
  3. Sesudah persiapan, sebuah JENDELA Penyambung terbuka di browser. Penyambung otomatis tersambung ke akun sekolah Anda
     (tidak ada kode yang perlu diketik).
  4. Di jendela itu: klik "Cari kamera" > klik "Sambungkan" pada kameranya > isi nama pengguna dan kata sandi kamera >
     "Coba sambungkan dan simpan". Foto dari kamera akan muncul bila berhasil.
Selesai. Sesudahnya Penyambung menyala sendiri setiap komputer dinyalakan; tidak perlu dibuka lagi.

PENTING: berkas ZIP ini khusus untuk sekolah Anda. Jangan dibagikan ke orang lain. Berlaku 24 jam dan hanya untuk satu komputer;
kalau kedaluwarsa atau ingin memasang di komputer lain, unduh ulang dari situs.

JIKA ADA MASALAH
  - Komputer harus menyala dan tersambung internet. Kalau komputer dimatikan, kamera tidak muncul di situs.
  - Ingin berhenti memakainya di komputer ini: klik dua kali "Hentikan Penyambung".
  - Muncul pesan aktivasi kedaluwarsa: unduh ulang paketnya dari situs (tombol "Unduh program Penyambung").
  - Jangan membuka port CCTV ke internet. Tidak perlu: Penyambung hanya mengirim keluar.
"""

SIAPKAN_PS1 = r'''# Menyiapkan Python mandiri dan pustaka Penyambung di folder "runtime" (hanya sekali; butuh internet).
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$root = $PSScriptRoot
$runtime = Join-Path $root "runtime"
$py = Join-Path $runtime "python\python.exe"
$tag = "__TAG__"
$versi = "__VERSI__"
$berkas = "cpython-$versi+$tag-x86_64-pc-windows-msvc-install_only.tar.gz"
$url = "https://github.com/astral-sh/python-build-standalone/releases/download/$tag/$berkas"

function Periksa($apa) { if ($LASTEXITCODE -ne 0) { throw "Gagal: $apa (kode $LASTEXITCODE)" } }

if (-not (Test-Path $py)) {
    if (Test-Path $runtime) { Remove-Item -Recurse -Force $runtime }
    New-Item -ItemType Directory -Force $runtime | Out-Null
    Write-Host "[1/3] Mengunduh Python ..."
    $tar = Join-Path $runtime $berkas
    & curl.exe -L --fail --silent --show-error --retry 3 -o $tar $url
    Periksa "unduh Python"
    & tar.exe -xzf $tar -C $runtime
    Periksa "ekstrak Python"
    Remove-Item $tar
} else {
    Write-Host "[1/3] Python sudah ada."
}
Write-Host "[2/3] Memasang pustaka Penyambung ..."
& $py -m pip install --disable-pip-version-check --no-warn-script-location --quiet --upgrade pip
Periksa "pip"
& $py -m pip install --disable-pip-version-check --no-warn-script-location --no-cache-dir --quiet -r (Join-Path $root "app\requirements-penghubung.txt")
Periksa "pasang pustaka"
Write-Host "[3/3] Memeriksa ..."
& $py -c "import cv2, numpy, websockets, av"
Periksa "periksa pustaka"
Write-Host "Siap."
'''

MULAI_BAT = r'''@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Penyambung Sahabat Sekolah
set "PY=%~dp0runtime\python\python.exe"
set "APP=%~dp0app"
set /p SERVER=<"%APP%\server.txt"
cls
echo ==============================================================
echo   PENYAMBUNG SAHABAT SEKOLAH
echo ==============================================================
echo.

if not exist "%PY%" goto siapkan
"%PY%" -c "import cv2, numpy, websockets" >nul 2>&1
if errorlevel 1 goto siapkan
goto cek

:siapkan
echo Persiapan pertama: mengunduh yang dibutuhkan. Butuh internet.
echo Lama: sekitar 5 sampai 15 menit. JANGAN tutup jendela ini.
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0siapkan.ps1"
if errorlevel 1 goto gagal
echo.

:cek
cd /d "%APP%"
"%PY%" -c "import sys; from penghubung import inti; sys.exit(0 if inti.muat().get('token') else 1)" >nul 2>&1
if not errorlevel 1 goto siap

:pasang
if exist "%APP%\aktivasi.json" goto siap
echo Berkas aktivasi tidak ada. Unduh ulang paketnya dari situs Sahabat Sekolah:
echo     %SERVER%   ^(tombol Kamera ^> Unduh program Penyambung^)
goto gagal

:siap
echo Membuka jendela Penyambung di browser Anda ...
echo (Jendela hitam ini akan menutup sendiri.)
start "" "%~dp0runtime\python\pythonw.exe" -m penghubung antarmuka
timeout /t 3 /nobreak >nul
exit /b 0

:gagal
echo.
echo Belum berhasil. Pastikan komputer tersambung internet, lalu klik dua kali "Mulai Penyambung" lagi.
echo Kalau tetap gagal, foto layar ini dan kirim ke admin Sahabat Sekolah.
pause
exit /b 1
'''

HENTIKAN_BAT = r'''@echo off
chcp 65001 >nul
cd /d "%~dp0app"
title Hentikan Penyambung
"%~dp0runtime\python\python.exe" -m penghubung otomatis hapus
echo.
echo Penyambung dihentikan di komputer ini dan tidak akan menyala lagi sendiri.
pause
'''


def _crlf(teks: str) -> str:
    return teks.replace("\r\n", "\n").replace("\n", "\r\n")


def nama_berkas() -> str:
    return "Penyambung-Sahabat-Sekolah.zip"


def bangun_zip(server: str, aktivasi: dict | None = None, akar: Path = AKAR) -> bytes:
    """Isi ZIP (bytes). `server`: alamat situs ini, mis. https://sahabatsekolah.id. `aktivasi`: {kode, rahasia} sekali pakai khusus sekolah
    pengunduh, supaya Penyambung tersambung sendiri tanpa ada yang mengetik kode (app/aktivasi.json, dihapus Penyambung sesudah dipakai)."""
    server = server.strip().rstrip("/")
    if not server.startswith(("https://", "http://")) or any(c in server for c in ' "\'\r\n%^&|<>'):
        raise ValueError("Alamat situs tidak sah.")
    keluar = io.BytesIO()
    with zipfile.ZipFile(keluar, "w", zipfile.ZIP_DEFLATED) as z:
        def tambah(nama: str, isi: str | bytes) -> None:
            info = zipfile.ZipInfo(f"{FOLDER}/{nama}", date_time=(2026, 12, 23, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, isi if isinstance(isi, bytes) else isi.encode("utf-8"))

        tambah("BACA DULU.txt", _crlf(BACA_DULU))
        tambah("Mulai Penyambung.bat", _crlf(MULAI_BAT))
        tambah("Hentikan Penyambung.bat", _crlf(HENTIKAN_BAT))
        tambah("siapkan.ps1", _crlf(SIAPKAN_PS1.replace("__TAG__", PYTHON_TAG).replace("__VERSI__", PYTHON_VERSI)))
        tambah("app/server.txt", server + "\n")
        if aktivasi:
            tambah("app/aktivasi.json", json.dumps({"server": server, "kode": aktivasi["kode"], "rahasia": aktivasi["rahasia"]}))
        tambah("app/requirements-penghubung.txt", (akar / "requirements-penghubung.txt").read_bytes())
        for f in sorted((akar / "penghubung").glob("*.py")):
            tambah(f"app/penghubung/{f.name}", f.read_bytes())
        for f in ("antarmuka.html", "logo.png"):                                           # jendela Penyambung (halaman lokal)
            tambah(f"app/penghubung/{f}", (akar / "penghubung" / f).read_bytes())
        for m in MODUL_SAHABAT:
            tambah(f"app/sahabat/{m}.py", (akar / "sahabat" / f"{m}.py").read_bytes())
    return keluar.getvalue()

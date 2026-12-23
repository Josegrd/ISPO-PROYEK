"""Paket unduhan Penyambung untuk Windows, Mac, dan Linux: admin sekolah atau guru mengunduh ZIP dari situs, mengekstraknya, lalu membuka
"Mulai Penyambung" (klik dua kali di Windows; klik kanan > Open pertama kali di Mac). Tidak ada perintah yang perlu diketik. ZIP berisi kode
Penyambung (penghubung/ dan modul sahabat/ yang dibutuhkan), alamat situs ini (server.txt, supaya tidak perlu mengetik alamat), dan pemicu
yang menyiapkan Python sendiri saat pertama kali dijalankan.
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

PENTING: berkas ZIP ini khusus untuk akun Anda di Sahabat Sekolah. Jangan dibagikan ke orang lain. Berlaku 24 jam dan hanya untuk satu komputer;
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


SIAPKAN_SH = r'''#!/bin/bash
# Menyiapkan Python mandiri dan pustaka Penyambung di folder "runtime" (hanya sekali; butuh internet).
set -e
cd "$(dirname "$0")"
TAG="__TAG__"
VERSI="__VERSI__"
case "$(uname -s)-$(uname -m)" in
  Darwin-arm64) PLAT="aarch64-apple-darwin" ;;
  Darwin-x86_64) PLAT="x86_64-apple-darwin" ;;
  Linux-x86_64) PLAT="x86_64-unknown-linux-gnu" ;;
  Linux-aarch64|Linux-arm64) PLAT="aarch64-unknown-linux-gnu" ;;
  *) echo "Komputer ini belum didukung: $(uname -s) $(uname -m)"; exit 1 ;;
esac
BERKAS="cpython-$VERSI+$TAG-$PLAT-install_only.tar.gz"
URL="https://github.com/astral-sh/python-build-standalone/releases/download/$TAG/$BERKAS"
PY="runtime/python/bin/python3"
if [ ! -x "$PY" ]; then
  rm -rf runtime
  mkdir -p runtime
  echo "[1/3] Mengunduh Python ..."
  curl -L --fail --silent --show-error --retry 3 -o "runtime/$BERKAS" "$URL"
  tar -xzf "runtime/$BERKAS" -C runtime
  rm -f "runtime/$BERKAS"
else
  echo "[1/3] Python sudah ada."
fi
echo "[2/3] Memasang pustaka Penyambung ..."
"$PY" -m pip install --disable-pip-version-check --no-warn-script-location --quiet --upgrade pip
"$PY" -m pip install --disable-pip-version-check --no-warn-script-location --no-cache-dir --quiet -r app/requirements-penghubung.txt
echo "[3/3] Memeriksa ..."
"$PY" -c "import cv2, numpy, websockets, av"
echo "Siap."
'''

MULAI_SH = r'''#!/bin/bash
cd "$(dirname "$0")"
AWAL="$(pwd)"
PY="$AWAL/runtime/python/bin/python3"
clear
echo "=============================================================="
echo "  PENYAMBUNG SAHABAT SEKOLAH"
echo "=============================================================="
echo
gagal() {
  echo
  echo "Belum berhasil. Pastikan komputer tersambung internet, lalu buka \"Mulai Penyambung\" lagi."
  echo "Kalau tetap gagal, foto layar ini dan kirim ke admin Sahabat Sekolah."
  read -r -p "Tekan Enter untuk menutup." _
  exit 1
}
if [ ! -x "$PY" ] || ! "$PY" -c "import cv2, numpy, websockets" >/dev/null 2>&1; then
  echo "Persiapan pertama: mengunduh yang dibutuhkan. Butuh internet."
  echo "Lama: sekitar 5 sampai 15 menit. JANGAN tutup jendela ini."
  echo
  bash "$AWAL/siapkan.sh" || gagal
  echo
fi
cd "$AWAL/app"
if [ ! -f aktivasi.json ] && ! "$PY" -c "import sys; from penghubung import inti; sys.exit(0 if inti.muat().get('token') else 1)" >/dev/null 2>&1; then
  echo "Berkas aktivasi tidak ada. Unduh ulang paketnya dari situs Sahabat Sekolah:"
  echo "    $(cat server.txt)   (tombol Kamera > Unduh program Penyambung)"
  gagal
fi
echo "Membuka jendela Penyambung di browser Anda ..."
echo "Biarkan jendela ini tetap terbuka (boleh dikecilkan) selama Anda memakai jendela Penyambung."
echo
"$PY" -m penghubung antarmuka
echo
echo "Jendela Penyambung ditutup. Penyambung tetap berjalan di latar belakang. Jendela ini boleh ditutup."
'''

HENTIKAN_SH = r'''#!/bin/bash
AWAL="$(cd "$(dirname "$0")" && pwd)"
cd "$AWAL/app"
"$AWAL/runtime/python/bin/python3" -m penghubung otomatis hapus
echo
echo "Penyambung dihentikan di komputer ini dan tidak akan menyala lagi sendiri."
read -r -p "Tekan Enter untuk menutup." _
'''

OS_DIDUKUNG = ("windows", "mac", "linux")
BERKAS_OS = {"windows": ("Mulai Penyambung.bat", "Hentikan Penyambung.bat"),
             "mac": ("Mulai Penyambung.command", "Hentikan Penyambung.command"),
             "linux": ("Mulai-Penyambung.sh", "Hentikan-Penyambung.sh")}
LANGKAH_WINDOWS = """  1. Klik kanan berkas ZIP ini, pilih "Extract All" (Ekstrak semua), lalu buka folder hasilnya.
  2. Klik dua kali  "Mulai Penyambung".
     - Pertama kali, program menyiapkan dirinya sendiri (butuh internet, 5-15 menit). Biarkan jendelanya terbuka.
     - Kalau Windows bertanya "Windows protected your PC", klik "More info" lalu "Run anyway"."""
LANGKAH_MAC = """  1. Klik dua kali berkas ZIP ini sampai terbentuk folder "Penyambung Sahabat Sekolah", lalu buka folder itu.
  2. Klik KANAN "Mulai Penyambung.command", pilih "Open" (Buka), lalu klik "Open" sekali lagi.
     (Hanya pertama kali: macOS memang meminta konfirmasi untuk program unduhan. Kalau tetap ditolak: Pengaturan Sistem >
     Privasi & Keamanan > "Open Anyway".)
     - Pertama kali, program menyiapkan dirinya sendiri (butuh internet, 5-15 menit). Jendela Terminal menampilkan kemajuannya.
     - Jendela Terminal itu biarkan terbuka (boleh dikecilkan) selama memakai jendela Penyambung."""
LANGKAH_LINUX = """  1. Ekstrak berkas ZIP ini (klik kanan > Extract Here), lalu buka folder "Penyambung Sahabat Sekolah".
  2. Klik kanan "Mulai-Penyambung.sh" > "Run as a Program" atau "Run in Terminal". Kalau tidak ada pilihan itu: klik kanan >
     Properties > Permissions > centang "Allow executing file as program", lalu coba lagi.
     - Pertama kali, program menyiapkan dirinya sendiri (butuh internet, 5-15 menit). Biarkan jendelanya terbuka."""


def baca_dulu(os_: str) -> str:
    teks = BACA_DULU
    if os_ != "windows":
        teks = teks.replace(LANGKAH_WINDOWS, LANGKAH_MAC if os_ == "mac" else LANGKAH_LINUX)
        mulai, henti = BERKAS_OS[os_]
        teks = teks.replace('klik dua kali "Hentikan Penyambung"', f'buka "{henti}"').replace('"Mulai Penyambung" lagi', f'"{mulai}" lagi')
    return teks


def _crlf(teks: str) -> str:
    return teks.replace("\r\n", "\n").replace("\n", "\r\n")


def nama_berkas(os_: str = "windows") -> str:
    return "Penyambung-Sahabat-Sekolah.zip" if os_ == "windows" else f"Penyambung-Sahabat-Sekolah-{os_.capitalize()}.zip"


def bangun_zip(server: str, aktivasi: dict | None = None, akar: Path = AKAR, os_: str = "windows") -> bytes:
    """Isi ZIP (bytes). `server`: alamat situs ini, mis. https://sahabatsekolah.id. `aktivasi`: {kode, rahasia} sekali pakai khusus sekolah
    pengunduh, supaya Penyambung tersambung sendiri tanpa ada yang mengetik kode (app/aktivasi.json, dihapus Penyambung sesudah dipakai)."""
    if os_ not in OS_DIDUKUNG:
        raise ValueError("Sistem operasi tidak dikenal.")
    server = server.strip().rstrip("/")
    if not server.startswith(("https://", "http://")) or any(c in server for c in ' "\'\r\n%^&|<>'):
        raise ValueError("Alamat situs tidak sah.")
    keluar = io.BytesIO()
    with zipfile.ZipFile(keluar, "w", zipfile.ZIP_DEFLATED) as z:
        def tambah(nama: str, isi: str | bytes, izin: int = 0o644) -> None:
            info = zipfile.ZipInfo(f"{FOLDER}/{nama}", date_time=(2026, 12, 23, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3                                                  # Unix: izin "dapat dijalankan" ikut terekstrak di Mac/Linux
            info.external_attr = izin << 16
            z.writestr(info, isi if isinstance(isi, bytes) else isi.encode("utf-8"))

        mulai, henti = BERKAS_OS[os_]
        if os_ == "windows":
            tambah("BACA DULU.txt", _crlf(baca_dulu(os_)))
            tambah(mulai, _crlf(MULAI_BAT))
            tambah(henti, _crlf(HENTIKAN_BAT))
            tambah("siapkan.ps1", _crlf(SIAPKAN_PS1.replace("__TAG__", PYTHON_TAG).replace("__VERSI__", PYTHON_VERSI)))
        else:
            tambah("BACA DULU.txt", baca_dulu(os_))
            tambah(mulai, MULAI_SH, 0o755)
            tambah(henti, HENTIKAN_SH, 0o755)
            tambah("siapkan.sh", SIAPKAN_SH.replace("__TAG__", PYTHON_TAG).replace("__VERSI__", PYTHON_VERSI), 0o755)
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

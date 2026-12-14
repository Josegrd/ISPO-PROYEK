@echo off
chcp 65001 >nul
cd /d "%~dp0"
title SAHABAT Sekolah (AI)
set "PY=%~dp0runtime\python\python.exe"
if exist "%PY%" goto cek
echo Runtime belum ada. Jalankan "Mulai SAHABAT.bat" sekali dulu untuk persiapan pertama.
pause
exit /b 1

:cek
if exist "%USERPROFILE%\.config\sahabat\ai.key" goto mulai
echo Berkas kunci API belum ada: %USERPROFILE%\.config\sahabat\ai.key
echo Buat berkas itu dengan Notepad, tempel kunci API di dalamnya, simpan, lalu jalankan ini lagi.
pause
exit /b 1

:mulai
echo AI cloud AKTIF: beberapa gambar dengan kepala dipikselkan dikirim ke penyedia AI saat ada indikasi kekerasan.
echo Pakai hanya dengan persetujuan sekolah dan orang tua. Mode (anotasi atau redam) dipilih di menu AI di layar.
echo.
set "SAHABAT_AI=1"
:ulang
"%PY%" -m sahabat
if %errorlevel%==0 goto selesai
echo SAHABAT berhenti tidak wajar. Menyalakan ulang dalam 3 detik...
ping -n 4 127.0.0.1 >nul
goto ulang
:selesai

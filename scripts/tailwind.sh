#!/bin/sh
# Membuat sahabat/web/tema.css dan cloud/web/tema.css dari kelas Tailwind yang dipakai di HTML/JS.
# Tanpa Node: program mandiri diunduh sekali ke .alat/ (tidak ikut git). Hasil CSS ikut git, jadi server tidak perlu program ini.
# Pakai: sh scripts/tailwind.sh          (sekali jalan)
#        sh scripts/tailwind.sh --watch  (membuat ulang tiap berkas berubah)
set -e
cd "$(dirname "$0")/.."

VERSI=v4.3.5
BIN=.alat/tailwindcss

if [ ! -x "$BIN" ]; then
  case "$(uname -s)-$(uname -m)" in
    Darwin-arm64) NAMA=tailwindcss-macos-arm64 ;;
    Darwin-x86_64) NAMA=tailwindcss-macos-x64 ;;
    Linux-x86_64) NAMA=tailwindcss-linux-x64 ;;
    Linux-aarch64|Linux-arm64) NAMA=tailwindcss-linux-arm64 ;;
    *) echo "Komputer ini belum didukung skrip. Unduh sendiri dari https://github.com/tailwindlabs/tailwindcss/releases/tag/$VERSI lalu taruh di $BIN"; exit 1 ;;
  esac
  mkdir -p .alat
  curl -fsSL -o "$BIN" "https://github.com/tailwindlabs/tailwindcss/releases/download/$VERSI/$NAMA"
  chmod +x "$BIN"
fi

if [ "$1" = "--watch" ]; then
  "$BIN" -i tailwind/lokal.css -o sahabat/web/tema.css --watch &
  "$BIN" -i tailwind/cloud.css -o cloud/web/tema.css --watch &
  wait
else
  "$BIN" -i tailwind/lokal.css -o sahabat/web/tema.css --minify
  "$BIN" -i tailwind/cloud.css -o cloud/web/tema.css --minify
fi

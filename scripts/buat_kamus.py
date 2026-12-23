"""Membuat cloud/web/i18n/{en,zh,th}.js dari scripts/kamus.txt (sumber tunggal terjemahan).

Format kamus.txt, satu entri per baris:
    teks Indonesia ||| English ||| 中文 ||| ไทย
    #P ^regex Indonesia dengan (\\d+) ||| English $1 ||| 中文 $1 ||| ไทย $1        (pola untuk kalimat bernomor)
Baris kosong dan baris berawalan "# " (dengan spasi) diabaikan. Teks sumber harus persis sama dengan yang tampil di halaman
(spasi ganda dianggap satu). Jalankan:  python3 scripts/buat_kamus.py
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BAHASA = {"en": 1, "zh": 2, "th": 3}


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def main() -> int:
    kamus = {b: {} for b in BAHASA}
    pola = {b: [] for b in BAHASA}
    galat = 0
    for no, baris in enumerate((ROOT / "scripts" / "kamus.txt").read_text(encoding="utf-8").splitlines(), 1):
        if not baris.strip() or baris.startswith("# "):
            continue
        kolom = [k.strip() for k in baris.split("|||")]
        if len(kolom) != 4 or not all(kolom):
            print(f"kamus.txt:{no}: harus 4 kolom terisi: {baris[:60]}")
            galat += 1
            continue
        for b, i in BAHASA.items():
            if kolom[0].startswith("#P "):
                try:
                    re.compile(kolom[0][3:])
                except re.error as e:
                    print(f"kamus.txt:{no}: pola salah: {e}")
                    galat += 1
                    break
                pola[b].append([kolom[0][3:], kolom[i]])
            else:
                kamus[b][norm(kolom[0])] = kolom[i]
    if galat:
        return 1
    out = ROOT / "cloud" / "web" / "i18n"
    out.mkdir(exist_ok=True)
    for b in BAHASA:
        isi = {"kamus": kamus[b], "pola": pola[b]}
        (out / f"{b}.js").write_text(
            "// Dibuat oleh scripts/buat_kamus.py dari scripts/kamus.txt: jangan diubah tangan.\n"
            f"(window.SahabatKamus = window.SahabatKamus || {{}}).{b} = {json.dumps(isi, ensure_ascii=False, indent=0)};\n", encoding="utf-8")
        print(f"{b}.js: {len(kamus[b])} kalimat, {len(pola[b])} pola")
    return 0


if __name__ == "__main__":
    sys.exit(main())

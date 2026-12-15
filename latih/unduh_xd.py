"""Mengunduh SEBAGIAN XD-Violence (Hugging Face: jherng/xd-violence) untuk uji eksternal dan data pose tambahan.

    python -m latih.unduh_xd --kekerasan 60 --normal 60 [--seed 1] [--maks-mb 40] [--tujuan data/publik/xd]

Hanya dua kelas yang relevan untuk kekerasan fisik antar-orang: Fighting murni (label B1-0-0) dan Normal (label A). Kelas lain (tembakan,
ledakan, kecelakaan, kerusuhan massa) dilewati. Pemilihan acak tetapi tetap sama untuk `--seed` yang sama; boleh dijalankan ulang (berkas yang
sudah lengkap dilewati). Video hanya antara: setelah jejak pose diekstrak (`python -m latih.uji_eksternal`), videonya boleh dihapus.

Lisensi: label di Hugging Face menyebut MIT, tetapi isinya film dan video YouTube. Perlakukan sebagai bahan penelitian: simpan hanya jejak pose
(titik tubuh), jangan menyebarkan videonya, dan sebut sumbernya di laporan.

Panduan lengkap, status akses tiap dataset, dan draf permintaan izin: docs/DATASET-PUBLIK.md
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
import urllib.request
from pathlib import Path

REPO = "jherng/xd-violence"
INDEKS = f"https://huggingface.co/api/datasets/{REPO}?blobs=true"
DASAR = f"https://huggingface.co/datasets/{REPO}/resolve/main/"
KELAS = {"B1-0-0": "kekerasan", "A": "normal"}          # Fighting murni; Normal
_LABEL = re.compile(r"_label_([A-Z0-9][A-Z0-9\-]*)\.mp4$")
_AMAN = re.compile(r"[^A-Za-z0-9._\-]+")


def kode_label(nama: str) -> str | None:
    cocok = _LABEL.search(nama)
    return cocok.group(1) if cocok else None


def pilih(siblings: list[dict], n_kekerasan: int, n_normal: int, seed: int = 1, maks_mb: float = 40.0) -> list[tuple[str, str, int]]:
    """[(jalur di repo, kelas, ukuran byte)] terpilih. Berkas lebih besar dari maks_mb dilewati; urutan acak tetapi deterministik."""
    kandidat: dict[str, list[tuple[str, int]]] = {"kekerasan": [], "normal": []}
    for s in siblings:
        nama, ukuran = s.get("rfilename", ""), int(s.get("size") or 0)
        kelas = KELAS.get(kode_label(nama) or "")
        if kelas and nama.endswith(".mp4") and 0 < ukuran <= maks_mb * 1e6:
            kandidat[kelas].append((nama, ukuran))
    acak = random.Random(seed)
    hasil = []
    for kelas, n in (("kekerasan", n_kekerasan), ("normal", n_normal)):
        urut = sorted(kandidat[kelas])
        acak.shuffle(urut)
        hasil += [(nama, kelas, ukuran) for nama, ukuran in urut[:max(0, n)]]
    return hasil


def nama_aman(jalur: str) -> str:
    return _AMAN.sub("_", jalur.rsplit("/", 1)[-1])


def unduh_satu(jalur: str, ukuran: int, tujuan: Path) -> bool:
    """True bila berkas sekarang lengkap (sudah ada atau baru diunduh). Mengunduh ke .part lalu mengganti nama, jadi tidak ada berkas setengah jadi."""
    if tujuan.is_file() and tujuan.stat().st_size == ukuran:
        return True
    tujuan.parent.mkdir(parents=True, exist_ok=True)
    sementara = tujuan.with_suffix(".part")
    permintaan = urllib.request.Request(DASAR + jalur.replace("#", "%23"), headers={"User-Agent": "sahabat-unduh/1"})
    try:
        with urllib.request.urlopen(permintaan, timeout=60) as r, open(sementara, "wb") as f:
            while blok := r.read(1 << 20):
                f.write(blok)
    except OSError as exc:
        print(f"  gagal {tujuan.name}: {exc.__class__.__name__}", file=sys.stderr)
        sementara.unlink(missing_ok=True)
        return False
    if sementara.stat().st_size != ukuran:
        sementara.unlink(missing_ok=True)
        return False
    sementara.replace(tujuan)
    return True


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--kekerasan", type=int, default=60)
    ap.add_argument("--normal", type=int, default=60)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--maks-mb", type=float, default=40.0)
    ap.add_argument("--tujuan", type=Path, default=Path("data/publik/xd"))
    a = ap.parse_args(argv)
    with urllib.request.urlopen(urllib.request.Request(INDEKS, headers={"User-Agent": "sahabat-unduh/1"}), timeout=60) as r:
        siblings = json.load(r)["siblings"]
    terpilih = pilih(siblings, a.kekerasan, a.normal, a.seed, a.maks_mb)
    total = sum(u for _, _, u in terpilih)
    print(f"{len(terpilih)} video terpilih, ±{total / 1e9:.2f} GB, ke {a.tujuan}")
    gagal = 0
    for i, (jalur, kelas, ukuran) in enumerate(terpilih, 1):
        ok = unduh_satu(jalur, ukuran, a.tujuan / kelas / nama_aman(jalur))
        gagal += not ok
        if i % 10 == 0 or i == len(terpilih):
            print(f"  {i}/{len(terpilih)} (gagal {gagal})", flush=True)
    return 1 if gagal else 0


if __name__ == "__main__":
    sys.exit(main())

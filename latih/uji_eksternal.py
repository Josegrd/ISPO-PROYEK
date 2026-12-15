"""Uji EKSTERNAL model yang sekarang pada video publik, tanpa melatih apa pun.

    python -m latih.uji_eksternal data/publik/xd [--posisi dada] [--keluar data/publik/xd-hasil]

Folder berisi `kekerasan/` dan `normal/` (hasil `python -m latih.unduh_xd`). Tiap video diubah jadi jejak pose (disimpan di sebelah videonya,
`*.jejak_416.npz`, jadi videonya boleh dihapus sesudahnya), lalu DIPUTAR ULANG lewat mesin yang sama dengan aplikasi (`latih.putar.replay_log`)
memakai model dan ambang yang berlaku. Hasil per klip: ada alarm kekerasan atau tidak, dan probabilitas pasangan tertinggi. Ringkasan: recall,
salah-alarm, dan AUC, masing-masing dengan selang keyakinan 95%.

Cara membaca hasil dengan jujur: ini video film dan YouTube, bukan kamera kelas. Hasil menunjukkan seberapa baik model berlaku di luar data
latihnya, bukan akurasi di sekolah Anda.

Panduan lengkap, status akses tiap dataset, dan draf permintaan izin: docs/DATASET-PUBLIK.md
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from pathlib import Path

VIDEO_EXT = {".mp4", ".avi", ".mov", ".mkv"}


def kumpulkan(akar: Path) -> list[tuple[Path, bool]]:
    """[(video, apakah kekerasan)] dari akar/kekerasan dan akar/normal, urut nama."""
    hasil = []
    for sub, kekerasan in (("kekerasan", True), ("normal", False)):
        folder = akar / sub
        if folder.is_dir():
            hasil += [(p, kekerasan) for p in sorted(folder.iterdir()) if p.suffix.lower() in VIDEO_EXT]
    return hasil


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Selang keyakinan Wilson untuk proporsi k/n (aman untuk n kecil)."""
    if n <= 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    tengah = (p + z * z / (2 * n)) / d
    sisi = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, tengah - sisi), min(1.0, tengah + sisi))


def auc(positif: list[float], negatif: list[float]) -> float | None:
    """Peluang skor klip kekerasan lebih tinggi dari klip normal (Mann-Whitney; seri dihitung setengah)."""
    if not positif or not negatif:
        return None
    menang = sum((p > n) + 0.5 * (p == n) for p in positif for n in negatif)
    return menang / (len(positif) * len(negatif))


def ringkas(baris: list[dict]) -> dict:
    pos = [b for b in baris if b["kekerasan"]]
    neg = [b for b in baris if not b["kekerasan"]]
    tp, fp = sum(b["alarm_kekerasan"] for b in pos), sum(b["alarm_kekerasan"] for b in neg)
    return {"klip_kekerasan": len(pos), "klip_normal": len(neg),
            "recall": round(tp / len(pos), 3) if pos else None, "recall_95": [round(v, 3) for v in wilson(tp, len(pos))],
            "salah_alarm": round(fp / len(neg), 3) if neg else None, "salah_alarm_95": [round(v, 3) for v in wilson(fp, len(neg))],
            "auc": None if auc([b["skor_maks"] for b in pos], [b["skor_maks"] for b in neg]) is None
            else round(auc([b["skor_maks"] for b in pos], [b["skor_maks"] for b in neg]), 3),
            "tanpa_pasangan_kekerasan": sum(1 for b in pos if b["skor_maks"] == 0.0),
            "alarm_jatuh_pada_klip_normal": sum(b["alarm_jatuh"] for b in neg)}


def nilai_klip(video: Path, cfg, model_kekerasan, model_jatuh, imgsz: int = 416, rate: float = 10.0) -> dict:
    from .putar import load_or_trace, replay_log
    tr = load_or_trace(video, imgsz, rate)
    catatan = replay_log(cfg, tr, model_jatuh, model_kekerasan)
    skor = max((p["prob"] for r in catatan for p in r["pairs"]), default=0.0)
    return {"klip": video.name, "detik": round(float(tr.t[-1] - tr.t[0]), 1) if len(tr.t) > 1 else 0.0,
            "orang_maks": max((len(r["people"]) for r in catatan), default=0),
            "skor_maks": round(float(skor), 3),
            "alarm_kekerasan": any(r["alarm"] == "violence" for r in catatan),
            "alarm_jatuh": any(r["alarm"] == "fall" for r in catatan)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("akar", type=Path)
    ap.add_argument("--posisi", default="dada", choices=["dada", "tinggi", "dekat"])
    ap.add_argument("--keluar", type=Path, default=None)
    a = ap.parse_args(argv)
    from sahabat.config import Config
    from sahabat.profil_kamera import model_untuk
    cfg, model = Config(), model_untuk(a.posisi)
    klip = kumpulkan(a.akar)
    if not klip:
        print(f"Tidak ada video di {a.akar}/kekerasan atau /normal.", file=sys.stderr)
        return 2
    baris = []
    for i, (video, kekerasan) in enumerate(klip, 1):
        try:
            b = nilai_klip(video, cfg, model.violence, model.fall)
        except Exception as exc:                          # satu video rusak tidak menghentikan seluruh uji
            print(f"  lewati {video.name}: {exc.__class__.__name__}", file=sys.stderr)
            continue
        baris.append({**b, "kekerasan": kekerasan})
        if i % 10 == 0 or i == len(klip):
            print(f"  {i}/{len(klip)}", flush=True)
    hasil = ringkas(baris)
    print(json.dumps(hasil, indent=2, ensure_ascii=False))
    if a.keluar:
        a.keluar.mkdir(parents=True, exist_ok=True)
        (a.keluar / "ringkasan.json").write_text(json.dumps({**hasil, "posisi": a.posisi}, indent=2, ensure_ascii=False), encoding="utf-8")
        with open(a.keluar / "per_klip.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(baris[0]))
            w.writeheader()
            w.writerows(baris)
    return 0


if __name__ == "__main__":
    sys.exit(main())

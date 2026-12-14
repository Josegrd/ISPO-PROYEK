"""Eksperimen pendapat kedua dari AI: siapkan gambar yang AKAN dikirim, supaya bisa diperiksa mata sebelum apa pun keluar.

    python -m latih.ai_uji siapkan [RIWAYAT] KELUAR [--tingkat kepala|tubuh] [--n 6] [--lebar 640]

Untuk tiap kejadian Riwayat yang sudah ditandai guru (benar, keliru, tindak) dan punya klip versi 2:
memilih `n` frame di sekitar kejadian, menyamarkan semua orang (sahabat.anonim) memakai titik tubuh di overlay.json,
mengecilkan gambar, lalu menulis `KELUAR/<id>/NN.jpg` dan `manifest.json`. Tidak ada panggilan jaringan di sini.

Aturan keselamatan:
- frame tanpa data kerangka tidak bisa disamarkan, jadi TIDAK ditulis;
- frame yang memuat orang tanpa titik cukup untuk disamarkan TIDAK ditulis;
- kejadian yang tidak punya satu pun frame aman dilewati dan dihitung di ringkasan.
Keluarannya tidak memuat nama kamera, waktu kejadian, atau catatan guru. Penyamaran hanya mencakup yang terdeteksi YOLO-pose:
periksa sendiri gambarnya, terutama orang kecil atau membelakangi di latar.

Gunakan hanya klip adegan terarah yang pemerannya menyetujui, bukan rekaman anak sekolah sungguhan.
"""
from __future__ import annotations

import argparse
import json
import zipfile
from pathlib import Path

import cv2
import numpy as np

from sahabat.anonim import TINGKAT, jumlah_tak_tersamarkan, samarkan
from sahabat.config import DATA_DIR
from sahabat.riwayat import CLIP_DIR, META_FILE, OVERLAY_FILE, TIMES_FILE

from .dari_riwayat import POSITIF, _records

SEBELUM_S, SESUDAH_S = 1.5, 2.5          # jendela frame di sekitar kejadian
JPEG_QUALITY = 80


def pilih_frame(waktu: list[float], kejadian_t: float, n: int = 6) -> list[int]:
    """Indeks `n` frame yang tersebar rata di [kejadian-1,5 dtk, kejadian+2,5 dtk], terjepit ke rentang klip, tanpa ulang."""
    if not waktu:
        return []
    lo, hi = max(waktu[0], kejadian_t - SEBELUM_S), min(waktu[-1], kejadian_t + SESUDAH_S)
    if hi < lo:
        lo = hi = min(max(kejadian_t, waktu[0]), waktu[-1])
    targets = np.linspace(lo, hi, max(1, n))
    arr = np.asarray(waktu)
    picked: list[int] = []
    for t in targets:
        i = int(np.abs(arr - t).argmin())
        if i not in picked:
            picked.append(i)
    return picked


def siapkan_klip(clip: Path, tingkat: str, n: int, lebar: int) -> tuple[list[bytes], dict]:
    """Frame JPEG tersamarkan dari satu klip, dan hitungan frame yang dilewati beserta alasannya."""
    skipped = {"tanpa_kerangka": 0, "orang_tak_tersamarkan": 0, "gagal_baca": 0}
    with zipfile.ZipFile(clip) as z:
        names = set(z.namelist())
        if OVERLAY_FILE not in names or META_FILE not in names:
            return [], {"klip_tanpa_kerangka": 1}
        times = [float(x) for x in z.read(TIMES_FILE).decode("ascii").split()]
        overlay = json.loads(z.read(OVERLAY_FILE))
        meta = json.loads(z.read(META_FILE))
        out: list[bytes] = []
        for i in pilih_frame(times, float(meta.get("kejadian_t", 0.0)), n):
            frame_overlay = overlay[i] if i < len(overlay) else None
            if frame_overlay is None:
                skipped["tanpa_kerangka"] += 1
                continue
            image = cv2.imdecode(np.frombuffer(z.read(f"{i:05d}.jpg"), np.uint8), cv2.IMREAD_COLOR)
            if image is None:
                skipped["gagal_baca"] += 1
                continue
            people = frame_overlay.get("orang", [])
            if jumlah_tak_tersamarkan(people, tingkat):
                skipped["orang_tak_tersamarkan"] += 1
                continue
            safe = samarkan(image, people, tingkat)
            if safe.shape[1] > lebar:
                safe = cv2.resize(safe, (lebar, round(safe.shape[0] * lebar / safe.shape[1])), interpolation=cv2.INTER_AREA)
            ok, buf = cv2.imencode(".jpg", safe, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
            if ok:
                out.append(buf.tobytes())
    return out, skipped


def siapkan(riwayat: Path, keluar: Path, tingkat: str = "kepala", n: int = 6, lebar: int = 640) -> dict:
    keluar.mkdir(parents=True, exist_ok=True)
    manifest, ringkas = [], {"belum_ditandai": 0, "tanpa_klip": 0, "tanpa_frame_aman": 0}
    for rec in _records(riwayat):
        if rec["tanda"] not in POSITIF + ("keliru",):
            ringkas["belum_ditandai"] += 1
            continue
        clip = riwayat / CLIP_DIR / f"{rec['id']}.zip"
        if not clip.is_file():
            ringkas["tanpa_klip"] += 1
            continue
        frames, skipped = siapkan_klip(clip, tingkat, n, lebar)
        if not frames:
            ringkas["tanpa_frame_aman"] += 1
            manifest.append({"id": rec["id"], "frame": 0, "dilewati": skipped})
            continue
        folder = keluar / rec["id"]
        folder.mkdir(exist_ok=True)
        for k, data in enumerate(frames):
            (folder / f"{k:02d}.jpg").write_bytes(data)
        manifest.append({"id": rec["id"], "jenis": rec["jenis"], "tanda": rec["tanda"],
                         "label": "positif" if rec["tanda"] in POSITIF else "negatif", "frame": len(frames),
                         "dilewati": skipped})
    (keluar / "manifest.json").write_text(json.dumps({"tingkat": tingkat, "kejadian": manifest, "ringkas": ringkas},
                                                     indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    siap = [m for m in manifest if m["frame"]]
    return {"kejadian_siap": len(siap), "frame_total": sum(m["frame"] for m in siap), "dilewati": ringkas}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("mode", choices=("siapkan",))
    parser.add_argument("paths", nargs="+", type=Path, metavar="[RIWAYAT] KELUAR")
    parser.add_argument("--tingkat", choices=TINGKAT, default="kepala")
    parser.add_argument("--n", type=int, default=6)
    parser.add_argument("--lebar", type=int, default=640)
    args = parser.parse_args(argv)
    if len(args.paths) > 2:
        parser.error("paling banyak dua jalur: [RIWAYAT] KELUAR")
    riwayat, keluar = (DATA_DIR / "riwayat", args.paths[0]) if len(args.paths) == 1 else args.paths
    print(json.dumps(siapkan(riwayat, keluar, args.tingkat, args.n, args.lebar), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Ekspor kejadian Riwayat yang sudah ditandai guru menjadi jejak pose untuk evaluasi dan pelatihan.

    python -m latih.dari_riwayat [RIWAYAT] KELUAR     RIWAYAT bawaan: data/riwayat

Tiap klip bukti versi 2 sudah menyimpan titik tubuh tiap frame (overlay.json). Alat ini hanya membaca titik itu:
gambar tidak disalin, dan data di RIWAYAT tidak diubah atau dihapus. Hasilnya, per kejadian, satu `ID.npz` (format
`latih.putar.PoseTrace`, bisa langsung diputar ulang dengan `latih.evaluasi_sesi`) dan satu `manifest.json`.

Label dari tanda guru: "benar" dan "tindak" = kejadian nyata (positif); "keliru" = alarm keliru (negatif sulit,
contoh yang paling berharga untuk menekan alarm keliru di sekolah itu). Kejadian belum ditandai, klip tanpa kerangka
(versi 1), dan klip yang sudah dihapus dilewati dan dihitung di ringkasan. Orang di luar zona pantau tidak ikut, sama
seperti saat penilaian langsung. Jendela klip memuat beberapa detik sebelum dan sesudah kejadian (`kejadian_t`).
"""
from __future__ import annotations

import argparse
import json
import zipfile
from pathlib import Path

import numpy as np

from sahabat.config import DATA_DIR
from sahabat.riwayat import CLIP_DIR, LOG_FILE, META_FILE, OVERLAY_FILE, TIMES_FILE
from sahabat.types import Person

from .putar import PoseTrace

POSITIF = ("benar", "tindak")
VISIBLE = 0.3          # keyakinan titik yang dianggap terlihat untuk kotak pembatas


def _box(kp: np.ndarray, conf: np.ndarray) -> tuple[float, float, float, float]:
    seen = kp[conf >= VISIBLE]
    if not len(seen):
        return (0.0, 0.0, 0.0, 0.0)
    return (float(seen[:, 0].min()), float(seen[:, 1].min()), float(seen[:, 0].max()), float(seen[:, 1].max()))


def _records(riwayat: Path) -> list[dict]:
    try:
        lines = (riwayat / LOG_FILE).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            raw = json.loads(line)
            out.append({"id": str(raw["id"]), "jenis": str(raw["jenis"]), "tanda": str(raw.get("tanda", "")),
                        "kamera": str(raw.get("kamera", "")), "orang": [int(i) for i in raw.get("orang", [])]})
        except (ValueError, KeyError, TypeError):
            continue
    return out


def _trace(clip: Path) -> tuple[PoseTrace, dict] | None:
    """Jejak pose dan meta dari satu klip versi 2; None bila klip tidak punya data kerangka."""
    try:
        with zipfile.ZipFile(clip) as z:
            names = set(z.namelist())
            if OVERLAY_FILE not in names or META_FILE not in names:
                return None
            times = [float(x) for x in z.read(TIMES_FILE).decode("ascii").split()]
            overlay = json.loads(z.read(OVERLAY_FILE))
            meta = json.loads(z.read(META_FILE))
    except (OSError, KeyError, ValueError, zipfile.BadZipFile):
        return None
    if not times or len(times) != len(overlay):
        return None
    people = []
    for frame in overlay:
        row = []
        for p in (frame or {}).get("orang", []):
            if p.get("warna") == "out":
                continue
            kp = np.asarray(p["kp"], dtype=np.float32).reshape(17, 2)
            conf = np.asarray(p["conf"], dtype=np.float32).reshape(17)
            row.append(Person(int(p["id"]), kp, conf, _box(kp, conf)))
        people.append(row)
    return PoseTrace(np.asarray(times, dtype=np.float64), int(meta["tinggi"]), int(meta["lebar"]), people), meta


def export(riwayat: Path, out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    manifest, skipped = [], {"belum_ditandai": 0, "tanpa_klip": 0, "tanpa_kerangka": 0}
    for rec in _records(riwayat):
        if rec["tanda"] not in POSITIF + ("keliru",):
            skipped["belum_ditandai"] += 1
            continue
        clip = riwayat / CLIP_DIR / f"{rec['id']}.zip"
        if not clip.is_file():
            skipped["tanpa_klip"] += 1
            continue
        built = _trace(clip)
        if built is None:
            skipped["tanpa_kerangka"] += 1
            continue
        trace, meta = built
        target = out / f"{rec['id']}.npz"
        if not target.exists():
            temporary = target.with_suffix(".part.npz")
            trace.save(temporary)
            temporary.replace(target)
        manifest.append({"id": rec["id"], "berkas": target.name, "jenis": rec["jenis"], "tanda": rec["tanda"],
                         "label": "positif" if rec["tanda"] in POSITIF else "negatif", "kamera": rec["kamera"],
                         "kejadian_t": meta.get("kejadian_t"), "frame": int(len(trace.t)),
                         "durasi_s": round(float(trace.t[-1] - trace.t[0]), 3)})
    (out / "manifest.json").write_text(json.dumps({"kejadian": manifest, "dilewati": skipped}, indent=2,
                                                  ensure_ascii=False) + "\n", encoding="utf-8")
    return {"diekspor": len(manifest), "positif": sum(m["label"] == "positif" for m in manifest),
            "negatif": sum(m["label"] == "negatif" for m in manifest), "dilewati": skipped}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paths", nargs="+", type=Path, metavar="[RIWAYAT] KELUAR")
    args = parser.parse_args(argv)
    if len(args.paths) > 2:
        parser.error("paling banyak dua jalur: [RIWAYAT] KELUAR")
    riwayat, out = (DATA_DIR / "riwayat", args.paths[0]) if len(args.paths) == 1 else args.paths
    print(json.dumps(export(riwayat, out), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

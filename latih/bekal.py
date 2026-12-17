"""Bekal latih untuk belajar di latar (cloud/belajar.py): dibuat sekali di laptop, lalu disalin ke VPS.

    python -m latih.bekal DATA [--keluar models/bekal] [--cek-ulang]

DATA = folder dataset (mis. D:/sahabat-data), berisi putaran3/ dengan cache putar-ulang. Isi bekal:
- baris latih persis model kekerasan terpasang (latih_negatif_jatuh.installed_sources, resep rlvs-hard1-fall);
- tolok ukur lama sebagai klip putar-ulang: RLVS uji, AIRTLab uji, bus uji, UT regresi;
- konfigurasi yang dipakai saat model itu dinilai.
Angka model terpasang pada tolok ukur dihitung ulang dengan kode server (cloud.belajar.metrik) dan dicetak, supaya
bisa dicocokkan dengan laporan lama. `--cek-ulang` melatih ulang dari baris bekal dan memastikan hasilnya sama
dengan model terpasang (beberapa menit).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import joblib
import numpy as np

from cloud.belajar import NAMA_BEKAL, VERSI_BEKAL, Klip, fit, metrik, sha256
from sahabat.config import MODELS_DIR


def _klip(r) -> Klip:
    c = r.item.clip
    return Klip(str(r.item.name), bool(r.item.violent), [float(t) for t in c.t], list(c.rows), list(r.ticks))


def buat(data: Path, keluar: Path, cek_ulang: bool = False) -> Path:
    import __main__

    from .latih_kekerasan_baru import Replay
    from .latih_negatif_jatuh import installed_sources
    from .latih_rlvs import items
    from .putar import load_config_snapshot
    __main__.Replay = Replay                                  # cache AIRTLab lama menyimpan Replay sebagai __main__.Replay
    out = data / "putaran3"
    cfg = load_config_snapshot(out / "config-baseline.json")
    terpasang = MODELS_DIR / "violence_model.joblib"
    cadangan = out / "violence-rlvs-hard1-fall.joblib"
    if sha256(terpasang) != sha256(cadangan):
        raise SystemExit("models/violence_model.joblib bukan rlvs-hard1-fall: bekal harus memuat resep model terpasang.")
    print("baris latih model terpasang ...", flush=True)
    X, y, w = [np.concatenate(p) for p in zip(*installed_sources(data, out, cfg), strict=True)]
    X, y, w = X.astype(np.float32), y.astype(np.int8), w.astype(np.float32)
    print(f"  {len(y)} baris, {int(y.sum())} positif", flush=True)
    tolok = {
        "rlvs": [_klip(r) for r in items(out, "test", cfg)],
        "airtlab": [_klip(r) for r in joblib.load(out / "airtlab-replay.joblib") if r.split == "test"],
        "bus": [_klip(r) for r in joblib.load(out / "bus-replay.joblib") if r.split == "test"],
        "ut": [_klip(r) for r in joblib.load(out / "ut-replay.joblib")],
    }
    model = joblib.load(terpasang)
    acuan = {n: metrik(model, ks, cfg) for n, ks in tolok.items()}
    for n, m in acuan.items():
        print(f"  {n}: kekerasan {m['tp']}/{m['pos']}, alarm keliru {m['fp']}/{m['neg']}", flush=True)
    if cek_ulang:
        print("cek ulang: latih dari baris bekal ...", flush=True)
        mulai = time.time()
        ulang = fit(X, y, w)
        sampel = X[:: max(1, len(X) // 20000)]
        beda = float(np.abs(ulang.predict_proba(sampel)[:, 1] - model.predict_proba(sampel)[:, 1]).max())
        print(f"  {time.time() - mulai:.0f} dtk, selisih peluang terbesar {beda:.2e}", flush=True)
        if beda > 1e-6:
            raise SystemExit("Latih ulang dari bekal tidak menghasilkan model terpasang: bekal tidak dipakai.")
    keluar.mkdir(parents=True, exist_ok=True)
    path = keluar / NAMA_BEKAL
    tmp = path.with_suffix(".part")
    joblib.dump({"versi": VERSI_BEKAL, "dibuat": time.strftime("%Y-%m-%d %H:%M:%S"), "cfg": cfg,
                 "latih": {"X": X, "y": y, "w": w}, "tolok": tolok, "acuan": acuan,
                 "model_terpasang": sha256(terpasang)}, tmp, compress=3)
    tmp.replace(path)
    print(f"{path} {path.stat().st_size / 1e6:.0f} MB sha256 {sha256(path)}", flush=True)
    (keluar / "bekal-acuan.json").write_text(json.dumps(acuan, indent=2), encoding="utf-8")
    return path


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("data", type=Path)
    p.add_argument("--keluar", type=Path, default=MODELS_DIR / "bekal")
    p.add_argument("--cek-ulang", action="store_true")
    a = p.parse_args(argv)
    buat(a.data, a.keluar, a.cek_ulang)
    return 0


if __name__ == "__main__":
    sys.exit(main())

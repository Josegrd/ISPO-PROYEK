"""Usulan ambang kekerasan per kamera dari tanda guru di Riwayat. Hanya membaca; model dan pengaturan tidak diubah.

    python -m latih.kalibrasi_ambang [RIWAYAT] [--ambang-sekarang 0.8] [--jaga 0.95]

Tiap klip Riwayat menyimpan skor kekerasan tiap frame. Untuk setiap kejadian kekerasan yang ditandai guru, dicari skor
puncaknya di sekitar saat alarm. Kejadian "benar"/"tindak" harus tetap lolos, kejadian "keliru" sebisanya tersaring:
dipilih ambang yang masih meloloskan paling sedikit `--jaga` (bawaan 95%) kejadian benar dan menyaring alarm keliru
terbanyak; bila seri, yang terendah.

Batas yang perlu dipahami:
- Riwayat hanya berisi alarm yang SUDAH berbunyi, jadi ambang tidak bisa diusulkan lebih rendah dari ambang sekarang, dan
  kejadian yang terlewat tidak pernah terlihat di sini. Alat ini hanya bisa mengurangi alarm keliru, bukan menambah tangkapan.
- Skor jatuh hanya ya/tidak, jadi kalibrasi ini hanya untuk kekerasan.
- Dengan puluhan kejadian, selang kepercayaannya lebar; angka itu ditampilkan dan usulan hanya dibuat bila data cukup.
- Satu ambang berlaku untuk semua kamera di pengaturan; usulan per kamera adalah petunjuk, bukan sesuatu yang dipasang sendiri.
"""
from __future__ import annotations

import argparse
import json
import zipfile
from collections import defaultdict
from pathlib import Path

from sahabat.config import DATA_DIR
from sahabat.riwayat import CLIP_DIR, LOG_FILE, META_FILE, OVERLAY_FILE, TIMES_FILE

from .ai_tabel import wilson

NYATA = ("benar", "tindak")
MIN_BENAR, MIN_KELIRU = 10, 10
SESUDAH_S = 1.0               # skor setelah saat alarm yang masih dihitung
AMBANG_SEKARANG = 0.8
JAGA_BENAR = 0.95
GRID_STEP = 0.01


def puncak_skor(clip: Path) -> float | None:
    """Skor kekerasan tertinggi dari awal klip sampai sedikit setelah saat alarm; None bila klip tak punya skor."""
    try:
        with zipfile.ZipFile(clip) as z:
            names = set(z.namelist())
            if OVERLAY_FILE not in names or META_FILE not in names:
                return None
            times = [float(x) for x in z.read(TIMES_FILE).decode("ascii").split()]
            overlay = json.loads(z.read(OVERLAY_FILE))
            event_t = float(json.loads(z.read(META_FILE)).get("kejadian_t", 0.0))
    except (OSError, KeyError, ValueError, TypeError, zipfile.BadZipFile):
        return None
    if len(times) != len(overlay):
        return None
    scores = []
    for t, frame in zip(times, overlay):
        value = ((frame or {}).get("skor") or {}).get("kekerasan")
        if t <= event_t + SESUDAH_S and isinstance(value, (int, float)) and not isinstance(value, bool):
            scores.append(float(value))
    return max(scores) if scores else None


def baca_kejadian(riwayat: Path) -> list[dict]:
    """Kejadian kekerasan bertanda guru yang klipnya punya skor: {kamera, tanda, puncak}."""
    try:
        lines = (riwayat / LOG_FILE).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            raw = json.loads(line)
            if raw.get("jenis") != "kekerasan" or raw.get("tanda") not in NYATA + ("keliru",):
                continue
            peak = puncak_skor(riwayat / CLIP_DIR / f"{raw['id']}.zip")
        except (ValueError, KeyError, TypeError):
            continue
        if peak is not None:
            out.append({"kamera": str(raw.get("kamera", "")) or "(kamera utama)", "tanda": raw["tanda"], "puncak": peak})
    return out


def usul(benar: list[float], keliru: list[float], lantai: float = AMBANG_SEKARANG, jaga: float = JAGA_BENAR) -> dict:
    """Ambang >= lantai yang meloloskan >= `jaga` kejadian benar dan menyaring alarm keliru terbanyak."""
    hasil = {"benar": len(benar), "keliru": len(keliru), "lantai": lantai}
    if len(benar) < MIN_BENAR or len(keliru) < MIN_KELIRU:
        hasil["usulan"] = None
        hasil["alasan"] = (f"data belum cukup: kejadian benar {len(benar)} (minimal {MIN_BENAR}), "
                           f"alarm keliru {len(keliru)} (minimal {MIN_KELIRU})")
        return hasil
    kandidat = sorted({round(lantai + i * GRID_STEP, 4) for i in range(int(round((1.0 - lantai) / GRID_STEP)) + 1)})
    terbaik = None
    for th in kandidat:
        tetap = sum(p >= th for p in benar)
        tersaring = sum(p < th for p in keliru)
        if tetap / len(benar) >= jaga and (terbaik is None or tersaring > terbaik[2]):
            terbaik = (th, tetap, tersaring)
    if terbaik is None or terbaik[2] == 0:
        hasil["usulan"] = None
        hasil["alasan"] = "tidak ada ambang yang menyaring alarm keliru tanpa membuang kejadian benar"
        return hasil
    th, tetap, tersaring = terbaik
    hasil.update(usulan=th, benar_tetap=tetap, keliru_tersaring=tersaring,
                 benar_tetap_selang=[round(v, 3) for v in wilson(tetap, len(benar))],
                 keliru_tersaring_selang=[round(v, 3) for v in wilson(tersaring, len(keliru))],
                 alasan="")
    return hasil


def kalibrasi(riwayat: Path, lantai: float = AMBANG_SEKARANG, jaga: float = JAGA_BENAR) -> dict:
    kejadian = baca_kejadian(riwayat)
    per_kamera: dict[str, dict[str, list[float]]] = defaultdict(lambda: {"benar": [], "keliru": []})
    for k in kejadian:
        per_kamera[k["kamera"]]["benar" if k["tanda"] in NYATA else "keliru"].append(k["puncak"])
    gabung = {"benar": [p for v in per_kamera.values() for p in v["benar"]],
              "keliru": [p for v in per_kamera.values() for p in v["keliru"]]}
    return {"semua": usul(gabung["benar"], gabung["keliru"], lantai, jaga),
            "per_kamera": {nama: usul(v["benar"], v["keliru"], lantai, jaga) for nama, v in sorted(per_kamera.items())},
            "catatan": "Usulan hanya menyaring alarm keliru. Ambang berlaku untuk semua kamera; periksa dulu di Riwayat."}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("riwayat", nargs="?", type=Path, default=DATA_DIR / "riwayat")
    parser.add_argument("--ambang-sekarang", type=float, default=AMBANG_SEKARANG)
    parser.add_argument("--jaga", type=float, default=JAGA_BENAR)
    args = parser.parse_args(argv)
    print(json.dumps(kalibrasi(args.riwayat, args.ambang_sekarang, args.jaga), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Susun tabel perbandingan model AI siap tempel ke naskah, dari hasil `latih.ai_uji nilai`.

    python -m latih.ai_tabel HASIL.json [HASIL2.json ...] [--out tabel.md] [--csv tabel.csv]

Kolom: model, jumlah kejadian, kejadian benar yang tetap berbunyi (dengan selang kepercayaan Wilson 95%), alarm keliru yang
teredam (dengan selang), jumlah ragu dan gagal, median dan persentil ke-95 waktu jawab, biaya per kejadian, dan lulus atau
tidaknya aturan keputusan. Bila beberapa berkas memuat model yang sama, barisnya digabung lalu dihitung ulang (bukan
merata-ratakan ringkasan).

Selang kepercayaan sengaja disertakan: dengan puluhan kejadian, selangnya lebar, dan angka tunggal tanpa selang menyesatkan.
Keluarannya apa adanya: tidak ada kalimat kesimpulan yang melebihi data.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path

from .ai_uji import LULUS_ALARM_KELIRU, LULUS_KEJADIAN_BENAR, ringkas

Z95 = 1.959964


def wilson(k: int, n: int, z: float = Z95) -> tuple[float, float] | None:
    """Selang kepercayaan Wilson untuk proporsi k/n; None bila n = 0."""
    if n <= 0:
        return None
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def _pecahan(teks: str) -> tuple[int, int]:
    k, n = teks.split("/")
    return int(k), int(n)


def gabung(hasil_berkas: list[dict]) -> dict[str, list[dict]]:
    """{model: baris-baris hasil} dari satu atau lebih berkas `ai_uji nilai`."""
    out: dict[str, list[dict]] = {}
    for berkas in hasil_berkas:
        for model, isi in berkas.items():
            if not model.startswith("_") and isinstance(isi, dict) and "hasil" in isi:
                out.setdefault(model, []).extend(isi["hasil"])
    return out


def metrik(rows: list[dict], ambang: float = 0.8) -> dict:
    r = ringkas(rows, ambang)
    hilang, pos = _pecahan(r["kejadian_benar_hilang"])
    teredam, _ = _pecahan(r["alarm_keliru_teredam"])
    r.update(positif_tetap=pos - hilang, teredam=teredam)
    r["biaya_per_kejadian"] = r["biaya_total"] / r["kejadian"] if r["kejadian"] else 0.0
    return r


def _pct(k: int, n: int) -> str:
    interval = wilson(k, n)
    if interval is None:
        return "n/a"
    return f"{k}/{n} ({100 * k / n:.0f}%; {100 * interval[0]:.0f}–{100 * interval[1]:.0f}%)"


HEADER = ["Model", "Kejadian (benar+keliru)", "Kejadian benar tetap berbunyi (selang 95%)",
          "Alarm keliru teredam (selang 95%)", "Ragu", "Gagal", "Median (dtk)", "P95 (dtk)", "Biaya/kejadian ($)",
          "Lulus aturan"]


def baris(model: str, m: dict) -> list[str]:
    lulus = m.get("lulus_aturan_keputusan")
    return [model, f"{m['positif']}+{m['negatif']}", _pct(m["positif_tetap"], m["positif"]),
            _pct(m["teredam"], m["negatif"]), str(m["ragu"]), str(m["galat"]),
            "-" if m["detik_median"] is None else f"{m['detik_median']:.1f}",
            "-" if m["detik_p95"] is None else f"{m['detik_p95']:.1f}", f"{m['biaya_per_kejadian']:.5f}",
            "belum bisa dinilai" if lulus is None else ("ya" if lulus else "tidak")]


def markdown(rows: list[list[str]]) -> str:
    lines = ["| " + " | ".join(HEADER) + " |", "|" + "|".join("---" for _ in HEADER) + "|"]
    lines += ["| " + " | ".join(r) + " |" for r in rows]
    lines += ["",
              f"Aturan lulus: kejadian benar yang tetap berbunyi paling sedikit {LULUS_KEJADIAN_BENAR:.0%} dan alarm keliru "
              f"yang teredam paling sedikit {LULUS_ALARM_KELIRU:.0%}. Selang kepercayaan: Wilson 95%.",
              "Catatan: jumlah kejadian kecil membuat selang lebar; angka di sini bukan kinerja di sekolah. Data adalah adegan "
              "peragaan pemeran bersetuju dengan kepala dipikselkan."]
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("hasil", nargs="+", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--csv", type=Path)
    parser.add_argument("--ambang", type=float, default=0.8)
    args = parser.parse_args(argv)
    per_model = gabung([json.loads(p.read_text(encoding="utf-8")) for p in args.hasil])
    if not per_model:
        parser.error("tidak ada hasil model di berkas itu")
    rows = [baris(model, metrik(items, args.ambang)) for model, items in per_model.items()]
    text = markdown(rows)
    print(text)
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    if args.csv:
        with args.csv.open("w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(HEADER)
            writer.writerows(rows)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

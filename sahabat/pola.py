"""Pola kejadian dari Riwayat: kapan dan di kamera mana kejadian sering muncul.

Hanya memakai catatan yang sudah ada (jenis, waktu, kamera, tanda guru). Tidak ada identitas orang: nomor orang dari
pelacak berganti tiap sesi dan SAHABAT tidak mengenali wajah, jadi pola "orang yang sama berulang" memang tidak bisa dibaca.
Hasilnya indikasi untuk ditinjau guru, bukan kesimpulan bahwa ada perundungan. Kejadian yang ditandai guru "alarm
keliru" tidak dihitung sebagai pola.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, tzinfo

HARI = ("Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu")
MIN_KEJADIAN = 3          # satu titik rawan: paling sedikit sekian kejadian ...
MIN_HARI = 2              # ... pada paling sedikit sekian hari berbeda
MIN_TERTANDAI = 5         # laju alarm keliru per kamera baru dilaporkan bila guru sudah menandai sebanyak ini
LAJU_KELIRU_TINGGI = 0.5
MAX_TITIK = 5


def analisis(records: list[dict], tz: tzinfo | None = None) -> dict:
    """Ringkasan pola dari daftar kejadian (bentuk `Riwayat.list`). `tz` None = zona waktu laptop."""
    nyata = [r for r in records if r.get("tanda") != "keliru"]
    per_jam = [0] * 24
    per_hari = [0] * 7
    titik: dict[tuple[str, int], dict] = defaultdict(lambda: {"jumlah": 0, "hari": set(), "jenis": Counter(), "nama": ""})
    kamera: dict[str, dict] = {}
    for r in records:
        key = r.get("kamera", "")
        k = kamera.setdefault(key, {"kamera": key, "nama": r.get("kamera_nama", ""), "total": 0, "nyata": 0,
                                    "benar": 0, "keliru": 0, "tindak": 0})
        k["nama"] = k["nama"] or r.get("kamera_nama", "")
        k["total"] += 1
        tanda = r.get("tanda", "")
        if tanda in ("benar", "keliru", "tindak"):
            k[tanda] += 1
        if tanda != "keliru":
            k["nyata"] += 1
    for r in nyata:
        moment = datetime.fromtimestamp(r["waktu"], tz)
        per_jam[moment.hour] += 1
        per_hari[moment.weekday()] += 1
        cell = titik[(r.get("kamera", ""), moment.hour)]
        cell["jumlah"] += 1
        cell["hari"].add(moment.date())
        cell["jenis"][r.get("jenis", "")] += 1
        cell["nama"] = cell["nama"] or r.get("kamera_nama", "")

    rawan = [{"kamera": key[0], "nama": cell["nama"], "jam": key[1], "jumlah": cell["jumlah"],
              "hari": len(cell["hari"]), "jenis": dict(cell["jenis"])}
             for key, cell in titik.items()
             if cell["jumlah"] >= MIN_KEJADIAN and len(cell["hari"]) >= MIN_HARI]
    rawan.sort(key=lambda t: (-t["jumlah"], -t["hari"], t["jam"], t["kamera"]))

    per_kamera = []
    for k in sorted(kamera.values(), key=lambda k: (-k["total"], k["kamera"])):
        tertandai = k["benar"] + k["keliru"] + k["tindak"]
        k["laju_keliru"] = round(k["keliru"] / tertandai, 3) if tertandai >= MIN_TERTANDAI else None
        per_kamera.append(k)

    return {"total": len(records), "nyata": len(nyata), "per_jam": per_jam, "per_hari": per_hari,
            "titik_rawan": rawan[:MAX_TITIK], "kamera": per_kamera, "teks": _teks(rawan[:MAX_TITIK], per_kamera)}


def _teks(rawan: list[dict], per_kamera: list[dict]) -> list[str]:
    lines = []
    for t in rawan:
        where = f" di {t['nama']}" if t["nama"] else ""
        lines.append(f"Sekitar pukul {t['jam']:02d}.00{where}: {t['jumlah']} kejadian dalam {t['hari']} hari berbeda.")
    for k in per_kamera:
        if k["laju_keliru"] is not None and k["laju_keliru"] >= LAJU_KELIRU_TINGGI:
            name = k["nama"] or "kamera utama"
            lines.append(f"{name}: {round(k['laju_keliru'] * 100)}% tanda guru adalah alarm keliru. "
                         "Periksa posisi kamera atau zona pantau.")
    if lines:
        lines.append("Ini indikasi pola untuk ditinjau guru, bukan kesimpulan.")
    return lines

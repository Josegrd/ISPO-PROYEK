"""Ringkasan pendapat AI dari catatan Riwayat untuk layar, disilangperiksa dengan tanda guru.

Yang paling penting dilihat guru: kejadian yang ditandai BENAR tetapi diredam AI (berbahaya), dan alarm KELIRU yang berhasil
diredam (manfaat). Aturan lulus memakai angka yang sama dengan `latih.ai_uji` (kejadian benar tetap berbunyi >= 95%, alarm
keliru teredam >= 50%) dan baru dinilai bila tanda guru cukup banyak; sebelum itu hasilnya "belum bisa dinilai".
Catatan guru tidak pernah ikut.
"""
from __future__ import annotations

from collections import Counter

MIN_BERTANDA = 20                 # tanda guru minimal (benar + keliru) sebelum aturan dinilai
LULUS_BENAR_TETAP = 0.95
LULUS_KELIRU_TEREDAM = 0.50
MAKS_TERBARU = 30
NYATA = ("benar", "tindak")


def ringkas_ai(items: list[dict], maks_terbaru: int = MAKS_TERBARU) -> dict:
    """Ringkasan dari daftar kejadian Riwayat (terbaru lebih dulu, bentuk `Riwayat.list`)."""
    dengan_ai = [i for i in items if isinstance(i.get("ai"), dict)]
    hitung = Counter(i["ai"].get("kejadian") for i in dengan_ai)
    nyata = [i for i in dengan_ai if i.get("tanda") in NYATA]
    keliru = [i for i in dengan_ai if i.get("tanda") == "keliru"]
    nyata_diredam = sum(bool(i["ai"].get("diredam")) for i in nyata)
    keliru_teredam = sum(bool(i["ai"].get("diredam")) for i in keliru)
    cukup = len(nyata) + len(keliru) >= MIN_BERTANDA and bool(nyata) and bool(keliru)
    lolos = None
    if cukup:
        lolos = bool((1 - nyata_diredam / len(nyata)) >= LULUS_BENAR_TETAP
                     and keliru_teredam / len(keliru) >= LULUS_KELIRU_TEREDAM)
    return {
        "total": len(dengan_ai),
        "kekerasan": hitung["kekerasan"], "bukan": hitung["bukan"], "ragu": hitung["tidak_yakin"], "galat": hitung["galat"],
        "diredam": sum(bool(i["ai"].get("diredam")) for i in dengan_ai),
        "waktu_habis": sum(bool(i["ai"].get("waktu_habis")) for i in dengan_ai),
        "silang": {"nyata": len(nyata), "nyata_diredam": nyata_diredam, "keliru": len(keliru),
                   "keliru_teredam": keliru_teredam, "min_bertanda": MIN_BERTANDA, "cukup_data": cukup,
                   "lolos_aturan": lolos, "bahaya": nyata_diredam > 0},
        "terbaru": [{"id": i["id"], "waktu": i["waktu"], "jenis": i["jenis"], "kamera_nama": i.get("kamera_nama", ""),
                     "tanda": i.get("tanda", ""),
                     "ai": {k: i["ai"].get(k) for k in ("kejadian", "keyakinan", "alasan", "model", "diredam", "waktu_habis")}}
                    for i in dengan_ai[:maks_terbaru]],
    }

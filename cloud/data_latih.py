"""Bahan latih dari penilaian AI: satu baris di tabel penilaian_ai (untuk ringkasan dan kecocokan) dan satu baris JSON di berkas
harian `<folder>/<sekolah_id>/<YYYY-MM-DD>.jsonl.gz` berisi urutan kerangka di sekitar momen itu beserta label AI dan skor model kita.

Gambar TIDAK disimpan di sini (klip bukti tetap diatur oleh Simpan klip sekolah). Berkas dipakai nanti untuk melatih ulang penilai
kerangka kita; model baru hanya dipasang bila lolos gerbang (tidak boleh turun di tolok ukur lama).
"""
from __future__ import annotations

import gzip
import json
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo

from .store import AI_LABEL, Toko

ZONA = ZoneInfo("Asia/Jakarta")


class DataLatih:
    def __init__(self, toko: Toko, folder: Path, waktu: Callable[[], float] = time.time) -> None:
        self.toko, self.folder, self._waktu = toko, Path(folder), waktu
        self._kunci = threading.Lock()

    def pencatat(self, sekolah_id: int) -> Callable[[dict], None]:
        return lambda data: self.catat(sekolah_id, data)

    def catat(self, sekolah_id: int, data: dict) -> int | None:
        ai = data.get("ai") if data.get("ai") in AI_LABEL else "tidak_yakin"
        kita = data.get("kita") if data.get("kita") in AI_LABEL else "bukan"
        sekarang = self._waktu()
        tanggal = datetime.fromtimestamp(sekarang, ZONA).strftime("%Y-%m-%d")
        nama = f"{int(sekolah_id)}/{tanggal}.jsonl.gz"
        rid = self.toko.catat_penilaian_ai(sekolah_id, data.get("kamera") or "", sekarang, data.get("pemicu") or "", kita,
                                           data.get("prob_kita"), ai, data.get("keyakinan"), data.get("penyedia") or "",
                                           data.get("model") or "", len(data.get("tingkat") or []) or 1, data.get("detik"),
                                           int(data.get("token_masuk") or 0), int(data.get("token_keluar") or 0), nama)
        baris = {"id": rid, "sekolah": int(sekolah_id), "waktu": round(sekarang, 2), "kamera": data.get("kamera") or "",
                 "pemicu": data.get("pemicu"), "kita": kita, "prob_kita": data.get("prob_kita"), "ai": ai,
                 "keyakinan": data.get("keyakinan"), "alasan": data.get("alasan") or "", "tingkat": data.get("tingkat") or [],
                 "pose": data.get("pose") or [], **({"teks": str(data["teks"])[:1000]} if data.get("teks") else {}),
                 **({"csi": data["csi"][:200]} if isinstance(data.get("csi"), list) and data["csi"] else {})}
        berkas = self.folder / nama
        with self._kunci:
            berkas.parent.mkdir(parents=True, exist_ok=True)
            with gzip.open(berkas, "at", encoding="utf-8") as f:          # tiap tambahan jadi anggota gzip baru; tetap terbaca utuh
                f.write(json.dumps(baris, ensure_ascii=False, separators=(",", ":")) + "\n")
        return rid

    def jumlah_berkas(self) -> dict:
        """Ukuran bahan latih di disk (untuk panel superadmin)."""
        n, byte = 0, 0
        if self.folder.is_dir():
            for p in self.folder.glob("*/*.jsonl.gz"):
                n += 1
                byte += p.stat().st_size
        return {"berkas": n, "byte": byte}

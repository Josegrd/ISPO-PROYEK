"""Pendapat kedua AI untuk versi cloud: HANYA mode anotasi, per sekolah, dengan kuota harian.

Yang dijamin di sini (selain jaminan sahabat/ai_verifikasi.py: kepala dipikselkan sebelum dikirim, dan frame yang tidak pasti aman
tidak dikirim):
- AI tidak pernah meredam alarm: Verifikator dibuat dengan menahan=False dan tidak ada jalur untuk mengubahnya. Alarm berbunyi seketika;
  pendapat AI hanya dicatat di Riwayat ("AI: bukan kekerasan (0.9)") supaya guru bisa menimbangnya;
- hanya berjalan untuk sekolah yang admin-nya menyalakannya (dengan pernyataan persetujuan orang tua) dan yang klipnya aktif;
  pengaturan dibaca TIAP kejadian, jadi mematikannya langsung berlaku tanpa menyambung ulang kamera;
- kuota panggilan per sekolah dan total per hari (zona Jakarta), supaya biaya penyedia tidak membengkak;
- kunci API hanya dari env SAHABAT_AI_KEY (atau berkas SAHABAT_AI_KEY_FILE); tidak disimpan di basis data dan tidak dicetak.
"""
from __future__ import annotations

import threading
from datetime import date, datetime
from typing import Callable
from zoneinfo import ZoneInfo

from sahabat import ai_penilai
from sahabat.ai_verifikasi import MODEL_BAWAAN, Verifikator

from .store import Toko

ZONA = ZoneInfo("Asia/Jakarta")
BATAS_SEKOLAH_BAWAAN = 30
BATAS_TOTAL_BAWAAN = 100
BATAS_KATA_SEKOLAH_BAWAAN = 60          # penilaian teks kata kasar: murah (teks saja), kuota terpisah dari gambar
BATAS_KATA_TOTAL_BAWAAN = 200


def hari_ini() -> date:
    return datetime.now(ZONA).date()


class BatasHarian:
    """Kuota panggilan AI per hari: per sekolah dan total. Aman dipakai dari banyak thread."""

    def __init__(self, maks_sekolah: int = BATAS_SEKOLAH_BAWAAN, maks_total: int = BATAS_TOTAL_BAWAAN,
                 hari: Callable[[], date] = hari_ini) -> None:
        self.maks_sekolah, self.maks_total, self._hari = maks_sekolah, maks_total, hari
        self._tanggal: date | None = None
        self._per_sekolah: dict[int, int] = {}
        self._total = 0
        self._kunci = threading.Lock()

    def ambil(self, sekolah_id: int) -> bool:
        """Mengambil satu panggilan. False bila sekolah ini atau seluruh server sudah mencapai batas hari ini."""
        with self._kunci:
            sekarang = self._hari()
            if sekarang != self._tanggal:
                self._tanggal, self._per_sekolah, self._total = sekarang, {}, 0
            if self._total >= self.maks_total or self._per_sekolah.get(sekolah_id, 0) >= self.maks_sekolah:
                return False
            self._per_sekolah[sekolah_id] = self._per_sekolah.get(sekolah_id, 0) + 1
            self._total += 1
            return True

    def terpakai(self, sekolah_id: int) -> int:
        with self._kunci:
            return self._per_sekolah.get(sekolah_id, 0) if self._tanggal == self._hari() else 0


class AiCloud:
    def __init__(self, toko: Toko, kunci: str, model: str = MODEL_BAWAAN, url: str = ai_penilai.URL_BAWAAN,
                 batas: BatasHarian | None = None, tanya: Callable = ai_penilai.tanya,
                 batas_kata: BatasHarian | None = None, panggil: Callable = ai_penilai.panggil) -> None:
        self.toko, self.model, self.url, self.batas, self._kunci, self._tanya = toko, model, url, batas or BatasHarian(), kunci, tanya
        self.batas_kata = batas_kata or BatasHarian(BATAS_KATA_SEKOLAH_BAWAAN, BATAS_KATA_TOTAL_BAWAAN)
        self._panggil = panggil

    def nilai_kata(self, sekolah_id: int, netral: str, petunjuk: str, kata: list[str]):
        """Pendapat AI atas TEKS ucapan yang dicurigai kasar (tanpa suara, tanpa gambar, tidak disimpan). None = tidak ditanyakan atau
        gagal; pemanggil lalu memakai keputusan lokal. Hanya untuk sekolah yang menyalakan AI, dan terbatas kuota harian."""
        from .kata_cloud import tanya_kata
        try:
            if not self.toko.sekolah(sekolah_id)["ai_aktif"] or not self.batas_kata.ambil(sekolah_id):
                return None
        except Exception:
            return None
        return tanya_kata(self._panggil, self.model, self._kunci, self.url, netral, petunjuk, kata)

    @classmethod
    def dari_env(cls, toko: Toko, env, **kw) -> "AiCloud | None":
        """None bila tidak ada kunci: fitur AI mati dan halaman memberi tahu admin."""
        kunci = (env.get("SAHABAT_AI_KEY") or "").strip()
        if not kunci and env.get("SAHABAT_AI_KEY_FILE"):                    # hanya berkas yang disebut eksplisit (bukan ~/.config)
            kunci = ai_penilai.baca_kunci(env=env) or ""
        if not kunci:
            return None

        def angka(nama: str, bawaan: int) -> int:
            try:
                return max(0, int(env.get(nama, bawaan)))
            except (TypeError, ValueError):
                return bawaan
        batas = BatasHarian(angka("SAHABAT_AI_BATAS_SEKOLAH", BATAS_SEKOLAH_BAWAAN), angka("SAHABAT_AI_BATAS_TOTAL", BATAS_TOTAL_BAWAAN))
        batas_kata = BatasHarian(angka("SAHABAT_AI_BATAS_KATA_SEKOLAH", BATAS_KATA_SEKOLAH_BAWAAN), angka("SAHABAT_AI_BATAS_KATA_TOTAL", BATAS_KATA_TOTAL_BAWAAN))
        return cls(toko, kunci, env.get("SAHABAT_AI_MODEL") or MODEL_BAWAAN, env.get("SAHABAT_AI_URL") or ai_penilai.URL_BAWAAN, batas,
                   batas_kata=batas_kata, **kw)

    def untuk(self, sekolah_id: int, riwayat) -> Verifikator:
        """Pemeriksa untuk satu sesi kamera sekolah ini (satu per kamera: hasilnya dibaca mesin kamera itu saja)."""
        def aktif() -> bool:
            try:
                return bool(riwayat.wants_frames and self.toko.sekolah(sekolah_id)["ai_aktif"])
            except Exception:
                return False                                       # ragu: tidak mengirim apa pun

        def tanya_berkuota(frames, model, kunci, url, timeout=ai_penilai.TIMEOUT_S):
            if not self.batas.ambil(sekolah_id):                  # kuota habis: tidak ada gambar yang keluar dari server
                return ai_penilai.Jawaban("galat", galat="batas_harian")
            return self._tanya(frames, model, kunci, url, timeout=timeout)

        return Verifikator(riwayat.ambil_frame, aktif, self._kunci, model=self.model, url=self.url, menahan=False,
                           batas_hari=10 ** 9, tanya=tanya_berkuota, workers=1)

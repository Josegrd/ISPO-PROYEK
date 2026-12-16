"""AI untuk versi cloud: router penyedia (SumoPod, OpenAI, Qwen), AI penentu per kamera, penilaian teks kata kasar, dan kuota.

Yang dijamin di sini (selain jaminan cloud/ai_penentu.py dan sahabat/ai_verifikasi.py: kepala dipikselkan sebelum dikirim, frame yang
tidak pasti aman tidak dikirim, dan kegagalan AI pada alarm model kita membuat alarm tetap berbunyi):
- hanya berjalan untuk sekolah yang admin-nya menyalakannya (dengan pernyataan persetujuan orang tua) dan yang klipnya aktif;
  pengaturan dibaca ulang terus, jadi mematikannya langsung berlaku tanpa menyambung ulang kamera;
- cara AI dipakai (penuh / ragu / catat) diatur superadmin per akun;
- kuota harian per sekolah dan total HANYA bila diisi di env (bawaan: tanpa batas, biaya ditanggung pemilik layanan);
- kunci API hanya dari env; tidak disimpan di basis data dan tidak dicetak.
"""
from __future__ import annotations

import threading
from datetime import date, datetime
from typing import Callable
from zoneinfo import ZoneInfo

from sahabat import ai_penilai
from sahabat.ai_verifikasi import MODEL_BAWAAN

from .ai_penentu import Penentu, detail_dari_env
from .ai_router import Penyedia, Router
from .store import Toko

ZONA = ZoneInfo("Asia/Jakarta")
BATAS_SEKOLAH_BAWAAN = 30
BATAS_TOTAL_BAWAAN = 100
BATAS_KATA_SEKOLAH_BAWAAN = 60          # penilaian teks kata kasar: murah (teks saja), kuota terpisah dari gambar
BATAS_KATA_TOTAL_BAWAAN = 200
TANPA_BATAS = 10 ** 9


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
    def __init__(self, toko: Toko, kunci: str = "", model: str = MODEL_BAWAAN, url: str = ai_penilai.URL_BAWAAN,
                 batas: BatasHarian | None = None, batas_kata: BatasHarian | None = None, panggil: Callable = ai_penilai.panggil,
                 router: Router | None = None, data_latih=None, detail: str = "low") -> None:
        """router None: satu penyedia dari kunci/url/model (dipakai uji dan pemasangan lama)."""
        self.toko, self._kunci = toko, kunci
        self.router = router or Router([Penyedia("sumopod", url, kunci, model)], panggil=panggil)
        self.model = self.router.model_utama or model
        self.batas = batas or BatasHarian(TANPA_BATAS, TANPA_BATAS)
        self.batas_kata = batas_kata or BatasHarian(TANPA_BATAS, TANPA_BATAS)
        self.data_latih, self.detail = data_latih, detail

    def nilai_kata(self, sekolah_id: int, teks: str, kata: list[str]):
        """Pendapat AI atas TEKS ucapan yang dicurigai kasar (tanpa suara, tanpa gambar, tidak disimpan). None = tidak ditanyakan atau
        gagal; pemanggil lalu memakai keputusan lokal. Hanya untuk sekolah yang menyalakan AI, dan terbatas kuota harian bila diisi."""
        from .kata_cloud import tanya_kata
        try:
            if not self.toko.sekolah(sekolah_id)["ai_aktif"] or not self.batas_kata.ambil(sekolah_id):
                return None
        except Exception:
            return None

        def lewat_router(model, content, kunci, url, timeout=ai_penilai.TIMEOUT_S):
            b = self.router.panggil(content, "cepat", timeout=timeout)
            return b.teks, b.token_masuk, b.token_keluar, b.detik
        return tanya_kata(lewat_router, self.model, "", "", teks, kata)

    @classmethod
    def dari_env(cls, toko: Toko, env, **kw) -> "AiCloud | None":
        """None bila tidak ada satu pun kunci penyedia: fitur AI mati dan halaman memberi tahu admin."""
        router = Router.dari_env(env)
        if not router.ada:
            return None

        def batas(nama: str) -> int:
            """Kosong atau 0 = tanpa batas; angka tak sah juga dianggap tanpa batas (tidak diam-diam mematikan AI)."""
            try:
                n = int(env.get(nama) or 0)
            except (TypeError, ValueError):
                return TANPA_BATAS
            return n if n > 0 else TANPA_BATAS
        return cls(toko, router.penyedia[0].kunci, router.model_utama, router.penyedia[0].url,
                   BatasHarian(batas("SAHABAT_AI_BATAS_SEKOLAH"), batas("SAHABAT_AI_BATAS_TOTAL")),
                   BatasHarian(batas("SAHABAT_AI_BATAS_KATA_SEKOLAH"), batas("SAHABAT_AI_BATAS_KATA_TOTAL")),
                   router=router, detail=detail_dari_env(env), **kw)

    def pendengar(self, sekolah_id: int, sumber: str, kunci_sumber: str, umumkan, kamera):
        """AI pendengar (cloud/ai_suara.py) untuk satu sumber suara sekolah ini. Aktif hanya bila admin menyalakan AI; cara pakainya
        mengikuti mode AI akun (penuh/ragu/catat) yang diatur superadmin. Kuota memakai batas kata (bila diisi)."""
        from .ai_suara import PendengarAI

        def aktif() -> bool:
            try:
                return bool(self.toko.sekolah(sekolah_id)["ai_aktif"])
            except Exception:
                return False

        return PendengarAI(self.router, aktif=aktif, mode=lambda: self.toko.ai_mode(sekolah_id),
                           kuota=lambda: self.batas_kata.ambil(sekolah_id),
                           catat=self.data_latih.pencatat(sekolah_id) if self.data_latih is not None else None,
                           umumkan=umumkan, kamera=kamera, sumber=sumber, kunci_sumber=kunci_sumber, detail=self.detail)

    def untuk(self, sekolah_id: int, riwayat) -> Penentu:
        """Penentu untuk satu sesi kamera sekolah ini (satu per kamera: hasilnya dibaca mesin kamera itu saja)."""
        def aktif() -> bool:
            try:
                return bool(riwayat.wants_frames and self.toko.sekolah(sekolah_id)["ai_aktif"])
            except Exception:
                return False                                       # ragu: tidak mengirim apa pun

        return Penentu(riwayat.ambil_frame, aktif, self.router, mode=lambda: self.toko.ai_mode(sekolah_id),
                       kuota=lambda: self.batas.ambil(sekolah_id),
                       catat=self.data_latih.pencatat(sekolah_id) if self.data_latih is not None else None, detail=self.detail)

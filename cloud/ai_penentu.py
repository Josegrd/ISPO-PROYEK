"""AI sebagai penentu sementara untuk satu kamera (versi cloud), sambil mengumpulkan bahan latih untuk model kita.

Tiga cara (dipilih superadmin per akun, dibaca ulang tiap beberapa detik, jadi berlaku tanpa menyambung ulang kamera):
- penuh: alarm kekerasan dari model kita DITAHAN sampai AI menjawab, lalu hanya diredam bila AI yakin itu bukan kekerasan.
  Selain itu kamera DIPINDAI berkala saat ada >= 2 orang yang bergerak (dan segera saat skor model kita mulai naik), supaya
  kejadian yang terlewat oleh model kita tetap bisa dibunyikan oleh AI. Inilah yang membuat ketepatan tidak lagi dibatasi model kita.
  Kerumunan: >= 4 orang berdekatan (dalam sekitar satu tinggi badan dari satu orang di tengah) selama >= 4 detik juga dipindai, dengan
  pertanyaan khusus: apakah ada siswa yang dikerubungi, dipojokkan, dipalak, atau dikeroyok. Kerumunan yang tetap ada (mis. kelas)
  dipindai makin jarang (1, 2, 4, ... sampai 10 menit) sampai bubar, jadi biayanya kecil.
- ragu: hanya alarm model kita yang diperiksa AI (tanpa pindai berkala). Langkah tengah saat model kita sudah cukup pintar.
- catat: model kita yang memutuskan; AI hanya mencatat pendapatnya (perilaku lama).

Penilaian bertingkat: model murah/cepat dulu; bila jawabannya mencurigakan atau ragu, dikonfirmasi model kuat, sebisa mungkin dari
penyedia LAIN. Pengaman tetap sama dengan sahabat/ai_verifikasi.py: hanya frame yang kepalanya sudah dipikselkan yang dikirim, frame
tanpa orang terdeteksi tidak dikirim, dan semua kegagalan pada alarm model kita berujung alarm berbunyi (bila ragu, bunyikan).
Semua penyedia mati: keputusan kembali ke model kita.

Setiap jawaban AI disimpan sebagai bahan latih (cloud/data_latih.py): urutan kerangka di sekitar momen itu, skor model kita, dan label
AI. Gambar tidak disimpan di sini.
"""
from __future__ import annotations

import json
import os
import queue
import re
import threading
import time
from collections import deque
from typing import Callable

import numpy as np

from sahabat import ai_penilai
from sahabat.ai_verifikasi import SEBELUM_S, SESUDAH_S, Hasil, Verifikator, siapkan_frame

from .ai_router import Balasan, Router, SemuaGagal

PROMPT_PINDAI = (
    "Anda membantu guru memantau kamera sekolah. Gambar-gambar berikut berurutan dari satu kamera (sekitar 3 detik); "
    "wajah sengaja dipikselkan. Apakah terlihat KEKERASAN FISIK (memukul, menendang, mendorong keras, mencekik, menjambak, "
    "mengeroyok), atau orang JATUH (terjatuh lalu terbaring/tidak segera bangun)? Gerakan ramah (tos, rangkul, pelukan, bercanda "
    "ringan, berlari, olahraga, duduk di lantai dengan sengaja, membungkuk mengambil barang) BUKAN kejadian. Jangan menebak "
    "identitas siapa pun. Jawab HANYA satu objek JSON: "
    '{"kejadian": "kekerasan" | "jatuh" | "bukan" | "tidak_yakin", "keyakinan": angka 0 sampai 1, '
    '"alasan": paling banyak 20 kata bahasa Indonesia berdasarkan gerakan yang terlihat}. '
    'Bila gambar kurang jelas atau Anda ragu, jawab "tidak_yakin".'
)
KEJADIAN_PINDAI = ("kekerasan", "jatuh", "bukan", "tidak_yakin")

PROMPT_KERUMUNAN = (
    "Anda membantu guru memantau kamera sekolah. Gambar-gambar berikut berurutan dari satu kamera (sekitar 4 detik); wajah sengaja "
    "dipikselkan. Ada sekelompok orang berkumpul berdekatan. Apakah ini PERUNDUNGAN BERKELOMPOK: satu orang dikerubungi atau "
    "dikepung, dipojokkan ke dinding/sudut, dipalak, didorong-dorong, ditarik, barangnya direbut, atau dikeroyok, sementara ia tampak "
    "terdesak atau menghindar? Berkumpul biasa (mengobrol, belajar kelompok, duduk di kelas, antre, menonton HP bersama, bermain, "
    "berfoto, merayakan) BUKAN kejadian. Jangan menebak identitas siapa pun. Jawab HANYA satu objek JSON: "
    '{"kejadian": "kerumunan" | "kekerasan" | "jatuh" | "bukan" | "tidak_yakin", "keyakinan": angka 0 sampai 1, '
    '"alasan": paling banyak 20 kata bahasa Indonesia berdasarkan yang terlihat}. "kerumunan" = perundungan berkelompok tanpa '
    'pukulan jelas; "kekerasan" = ada pukulan, tendangan, atau dorongan keras. Bila gambar kurang jelas atau Anda ragu, jawab "tidak_yakin".'
)
KEJADIAN_KERUMUNAN = ("kerumunan",) + KEJADIAN_PINDAI

MODE_CACHE_S = 3.0
PINDAI_S = 3.0                  # jeda minimal antar pindai berkala satu kamera
JEDA_CALON_S = 1.5              # jeda minimal pindai karena skor model kita mulai naik
PROB_CALON = 0.30               # skor pasangan model kita yang sudah patut dipindai (ambang alarm jauh lebih tinggi)
GERAK_MIN = 0.12                # perpindahan badan minimal (relatif tinggi badan) dalam ~0,7 dtk agar pindai berkala jalan
AMBANG_ALARM = 0.60             # keyakinan minimal AI untuk membunyikan alarm dari pindai
JEDA_SETELAH_ALARM_S = 20.0     # setelah AI membunyikan alarm, pindai berhenti sebentar (tidak membanjiri alarm)
SESUDAH_PINDAI_S = 1.0          # tunggu frame sesudah momen pindai
N_PINDAI = 4
TENGGAT_PINDAI_S = 25.0
KERUMUNAN_MIN = 4               # orang dalam satu kerumunan (termasuk yang di tengah)
JARAK_KERUMUNAN = 1.0           # jarak pusat badan maksimal, dikali rata-rata tinggi badan kedua orang
SKALA_MIRIP = 0.5               # tinggi badan dua orang minimal setengahnya (bukan orang jauh yang kebetulan bertumpuk di gambar)
KERUMUNAN_S = 4.0               # kerumunan harus bertahan sekian detik sebelum dipindai
KEDIP_S = 1.5                   # kerumunan yang hilang sebentar (orang tertutup) masih dianggap sama
BUBAR_S = 10.0                  # kerumunan dianggap bubar sesudah tidak terlihat sekian detik: jeda pindai kembali pendek
JEDA_KERUMUNAN_S = 60.0         # jeda pindai kerumunan yang sama, berlipat dua tiap kali sampai JEDA_KERUMUNAN_MAKS_S
JEDA_KERUMUNAN_MAKS_S = 600.0
CSI_SEBELUM_S, CSI_SESUDAH_S = 10.0, 2.0      # jendela ringkasan sensor yang ikut disimpan di data latih
SEBELUM_KERUMUNAN_S = 3.0


def parse_pindai(teks: str, boleh: tuple[str, ...] = KEJADIAN_PINDAI) -> tuple[str, float, str]:
    match = re.search(r"\{.*\}", teks or "", re.DOTALL)
    try:
        data = json.loads(match.group(0)) if match else None
    except ValueError:
        data = None
    if not isinstance(data, dict) or data.get("kejadian") not in boleh:
        return "tidak_yakin", 0.0, "jawaban model tidak sah"
    try:
        yakin = min(1.0, max(0.0, float(data.get("keyakinan", 0.0))))
    except (TypeError, ValueError):
        yakin = 0.0
    return data["kejadian"], yakin, str(data.get("alasan", ""))[:ai_penilai.MAX_ALASAN]


def parse_kerumunan(teks: str) -> tuple[str, float, str]:
    return parse_pindai(teks, KEJADIAN_KERUMUNAN)


def ukuran_kerumunan(posisi: list[tuple[float, float, float]]) -> int:
    """Kerumunan terbesar: jumlah orang yang pusat badannya dekat dengan satu orang (dia sendiri ikut dihitung). posisi = (x, y, tinggi).
    Hanya orang dengan tinggi badan sebanding yang dihitung dekat, supaya orang di depan dan di belakang yang bertumpuk di gambar tidak
    dianggap berkerumun."""
    terbesar = 0
    for xi, yi, hi in posisi:
        n = 0
        for xj, yj, hj in posisi:
            if min(hi, hj) / max(hi, hj) >= SKALA_MIRIP and np.hypot(xj - xi, yj - yi) <= JARAK_KERUMUNAN * (hi + hj) / 2:
                n += 1
        terbesar = max(terbesar, n)
    return terbesar


def isi_gambar(frames: list[bytes], teks: str, detail: str = "") -> list[dict]:
    content = ai_penilai.isi_gambar(frames, teks)
    if detail:                                           # "low": gambar dinilai pada resolusi rendah (jauh lebih murah)
        for c in content:
            if c.get("type") == "image_url":
                c["image_url"]["detail"] = detail
    return content


def _pusat(kp, conf) -> tuple[float, float, float] | None:
    """(x, y, tinggi) badan dari titik yang cukup yakin."""
    try:
        k, c = np.asarray(kp, dtype=float), np.asarray(conf, dtype=float)
        ok = k[c >= 0.3] if len(c) == len(k) else k
    except (TypeError, ValueError):
        return None
    if len(ok) < 4:
        return None
    tinggi = float(ok[:, 1].max() - ok[:, 1].min())
    return float(ok[:, 0].mean()), float(ok[:, 1].mean()), max(tinggi, 1.0)


def jejak_pose(rekaman: list, t_acuan: float, maks: int = 40) -> list[dict]:
    """Urutan kerangka (bahan latih) dari frame penyangga: waktu relatif, ukuran gambar, skor model kita, dan titik tiap orang."""
    out = []
    langkah = max(1, len(rekaman) // maks)
    for t, _, overlay in rekaman[::langkah][:maks]:
        o = overlay or {}
        out.append({"t": round(t - t_acuan, 2), "ukuran": o.get("ukuran"),
                    "skor": (o.get("skor") or {}).get("kekerasan"),
                    "orang": [{"id": p.get("id"), "kp": p.get("kp"), "conf": p.get("conf")} for p in o.get("orang") or []]})
    return out


class Penentu(Verifikator):
    def __init__(self, ambil_frame: Callable, siap: Callable[[], bool], router: Router, *, mode: Callable[[], str],
                 kuota: Callable[[], bool] = lambda: True, catat: Callable[[dict], None] | None = None,
                 detail: str = "low", clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 workers: int = 2, batas_s: float = 10.0) -> None:
        self._mode_fn, self._mode_cache = mode, ("catat", float("-inf"))
        super().__init__(ambil_frame, siap, "", model=router.model_utama, url="", menahan=False, batas_s=batas_s,
                         batas_hari=10 ** 9, clock=clock, sleep=sleep, workers=workers)
        self._router, self._kuota, self._catat, self._detail = router, kuota, catat, detail
        self._alarm: queue.Queue[dict] = queue.Queue()
        self._pindai_jalan = False
        self._pindai_terakhir = float("-inf")
        self._diam_sampai = float("-inf")
        self._jejak: dict[int, deque] = {}
        self._kerumunan_sejak: float | None = None
        self._kerumunan_akhir = float("-inf")
        self._kerumunan_berikut = float("-inf")
        self._kerumunan_jeda = JEDA_KERUMUNAN_S
        self.sensor: Callable[[], object] | None = None      # () -> PemicuSensor kamera ini atau None (diisi pemroses)

    # ---- mode -----------------------------------------------------------------------------------

    def mode(self) -> str:
        nilai, kapan = self._mode_cache
        now = self._clock()
        if now - kapan >= MODE_CACHE_S:
            try:
                nilai = self._mode_fn()
            except Exception:
                nilai = "catat"                          # ragu: model kita yang memutuskan, alarm tidak pernah ditahan
            self._mode_cache = (nilai, now)
        return nilai

    @property
    def menahan(self) -> bool:                           # dibaca Engine: alarm kekerasan model kita ditahan sampai AI menjawab
        return self.mode() in ("penuh", "ragu")

    @menahan.setter
    def menahan(self, nilai) -> None:                    # Verifikator.__init__/atur_mode: cara dipilih superadmin, bukan di sini
        pass

    # ---- alarm model kita (ditahan atau dicatat) ---------------------------------------------------

    def _kerja(self, key: int, kamera: str, t_event: float, deadline: float) -> None:
        try:
            jawaban = self._nilai(kamera, t_event, deadline)
        except Exception as exc:
            jawaban = ai_penilai.Jawaban("galat", galat=type(exc).__name__)
        with self._lock:
            self._menunggu = max(0, self._menunggu - 1)
            self._terakhir = (jawaban, self._clock())
        self._selesai.put(Hasil(key, jawaban, getattr(jawaban, "model_dipakai", "") or self.model))

    def _nilai(self, kamera: str, t_event: float, deadline: float) -> ai_penilai.Jawaban:
        while self._clock() < min(t_event + SESUDAH_S, deadline - 4.0):
            self._sleep(0.1)
        rekaman = self._ambil(kamera, t_event - SEBELUM_S, t_event + SESUDAH_S)
        frames = siapkan_frame(rekaman, t_event)
        if not frames:
            return ai_penilai.Jawaban("galat", galat="tanpa_frame_aman")
        if not self._kuota():
            return ai_penilai.Jawaban("galat", galat="batas_harian")

        def perlu_kuat(j):                               # redam hanya dengan keyakinan tinggi; ragu: minta pendapat model kuat
            return j.kejadian == "tidak_yakin" or (j.kejadian == "bukan" and j.keyakinan < self.ambang)

        jawaban, tingkat = self.bertingkat(frames, ai_penilai.PROMPT, ai_penilai.parse_jawaban, deadline, perlu_kuat)
        skor = max(((o or {}).get("skor") or {}).get("kekerasan") or 0.0 for _, _, o in rekaman) if rekaman else None
        self._simpan(kamera, t_event, "alarm_kita", "kekerasan", skor, jawaban, tingkat, rekaman)
        return jawaban

    # ---- pindai: AI yang membunyikan alarm --------------------------------------------------------

    def amati(self, t: float, kamera: str, alarm_aktif: bool) -> None:
        """Dipanggil tiap frame sesudah mesin menilai. Memutuskan apakah momen ini perlu dipindai AI (hanya mode penuh)."""
        if self.mode() != "penuh":
            self._jejak.clear()
            self._kerumunan_sejak = None
            return
        terbaru = self._ambil(kamera, t - 0.3, t + 0.01)
        if not terbaru:
            return
        overlay = terbaru[-1][2] or {}
        orang = overlay.get("orang") or []
        skor = float((overlay.get("skor") or {}).get("kekerasan") or 0.0)
        gerak, cukup, posisi = 0.0, 0, []
        for p in orang:
            pos = _pusat(p.get("kp"), p.get("conf"))
            if pos is None or p.get("id") is None:
                continue
            cukup += 1
            posisi.append(pos)
            dq = self._jejak.setdefault(int(p["id"]), deque(maxlen=30))
            dq.append((t, *pos))
            lama = next((x for x in dq if t - x[0] <= 0.9), None)
            if lama is not None and t - lama[0] >= 0.4:
                gerak = max(gerak, float(np.hypot(pos[0] - lama[1], pos[1] - lama[2])) / pos[2])
        for i in [i for i, dq in self._jejak.items() if t - dq[-1][0] > 3.0]:
            del self._jejak[i]
        self._amati_kerumunan(t, posisi)
        if alarm_aktif or self._pindai_jalan or t < self._diam_sampai:
            return
        sejak = t - self._pindai_terakhir
        if skor >= PROB_CALON and sejak >= JEDA_CALON_S:
            pemicu = "calon"
        elif (self._kerumunan_sejak is not None and t - self._kerumunan_sejak >= KERUMUNAN_S and t >= self._kerumunan_berikut
              and sejak >= PINDAI_S):
            pemicu = "kerumunan"
        elif cukup >= 2 and gerak >= GERAK_MIN and sejak >= PINDAI_S:
            pemicu = "pindai"
        elif cukup >= 1 and sejak >= PINDAI_S and self._gerak_sensor(t):
            pemicu = "sensor"                             # gerak dirasakan papan ESP32: satu orang, atau gerak kecil yang tidak lolos GERAK_MIN.
                                                          # Tanpa orang terdeteksi tidak dipindai: kepala tidak bisa dipikselkan (privasi)
        else:
            return
        if not self.siap_menerima():
            return
        if pemicu == "kerumunan":                         # kerumunan yang sama dipindai makin jarang sampai bubar
            self._kerumunan_berikut = t + self._kerumunan_jeda
            self._kerumunan_jeda = min(self._kerumunan_jeda * 2, JEDA_KERUMUNAN_MAKS_S)
        self._pindai_jalan, self._pindai_terakhir = True, t
        try:
            self._pool.submit(self._kerja_pindai, t, kamera, pemicu, skor)
        except RuntimeError:                              # sudah ditutup
            self._pindai_jalan = False

    def _pemicu_sensor(self):
        try:
            return self.sensor() if self.sensor is not None else None
        except Exception:
            return None

    def _gerak_sensor(self, t: float) -> bool:
        ps = self._pemicu_sensor()
        try:
            return bool(ps is not None and ps.gerak(t))
        except Exception:
            return False

    def _amati_kerumunan(self, t: float, posisi: list) -> None:
        if ukuran_kerumunan(posisi) >= KERUMUNAN_MIN:
            if self._kerumunan_sejak is None:
                self._kerumunan_sejak = t
            self._kerumunan_akhir = t
            return
        if self._kerumunan_sejak is not None and t - self._kerumunan_akhir > KEDIP_S:
            self._kerumunan_sejak = None
        if t - self._kerumunan_akhir > BUBAR_S:
            self._kerumunan_jeda, self._kerumunan_berikut = JEDA_KERUMUNAN_S, float("-inf")

    def ambil_alarm(self) -> list[dict]:
        out = []
        while True:
            try:
                out.append(self._alarm.get_nowait())
            except queue.Empty:
                return out

    def _kerja_pindai(self, t: float, kamera: str, pemicu: str, skor: float) -> None:
        try:
            while self._clock() < t + SESUDAH_PINDAI_S:
                self._sleep(0.1)
            kerumunan = pemicu == "kerumunan"
            rekaman = self._ambil(kamera, t - (SEBELUM_KERUMUNAN_S if kerumunan else 2.0), t + SESUDAH_PINDAI_S)
            frames = siapkan_frame(rekaman, t - 0.5, n=N_PINDAI)
            if not frames or not self._kuota():
                return

            def perlu_kuat(j):                            # yang mencurigakan atau ragu dikonfirmasi; "bukan" cukup sekali
                return j.kejadian in ("kekerasan", "jatuh", "kerumunan", "tidak_yakin")

            prompt, parse = (PROMPT_KERUMUNAN, parse_kerumunan) if kerumunan else (PROMPT_PINDAI, parse_pindai)
            jawaban, tingkat = self.bertingkat(frames, prompt, parse, self._clock() + TENGGAT_PINDAI_S, perlu_kuat)
            if jawaban.kejadian in ("kekerasan", "jatuh", "kerumunan") and jawaban.keyakinan >= AMBANG_ALARM:
                self._diam_sampai = self._clock() + JEDA_SETELAH_ALARM_S
                self._alarm.put({"jenis": jawaban.kejadian, "kejadian": jawaban.kejadian, "keyakinan": round(jawaban.keyakinan, 2),
                                 "alasan": jawaban.alasan, "model": getattr(jawaban, "model_dipakai", ""), "pemicu": pemicu})
            with self._lock:
                self._terakhir = (jawaban, self._clock())
            self._simpan(kamera, t, pemicu, "bukan", skor, jawaban, tingkat, rekaman)
        except Exception:
            pass                                          # pindai hanya tambahan: gagal berarti model kita tetap yang memutuskan
        finally:
            self._pindai_jalan = False

    # ---- bersama ------------------------------------------------------------------------------------

    def bertingkat(self, frames: list[bytes], prompt: str, parse: Callable, batas_waktu: float,
                   perlu_kuat: Callable[[ai_penilai.Jawaban], bool]) -> tuple[ai_penilai.Jawaban, list[dict]]:
        """Model cepat dulu; bila `perlu_kuat`, model kuat (sebisa mungkin penyedia lain). Tidak pernah melempar galat."""
        content = isi_gambar(frames, prompt, self._detail)
        try:
            b1 = self._router.panggil(content, "cepat", batas_waktu=batas_waktu)
        except SemuaGagal:
            return ai_penilai.Jawaban("galat", galat="semua_penyedia_gagal"), []
        j1 = self._jawaban(b1, parse)
        tingkat = [self._ringkas(j1, b1, 1)]
        if not perlu_kuat(j1) or not self._router.bisa_konfirmasi(b1):
            return j1, tingkat
        try:
            b2 = self._router.panggil(content, "kuat", hindari=b1.penyedia, batas_waktu=batas_waktu)
        except SemuaGagal:
            return j1, tingkat                            # konfirmasi tidak tersedia: jawaban pertama yang dipakai
        j2 = self._jawaban(b2, parse)
        j2.token_masuk += j1.token_masuk
        j2.token_keluar += j1.token_keluar
        return j2, tingkat + [self._ringkas(j2, b2, 2)]

    @staticmethod
    def _jawaban(b: Balasan, parse: Callable) -> ai_penilai.Jawaban:
        kejadian, yakin, alasan = parse(b.teks)
        j = ai_penilai.Jawaban(kejadian, yakin, alasan, b.token_masuk, b.token_keluar, b.detik)
        j.model_dipakai = f"{b.penyedia}/{b.model}"
        j.penyedia, j.model_nama = b.penyedia, b.model
        return j

    @staticmethod
    def _ringkas(j: ai_penilai.Jawaban, b: Balasan, tingkat: int) -> dict:
        return {"tingkat": tingkat, "penyedia": b.penyedia, "model": b.model, "kejadian": j.kejadian,
                "keyakinan": round(j.keyakinan, 2), "alasan": j.alasan, "detik": round(b.detik, 2)}

    def _simpan(self, kamera, t, pemicu, kita, skor, jawaban, tingkat, rekaman) -> None:
        if self._catat is None or not tingkat:
            return
        try:
            ps = self._pemicu_sensor()
            csi = ps.ringkas(t, t - CSI_SEBELUM_S, t + CSI_SESUDAH_S) if ps is not None else []
            self._catat({**({"csi": csi} if csi else {}), "kamera": kamera, "pemicu": pemicu, "kita": kita, "prob_kita": skor, "ai": jawaban.kejadian,
                         "keyakinan": jawaban.keyakinan, "alasan": jawaban.alasan, "tingkat": tingkat,
                         "penyedia": getattr(jawaban, "penyedia", ""), "model": getattr(jawaban, "model_nama", ""),
                         "detik": sum(x["detik"] for x in tingkat), "token_masuk": jawaban.token_masuk,
                         "token_keluar": jawaban.token_keluar, "pose": jejak_pose(rekaman or [], t)})
        except Exception:
            pass                                          # bahan latih tidak boleh mengganggu keputusan

    def status(self) -> dict:
        st = super().status()
        st["mode"] = {"penuh": "penentu", "ragu": "redam", "catat": "anotasi"}.get(self.mode(), "anotasi")
        st["model"] = self._router.model_utama
        return st


def detail_dari_env(env=os.environ) -> str:
    nilai = (env.get("SAHABAT_AI_DETAIL") or "low").strip().lower()
    return "" if nilai in ("", "auto", "-") else nilai

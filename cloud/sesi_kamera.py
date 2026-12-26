"""Satu sesi kamera dari browser: mesin SAHABAT + Riwayat milik sekolah. Tidak ada jaringan di sini (diuji dengan pose tiruan).

Browser mengirim frame JPEG; `proses` memutar mesin yang sama dengan aplikasi lokal (Engine.step) dan mengembalikan status
untuk layar. Kejadian baru (jatuh/kekerasan) dicatat Riwayat sekolah itu dan ditulis juga ke tabel kejadian cloud.

Klip yang disimpan TIDAK pernah disamarkan: wajah dan video asli dipakai sebagai barang bukti (kebijakan pemilik proyek). Pintunya
adalah persetujuan orang tua: Simpan klip mati sampai admin sekolah menyalakannya dengan pernyataan itu. Hanya gambar yang dikirim ke
penyedia AI pihak ketiga yang tetap dipikselkan (sahabat/ai_verifikasi.py), karena itu bukan barang bukti.
RiwayatSamar tetap ada untuk dipakai bila kebijakan berubah, tetapi tidak dipakai oleh buat_riwayat.
"""
from __future__ import annotations

import dataclasses
import math
import os
import queue
import time
from pathlib import Path

import cv2
import numpy as np

from sahabat.ai_verifikasi import siapkan_frame
from sahabat.anonim import jumlah_tak_tersamarkan, pikselkan, samarkan
from sahabat.riwayat import Riwayat

from .pemicu_sensor import HEMAT_ANTAR_S
from .store import CloudError, Toko

MAKS_JPEG_BYTE = 300 * 1024
MAKS_SISI_MASUK = 1920          # gambar lebih besar ditolak
LEBAR_KERJA = 960               # gambar lebih lebar diperkecil sebelum dinilai


def fps_cloud(env=None) -> float:
    """Laju penilaian per kamera di cloud (SAHABAT_CLOUD_FPS): 15 bawaan, dibatasi 5 sampai 30. Browser mengikuti angka ini (dikirim saat sambung);
    bila server tidak sanggup, laju turun sendiri karena frame berikutnya baru dikirim setelah jawaban datang."""
    try:
        n = float((os.environ if env is None else env).get("SAHABAT_CLOUD_FPS", "15"))
    except ValueError:
        return 15.0
    return min(30.0, max(5.0, n))


FPS_CLOUD = fps_cloud()
MIN_ANTAR_S = 0.8 / FPS_CLOUD   # frame yang datang lebih rapat dari ini dilewati (klien tidak boleh membanjiri server)


def config_laju(cfg, fps: float):
    """Config untuk laju `fps`. Konfirmasi alarm dihitung dalam JUMLAH penilaian (jatuh 3 dari 5, kekerasan 6 dari 10, dilatih pada 10 Hz), jadi
    jumlahnya ikut diskalakan supaya lamanya tetap sama; kalau tidak, alarm cukup menyala dalam waktu lebih pendek dan alarm keliru bertambah.
    k dibulatkan ke atas (tidak lebih longgar), n ke terdekat. Parameter berbasis detik tidak disentuh."""
    if abs(fps - 10.0) < 1e-9:
        return cfg
    f = fps / 10.0
    return dataclasses.replace(cfg, rate_hz=fps, confirm_k=math.ceil(cfg.confirm_k * f), confirm_n=round(cfg.confirm_n * f),
                               fall_confirm_k=math.ceil(cfg.fall_confirm_k * f), fall_confirm_n=round(cfg.fall_confirm_n * f))


TINGKAT = "kepala"
SEBELUM_TERLEWAT_S, SESUDAH_TERLEWAT_S, JEDA_TERLEWAT_S = 30.0, 3.0, 10.0
ALARM_OTOMATIS_S = 5.0          # bila sekolah memilih: alarm kembali normal sendiri sesudah sekian detik
CEK_PILIHAN_S = 3.0
TEKS_KERUMUNAN = "KERUMUNAN MENCURIGAKAN: ADA SISWA YANG DIKERUBUNGI"
JENIS_KENALI = ("jatuh", "kekerasan", "kerumunan")   # kejadian kamera yang dicoba dikenali wajahnya (Riwayat + WhatsApp)
SEBELUM_KENALI_S = 2.0


class RiwayatSamar(Riwayat):
    """Riwayat yang menyamarkan frame sebelum masuk ke klip."""

    def frame(self, t: float, jpeg: bytes, kamera: str = "", overlay: dict | None = None) -> None:
        if not self.wants_frames:
            return
        super().frame(t, self._aman(jpeg, overlay), kamera, overlay)

    @staticmethod
    def _aman(jpeg: bytes, overlay: dict | None) -> bytes:
        image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            return b""
        orang = (overlay or {}).get("orang")
        if orang is None or jumlah_tak_tersamarkan(orang, TINGKAT) > 0:
            out = image.copy()                                       # tak yakin: seluruh frame dipikselkan
            pikselkan(out, (0, 0, out.shape[1], out.shape[0]))
        elif orang:
            out = samarkan(image, orang, TINGKAT)
        else:
            out = image
        ok, buf = cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, 85])
        return buf.tobytes() if ok else b""


def buat_riwayat(folder: Path, pengaturan: dict) -> Riwayat:
    """Riwayat sekolah: klip hanya disimpan bila sekolah menyalakannya, dan selalu apa adanya (barang bukti)."""
    r = Riwayat(folder, keep_clips=bool(pengaturan["unggah_klip"]), before_s=5.0, after_s=3.0,
                keep_days=float(pengaturan["retensi_hari"]))
    r.ring_s = SEBELUM_TERLEWAT_S                                  # penyangga memori 30 dtk untuk tombol "kejadian terlewat"
    return r


def catat_kata_kasar(riwayat: Riwayat, t: float, kamera: str, nama: str, teks: str, note: str = "", jenis: str = "kata_kasar"):
    """Kata kasar / bullying verbal / suara darurat sebagai kejadian Riwayat: hanya waktu, kamera, dan teks peringatan yang SUDAH
    tersensor (mis. 'a*u' atau 'ejekan'). Suara tidak direkam di sini. Klip videonya (detik sebelum dan sesudah) ada bila sekolah
    menyalakan Simpan klip, jadi guru bisa memutar ulang momennya."""
    rec = riwayat.event(t, jenis if jenis in ("kata_kasar", "suara_darurat") else "kata_kasar", "none", [], "suara",
                        kamera=kamera, kamera_nama=nama)
    if rec is not None and teks:
        riwayat.set_tindak(rec.id, None, ("Terdengar: " + teks + (" · " + note if note else ""))[:200])
    return rec


class SesiKamera:
    def __init__(self, engine, riwayat: Riwayat, toko: Toko, perangkat: dict, clock=time.monotonic,
                 kamera: tuple[str, str] = ("", "Browser")) -> None:
        """kamera = (kunci di Riwayat, nama). Kunci "" = kamera browser; penghubung CCTV memakai "cctv<id>". Riwayat boleh
        dipakai bersama oleh banyak sesi satu sekolah: tiap sesi hanya mengindeks kejadian kameranya sendiri."""
        self.engine, self.riwayat, self.toko, self.perangkat = engine, riwayat, toko, perangkat
        self.kamera = kamera
        self._clock = clock
        self._last = -1e9
        self._status: dict = {"ok": True, "bar": "kamera_terputus", "text": "Menunggu gambar", "fps": 0.0, "people": 0,
                              "slow": False, "alarm_seq": 0, "slow_text": ""}
        self._seq = 0
        self._diindeks: set[str] = set()
        self._alarm_sejak: float | None = None
        self._terlewat_t = -1e9
        self._otomatis_cache: tuple[float, bool] = (-1e9, False)
        self.jpeg_terakhir: bytes | None = None
        self.tampil_jpeg: bytes | None = None             # frame TERBARU yang masuk (dinilai atau tidak), untuk siaran ke halaman guru
        self.tampil_no = 0
        self.simpan_kerangka = False                      # CCTV: kerangka disimpan untuk digambar di kartu (tidak ikut disiarkan tiap status)
        self.bingkai_terakhir: tuple[bytes, list, list] | None = None      # (gambar, ukuran, orang) dari frame yang SAMA
        self._alarm_luar: queue.SimpleQueue = queue.SimpleQueue()            # alarm dari AI pendengar (utas lain), dibunyikan di proses()
        self._alarm_kerumunan = None                      # kejadian alarm yang dibunyikan AI karena kerumunan (layar dan WA memakai jenisnya)
        self.kenali_wajah = None                          # (daftar JPEG) -> nama yang dikenali; diisi pemroses bila pengenalan wajah aktif
        self._dikenali: tuple[object, list[str]] | None = None     # (alarm aktif, nama) untuk status layar dan WhatsApp
        self.pemicu_sensor = None                         # PemicuSensor (cloud/pemicu_sensor.py) bila kamera ini dikaitkan dengan sensor WiFi

    def tampilkan(self, jpeg: bytes) -> None:
        """Frame yang baru masuk, langsung bisa disiarkan ke penonton tanpa menunggu penilaian (dua hal yang terpisah)."""
        self.tampil_jpeg = jpeg
        self.tampil_no += 1

    def proses(self, jpeg: bytes, kerangka: bool = False) -> dict:
        """kerangka=True menyertakan titik tubuh tiap orang (untuk digambar di layar browser); penghubung CCTV tidak memerlukannya."""
        if not isinstance(jpeg, (bytes, bytearray)) or not jpeg or len(jpeg) > MAKS_JPEG_BYTE:
            return {"ok": False, "error": "Ukuran gambar tidak valid."}
        t = self._clock()
        hemat, alasan = self._mode(t)
        self._catat_mode(t, hemat, alasan)
        if t - self._last < (HEMAT_ANTAR_S if hemat else MIN_ANTAR_S):
            return {**self._status, "dilewati": True, "hemat": hemat}
        mulai_proses = time.perf_counter()
        frame = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        if frame is None or max(frame.shape[:2]) > MAKS_SISI_MASUK:
            return {"ok": False, "error": "Gambar tidak valid."}
        if frame.shape[1] > LEBAR_KERJA:
            frame = cv2.resize(frame, (LEBAR_KERJA, round(frame.shape[0] * LEBAR_KERJA / frame.shape[1])))
        self._last = t
        self.jpeg_terakhir = bytes(jpeg)                          # untuk gambar acuan saat guru menggambar zona (bukan siaran video)
        self._alarm_suara(t)                                      # alarm dari AI pendengar (utas suara) tampil di frame ini juga
        snap = self.engine.step(t, frame)
        self._ai_penentu(t)                                       # alarm dari AI tampil di layar mulai frame berikutnya
        self._status = {"ok": True, "bar": snap.bar, "text": snap.text, "fps": round(float(snap.fps), 1),
                        "people": int(snap.people), "slow": bool(snap.slow), "alarm_seq": int(snap.alarm_seq),
                        "slow_text": snap.slow_text, "hemat": hemat, "ms": round((time.perf_counter() - mulai_proses) * 1000)}
        if self._alarm_kerumunan is not None:
            if self.engine.alarm.active is not self._alarm_kerumunan:
                self._alarm_kerumunan = None                      # sudah diperiksa guru atau kembali normal
            elif snap.bar == "kekerasan":                         # frame tempat alarm dipasang masih menampilkan bilah sebelumnya
                self._status["text"], self._status["jenis_alarm"] = TEKS_KERUMUNAN, "kerumunan"
        if kerangka or self.simpan_kerangka:
            ukuran = [int(frame.shape[1]), int(frame.shape[0])]
            orang = [{"id": int(ov.track_id), "warna": ov.color, "label": ov.label,
                      "kp": np.round(np.asarray(ov.kp, dtype=float), 1).tolist(),
                      "conf": np.round(np.asarray(ov.conf, dtype=float), 2).tolist()}
                     for ov in snap.overlays]
            if kerangka:
                self._status["ukuran"], self._status["orang"] = ukuran, orang
            if self.simpan_kerangka:
                self.bingkai_terakhir = (bytes(jpeg), ukuran, orang)
        self._indeks_kejadian(t)
        self._status_dikenali()
        self._alarm_otomatis(t)
        return dict(self._status)

    def _mode(self, t: float) -> tuple[bool, str]:
        """(hemat?, alasan). Mode hemat (diatur admin per kamera): dinilai pelan hanya saat sensor terkait tenang dan tidak ada orang cukup lama."""
        orang = int(self._status.get("people") or 0)
        ps = self.pemicu_sensor
        if ps is None:
            return False, ("ada_orang" if orang > 0 else "tanpa_sensor")
        try:
            alarm = getattr(getattr(self.engine, "alarm", None), "active", None) is not None
            hemat, alasan = ps.mode(t, orang, alarm)
            return bool(hemat), alasan
        except Exception:
            return False, "sensor_tak_pasti"              # ragu: laju penuh

    def _hemat(self, t: float) -> bool:
        return self._mode(t)[0]

    def _catat_mode(self, t: float, hemat: bool, alasan: str, paksa_mati: bool = False) -> None:
        """Merekam perubahan mode (penuh/hemat) beserta alasannya ke basis data untuk analitik. Perubahan dijarangkan (paling cepat tiap 5 dtk)
        dan satu denyut tiap 5 menit menandai sesi masih hidup. Tidak pernah mengganggu penilaian bila gagal."""
        try:
            sekarang = (hemat, alasan)
            if paksa_mati:
                sekarang = (None, "sesi_selesai")
            terakhir = getattr(self, "_mode_terakhir", None)
            tulis_t = getattr(self, "_mode_tulis", None)
            berubah = sekarang != terakhir
            if tulis_t is not None and ((berubah and t - tulis_t < 5.0) or (not berubah and t - tulis_t < 300.0)) and not paksa_mati:
                return
            self.toko.catat_mode(self.perangkat["sekolah_id"], self.kamera[0], self.kamera[1],
                                 "mati" if sekarang[0] is None else ("hemat" if sekarang[0] else "penuh"), sekarang[1])
            self._mode_terakhir, self._mode_tulis = sekarang, t
        except Exception:                                  # noqa: BLE001 - rekaman aktivitas bukan alasan berhenti menilai
            pass

    def _ai_penentu(self, t: float) -> bool:
        """AI penentu (cloud/ai_penentu.py): beri tahu momen ini untuk kemungkinan dipindai, lalu bunyikan alarm yang diputuskan AI.
        Tidak pernah menghentikan penilaian bila gagal."""
        ai = getattr(self.engine, "ai", None)
        amati = getattr(ai, "amati", None)
        if amati is None:
            return False
        berbunyi = False
        try:
            amati(t, self.engine.kamera[0], self.engine.alarm.active is not None)
            for a in ai.ambil_alarm():
                kerumunan = a.get("jenis") == "kerumunan"
                bunyi = self.engine.tambah_alarm(t, "fall" if a.get("jenis") == "jatuh" else "violence", a,
                                                 "kerumunan" if kerumunan else None)
                if bunyi and kerumunan:
                    self._alarm_kerumunan = self.engine.alarm.active
                berbunyi |= bunyi
        except Exception:
            pass
        return berbunyi

    def _alarm_suara(self, t: float) -> bool:
        berbunyi = False
        while True:
            try:
                a = self._alarm_luar.get_nowait()
            except queue.Empty:
                return berbunyi
            try:
                berbunyi |= self.engine.tambah_alarm(t, "fall" if a.get("jenis") == "jatuh" else "violence", a)
            except Exception:
                pass

    # ---- untuk AI pendengar (cloud/ai_suara.py), dipanggil dari utas lain ------------------------------
    def gambar(self, t0: float, t1: float) -> list[bytes]:
        """Gambar kamera ini pada [t0, t1] (waktu mesin), kepala dipikselkan; frame yang tidak bisa dipastikan aman dilewati."""
        return siapkan_frame(self.riwayat.ambil_frame(self.kamera[0], t0, t1), t1 - 0.5, n=3)

    def alarm(self, info: dict) -> None:
        """AI pendengar mendengar minta tolong/jeritan dan MELIHAT kekerasan atau orang jatuh di kamera ini: alarm berbunyi di frame
        berikutnya, tercatat dengan sumber "ai" dan alasannya."""
        self._alarm_luar.put(dict(info))

    def _otomatis(self, t: float) -> bool:
        """Pilihan sekolah 'alarm kembali normal sendiri', dibaca ulang tiap beberapa detik (perubahan langsung berlaku)."""
        waktu, nilai = self._otomatis_cache
        if t - waktu >= CEK_PILIHAN_S:
            try:
                nilai = bool(self.toko.sekolah(self.perangkat["sekolah_id"])["alarm_otomatis"])
            except Exception:
                nilai = False                                  # ragu: alarm tetap ditahan
            self._otomatis_cache = (t, nilai)
        return nilai

    def _alarm_otomatis(self, t: float) -> None:
        """Pilihan 'otomatis': alarm yang sudah berbunyi 5 detik diperiksa otomatis dan layar kembali normal.
        Pilihan 'tahan' (bawaan): tidak melakukan apa pun, alarm menunggu guru."""
        if self._status["bar"] not in ("jatuh", "kekerasan"):
            self._alarm_sejak = None
            return
        if self._alarm_sejak is None:
            self._alarm_sejak = t
        elif t - self._alarm_sejak >= ALARM_OTOMATIS_S and self._otomatis(t):
            self._alarm_sejak = None
            try:
                self.engine.acknowledge()
            except Exception:
                pass

    def _kenali(self, rec: dict, t: float) -> None:
        """Wajah di sekitar kejadian kamera ini (beberapa frame terakhir; tanpa simpan klip: frame sekarang). Hanya saat kejadian,
        bukan tiap frame. Gagal: kejadian tetap tercatat tanpa nama."""
        if self.kenali_wajah is None or rec.get("jenis") not in JENIS_KENALI:
            return
        try:
            frames = [f[1] for f in self.riwayat.ambil_frame(self.kamera[0], t - SEBELUM_KENALI_S, t + 0.01) if f[1]]
            if not frames and self.jpeg_terakhir:
                frames = [self.jpeg_terakhir]
            nama = list(self.kenali_wajah(frames) or [])
        except Exception:
            return
        if nama:
            self.riwayat.set_dikenali(rec["id"], nama)
            self._dikenali = (self.engine.alarm.active, nama)

    def _status_dikenali(self) -> None:
        if self._dikenali is None:
            return
        if self.engine.alarm.active is not self._dikenali[0]:
            self._dikenali = None
        elif self._status.get("bar") in ("jatuh", "kekerasan"):
            self._status["dikenali"] = list(self._dikenali[1])

    def _indeks_kejadian(self, t: float | None = None) -> None:
        """Kejadian baru di Riwayat ditulis juga ke tabel kejadian cloud (satu kali per id)."""
        if self.riwayat.seq == self._seq:
            return
        self._seq = self.riwayat.seq
        for rec in reversed(self.riwayat.list(limit=30)):
            if rec["id"] in self._diindeks or (rec.get("kamera") or "") != self.kamera[0]:
                continue                                   # kejadian kamera lain di sekolah yang sama bukan urusan sesi ini
            self._diindeks.add(rec["id"])
            if t is not None:
                self._kenali(rec, t)
            try:
                self.toko.simpan_kejadian(self.perangkat, {"id": rec["id"], "waktu": rec["waktu"], "jenis": rec["jenis"],
                                                           "kamera_nama": self.kamera[1],
                                                           "sumber": str(rec.get("sumber", ""))[:80]})
            except CloudError:
                pass                               # kejadian yang tidak lolos validasi tidak boleh menghentikan penilaian

    def catat_kata(self, teks: str, note: str = "", jenis: str = "kata_kasar"):
        """Kata kasar atau suara darurat yang terdengar dari mikrofon kamera ini, pada waktu mesin sekarang (sama dengan waktu frame klip)."""
        return catat_kata_kasar(self.riwayat, self._clock(), self.kamera[0], self.kamera[1], teks, note, jenis)

    def simpan_terlewat(self) -> tuple[str, str]:
        """Guru melihat kejadian yang TIDAK dibunyikan alarm: ±30 detik terakhir kamera ini disimpan sebagai klip berlabel "terlewat"
        dan ditandai kejadian benar, sehingga langsung bisa dipakai melatih ulang (latih.dari_riwayat). (status, id kejadian).
        Status: ok | klip_mati | terlalu_sering | gagal."""
        t = self._clock()
        if not self.riwayat.wants_frames:
            return "klip_mati", ""
        if t - self._terlewat_t < JEDA_TERLEWAT_S:
            return "terlalu_sering", ""
        self._terlewat_t = t
        rec = self.riwayat.event(t, "terlewat", "none", [], "guru", kamera=self.kamera[0], kamera_nama=self.kamera[1],
                                 sebelum_s=SEBELUM_TERLEWAT_S, sesudah_s=SESUDAH_TERLEWAT_S)
        if rec is None:
            return "gagal", ""
        self.riwayat.set_tindak(rec.id, "benar", "Terlewat: ditandai guru, alarm tidak berbunyi")
        return "ok", rec.id

    def ack(self) -> bool:
        return bool(self.engine.acknowledge())

    def tutup(self) -> None:
        """Hanya menghentikan mesin. Riwayat milik sekolah dan dikelola pemanggil (dipakai bersama oleh banyak sesi)."""
        self._catat_mode(self._clock(), False, "", paksa_mati=True)
        ai = getattr(self.engine, "ai", None)
        if ai is not None:
            try:
                ai.tutup()                                 # pekerja AI sesi ini tidak boleh tertinggal
            except Exception:
                pass
        fn = getattr(self.engine, "stop", None)
        if callable(fn):
            try:
                fn()
            except Exception:
                pass
        pose = getattr(self.engine, "pose", None)
        if callable(getattr(pose, "tutup", None)):
            try:
                pose.tutup()                               # proses pekerja pose (SAHABAT_CLOUD_POSE_PROSES=1) berhenti bersama sesinya
            except Exception:
                pass

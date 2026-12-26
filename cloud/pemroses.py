"""WebSocket kamera: browser (/ws/kamera), penghubung CCTV (/ws/penghubung), dan halaman guru (/ws/pantau).

Aturan bersama:
- pesan pertama WAJIB JSON berisi token; token tidak pernah ada di alamat URL (yang bisa tercatat di log);
- halaman web (kamera dan pantau) harus punya Origin yang sama dengan Host (menolak situs lain yang mencoba memakai sesi Anda);
  penghubung bukan browser, jadi SEBALIKNYA: sambungan yang membawa Origin ditolak;
- kapasitas dibatasi (total dan per sekolah, dihitung per KAMERA) supaya VPS tidak kewalahan;
- sesi yang diam lebih dari IDLE_S ditutup; folder klip dipisah per sekolah dan retensinya mengikuti pengaturan sekolah;
- satu Riwayat per sekolah dipakai bersama semua kameranya (bukan satu per sesi).

Protokol penghubung: pesan pertama {"token", "kamera": [{"id": 0-63, "nama": "..."}]}; jawaban {"ok", "diterima", "ditolak"};
lalu tiap frame = 1 byte nomor kamera + JPEG, dan server membalas {"kamera": n, ...status} per frame (penghubung mengirim frame
berikutnya setelah balasan, jadi tidak membanjiri server).
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import secrets
import threading
import time
import traceback
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from sahabat import zone as zona_pantau
from sahabat.profil_kamera import LABEL as LABEL_POSISI, POSISI
from sahabat.types import SKELETON_EDGES

from .app import COOKIE_SESI
from .hub import Hub
from .lingkup import awali, urai
from .pemicu_sensor import PemicuSensor, StatusSensor, kunci_sah
from .rekam_suara import CincinSuara
from .sesi_kamera import FPS_CLOUD, SesiKamera, buat_riwayat, catat_kata_kasar
from .store import Toko

IDLE_S = 60.0
TOKEN_TUNGGU_S = 10.0
PERIKSA_SESI_S = 30.0
MAKS_KAMERA_PENGHUBUNG = 8
MAKS_SIARAN_SEKOLAH = 12            # tampilan CCTV serentak per sekolah (tiap tampilan = satu sambungan yang terus mengalir)
JEDA_SIARAN_S = 0.03
WEB_DIR = Path(__file__).resolve().parent / "web"
KODE_DAFTAR_SALAH = 4400
KODE_BELUM_MASUK = 4401
KODE_DITOLAK = 4403
KODE_DIGANTI = 4409
KODE_PENUH = 4429

CSP = ("default-src 'self'; connect-src 'self' ws: wss:; img-src 'self' data: blob:; media-src 'self' blob:; "
       "style-src 'self'; script-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")


class Kapasitas:
    """Batas jumlah sesi kamera yang berjalan bersamaan, total dan per sekolah (satu kamera = satu sesi)."""

    def __init__(self, maks_total: int = 3, maks_sekolah: int = 2) -> None:
        self.maks_total, self.maks_sekolah = maks_total, maks_sekolah
        self._per: dict[int, int] = {}
        self._lock = threading.Lock()

    def ambil(self, sekolah_id: int) -> bool:
        with self._lock:
            if sum(self._per.values()) >= self.maks_total or self._per.get(sekolah_id, 0) >= self.maks_sekolah:
                return False
            self._per[sekolah_id] = self._per.get(sekolah_id, 0) + 1
            return True

    def lepas(self, sekolah_id: int) -> None:
        with self._lock:
            sisa = self._per.get(sekolah_id, 0) - 1
            if sisa > 0:
                self._per[sekolah_id] = sisa
            else:
                self._per.pop(sekolah_id, None)

    def aktif(self) -> int:
        with self._lock:
            return sum(self._per.values())


class RegistriRiwayat:
    """Satu Riwayat per sekolah, dipakai bersama semua kamera sekolah itu dan ditutup saat kamera terakhirnya selesai.
    Pengaturan sekolah (simpan klip, penyamaran, retensi) dibaca saat Riwayat dibuka; perubahan berlaku pada sesi berikutnya
    setelah semua kamera sekolah itu berhenti."""

    def __init__(self, data_dir: Path, toko: Toko, buat: Callable = buat_riwayat) -> None:
        self.data_dir, self.toko, self._buat = Path(data_dir), toko, buat
        self._ada: dict[int, list] = {}                # sekolah_id -> [riwayat, jumlah pemakai]
        self._lock = threading.Lock()

    def ambil(self, sekolah_id: int):
        with self._lock:
            entri = self._ada.get(sekolah_id)
            if entri is None:
                riwayat = self._buat(self.data_dir / "klip" / str(sekolah_id), self.toko.sekolah(sekolah_id))
                riwayat.prune()
                entri = self._ada[sekolah_id] = [riwayat, 0]
            entri[1] += 1
            return entri[0]

    def lepas(self, sekolah_id: int) -> None:
        with self._lock:
            entri = self._ada.get(sekolah_id)
            if entri is None:
                return
            entri[1] -= 1
            if entri[1] <= 0:
                del self._ada[sekolah_id]
                close = getattr(entri[0], "close", None)
                if callable(close):
                    try:
                        close()
                    except Exception:
                        pass

    def jumlah(self) -> int:
        with self._lock:
            return len(self._ada)


FOLDER_MODEL: list[Path | None] = [None]       # folder model di volume data (belajar di latar); None = models/ bawaan image


def model_kamera(posisi: str):
    from sahabat.profil_kamera import model_untuk
    return model_untuk(posisi, FOLDER_MODEL[0]) if FOLDER_MODEL[0] is not None else model_untuk(posisi)


class CadanganPose:
    """Satu model pose yang sudah dimuat dan dipanaskan di latar, siap diambil sesi kamera berikutnya.

    Memuat YOLO dari nol butuh belasan detik di CPU (impor pustaka, lalu OpenVINO menyiapkan model pada gambar pertama); selama
    itu kamera di halaman belum dinilai. Tiap sesi tetap mendapat model SENDIRI (pelacak orangnya tidak tercampur); yang berubah
    hanya waktunya: dibuat sebelum dibutuhkan. Gagal di latar tidak menjatuhkan server; sesi lalu membuat sendiri seperti dulu."""

    def __init__(self, buat: Callable[[], object]) -> None:
        self._buat = buat
        self._cv = threading.Condition()
        self._siap: object | None = None
        self._jalan = False

    def isi(self) -> None:
        with self._cv:
            if self._jalan or self._siap is not None:
                return
            self._jalan = True
        threading.Thread(target=self._kerja, name="cadangan-pose", daemon=True).start()

    def _kerja(self) -> None:
        pose = None
        try:
            pose = self._buat()
        except Exception as exc:                                 # noqa: BLE001 - sesi berikutnya membuat sendiri dan melaporkan galatnya
            print(f"[kamera] model pose cadangan gagal disiapkan: {exc.__class__.__name__}: {exc}", flush=True)
        with self._cv:
            self._siap, self._jalan = pose, False
            self._cv.notify_all()

    def tunggu_siap(self, batas_s: float) -> bool:
        with self._cv:
            self._cv.wait_for(lambda: not self._jalan, batas_s)
            return self._siap is not None

    def ambil(self, tunggu_s: float = 120.0):
        """Model yang sudah siap (menunggu yang sedang disiapkan), atau dibuat saat itu juga. Lalu cadangan berikutnya disiapkan."""
        with self._cv:
            self._cv.wait_for(lambda: not self._jalan, tunggu_s)
            pose, self._siap = self._siap, None
        if pose is None:
            pose = self._buat()
        self.isi()
        return pose


def ukuran_pose(env=None) -> int:
    """Ukuran masukan model pose (SAHABAT_CLOUD_IMGSZ): 416 bawaan; 320 ±1,5x lebih cepat tetapi kurang teliti pada orang yang jauh; 480 sebaliknya."""
    try:
        n = int((env if env is not None else os.environ).get("SAHABAT_CLOUD_IMGSZ", "416"))
    except ValueError:
        return 416
    return n if n in (320, 416, 480) else 416


_PENGATUR_INTI: list = []                       # satu PengaturInti untuk seluruh server (dibuat saat pertama dipakai)


def pose_proses_aktif(env=None) -> bool:
    """SAHABAT_CLOUD_POSE_PROSES=1: tiap kamera memakai proses pekerja sendiri (lihat pose_proses.py). Bawaan mati sampai terukur di server."""
    return (os.environ if env is None else env).get("SAHABAT_CLOUD_POSE_PROSES", "") == "1"


def _pengatur_inti():
    """Pembagi inti untuk pekerja pose: sebanyak batas kamera + 1 (satu untuk model cadangan). Tanpa afinitas CPU (macOS) tidak ada pembagian."""
    if not _PENGATUR_INTI:
        from .pose_proses import PengaturInti
        try:
            inti = sorted(os.sched_getaffinity(0))
            maks = int(os.environ.get("SAHABAT_CLOUD_MAKS_KAMERA", "3"))
            _PENGATUR_INTI.append(PengaturInti(inti, maks + 1))
        except (AttributeError, ValueError):
            _PENGATUR_INTI.append(None)
    return _PENGATUR_INTI[0]


def pose_hangat():
    """YOLO pose yang sudah menilai satu gambar kosong (OpenVINO siap), dengan pelacak dikosongkan lagi."""
    import numpy as np
    from sahabat.pose import YoloPose
    if pose_proses_aktif():
        from .pose_proses import PoseProses
        pose = PoseProses(ukuran_pose(), _pengatur_inti())
    else:
        pose = YoloPose(ukuran_pose())
    pose.detect(np.zeros((360, 640, 3), dtype=np.uint8))
    pose.reset()
    return pose


CADANGAN_POSE = CadanganPose(pose_hangat)


def engine_nyata(riwayat, kamera: tuple[str, str] = ("", "")):
    """Mesin sungguhan. Model pose diambil dari cadangan yang sudah dipanaskan (lihat CadanganPose)."""
    from sahabat.config import Config
    from sahabat.engine import Engine
    from .sesi_kamera import config_laju
    models = model_kamera("dada")
    return Engine(config_laju(Config(), FPS_CLOUD), None, CADANGAN_POSE.ambil(), riwayat=riwayat, violence_model=models.violence, fall_model=models.fall,
                  kamera=kamera)


def _origin_sah(ws: WebSocket) -> bool:
    origin = ws.headers.get("origin")
    if origin is None:
        return False                                      # peramban selalu mengirim Origin pada WebSocket
    return urlsplit(origin).netloc.lower() == (ws.headers.get("host") or "").lower()


def _daftar_kamera_sah(nilai) -> list[tuple[int, str]] | None:
    """Daftar kamera dari penghubung: id 0-63 unik, nama teks pendek tanpa karakter kontrol, paling banyak 8."""
    if not isinstance(nilai, list) or not 1 <= len(nilai) <= MAKS_KAMERA_PENGHUBUNG:
        return None
    hasil, ids = [], set()
    for item in nilai:
        if not isinstance(item, dict):
            return None
        cid, nama = item.get("id"), item.get("nama")
        if isinstance(cid, bool) or not isinstance(cid, int) or not 0 <= cid <= 63 or cid in ids:
            return None
        if not isinstance(nama, str) or not 1 <= len(nama.strip()) <= 40 or any(ord(c) < 32 for c in nama):
            return None
        ids.add(cid)
        hasil.append((cid, nama.strip()))
    return hasil


_ALAT_ID = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
PESAN_TERLEWAT = {"ok": "Tersimpan: ±30 detik terakhir disimpan sebagai kejadian terlewat (cek di Riwayat).",
                  "klip_mati": "Belum bisa: nyalakan Simpan klip di Pengaturan (butuh persetujuan orang tua).",
                  "terlalu_sering": "Baru saja disimpan. Tunggu beberapa detik.", "tidak_ada": "Kamera itu sudah tidak tersambung.",
                  "gagal": "Belum tersimpan (penyimpanan penuh atau tidak bisa ditulis)."}
BIT_RUVIEW = 0x80                     # byte pertama pesan biner: 0x80|id sensor (0-3) = salinan datagram UDP papan RuView untuk server RuView
BIT_AUDIO = 0x40                      # byte pertama pesan biner: 0x40|id kamera = blok suara PCM; id saja = gambar JPEG


TINGKAT_SENSOR = ("belum_kalibrasi", "tenang", "ada_gerak", "tanpa_data")
MAKS_SENSOR_PENGHUBUNG = 4


def _daftar_sensor_sah(nilai) -> dict[int, str] | None:
    """Sensor WiFi yang didaftarkan penghubung: {id 0-3: nama}. Kosong/absen = {}; bentuk yang salah = None."""
    if nilai is None:
        return {}
    if not isinstance(nilai, list) or len(nilai) > MAKS_SENSOR_PENGHUBUNG:
        return None
    hasil: dict[int, str] = {}
    for item in nilai:
        if not isinstance(item, dict):
            return None
        sid, nama = item.get("id"), item.get("nama")
        if isinstance(sid, bool) or not isinstance(sid, int) or not 0 <= sid < MAKS_SENSOR_PENGHUBUNG or sid in hasil:
            return None
        if not isinstance(nama, str) or not 1 <= len(nama.strip()) <= 40 or any(ord(c) < 32 for c in nama):
            return None
        hasil[sid] = nama.strip()
    return hasil


def _rv_sah(rv) -> dict | None:
    """Deteksi bawaan firmware RuView yang dilaporkan penghubung: hanya bentuk dan rentang yang masuk akal; selain itu None (ringkasan sensor tetap diterima)."""
    if not isinstance(rv, dict):
        return None
    for k in ("hadir", "jatuh", "gerak"):
        if not isinstance(rv.get(k), bool):
            return None
    angka = {}
    for k, (rendah, tinggi) in {"orang": (0, 20), "napas": (0, 100), "detak": (0, 250), "energi": (0, 1e6), "skor_hadir": (0, 1e6), "rssi": (-127, 0)}.items():
        v = rv.get(k)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not v == v or abs(v) == float("inf"):
            return None
        angka[k] = max(rendah, min(tinggi, v))
    return {"hadir": rv["hadir"], "jatuh": rv["jatuh"], "gerak": rv["gerak"], "orang": int(angka["orang"]), "napas": round(float(angka["napas"]), 1),
            "detak": round(float(angka["detak"]), 1), "energi": round(float(angka["energi"]), 2), "skor_hadir": round(float(angka["skor_hadir"]), 2),
            "rssi": int(angka["rssi"])}


def _ringkas_sensor_sah(item, sah: dict[int, str]) -> tuple[int, dict] | None:
    """Satu ringkasan per detik dari penghubung; hanya sensor yang didaftarkan dan nilai yang masuk akal yang diterima."""
    if not isinstance(item, dict):
        return None
    sid = item.get("id")
    if isinstance(sid, bool) or sid not in sah or item.get("tingkat") not in TINGKAT_SENSOR:
        return None
    skor, paket, rssi = item.get("skor"), item.get("paket"), item.get("rssi")
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in (skor, paket, rssi)):
        return None
    if not all(v == v and abs(v) != float("inf") for v in (skor, paket, rssi)):
        return None
    return sid, {"tingkat": item["tingkat"], "skor": round(max(-99.0, min(99.0, float(skor))), 2),
                 "paket": int(max(0, min(10000, paket))), "rssi": int(max(-127, min(0, rssi))), "rv": _rv_sah(item.get("rv"))}


def pasang_kamera(app: FastAPI, toko: Toko, data_dir: Path, buat_engine: Callable = engine_nyata,
                  kapasitas: Kapasitas | None = None, hub: Hub | None = None) -> Kapasitas:
    kapasitas = kapasitas or Kapasitas()
    hub = hub or Hub()
    if hub.pada_alarm is None and getattr(app.state, "pemberi", None) is not None:
        hub.pada_alarm = app.state.pemberi.beritahu            # alarm -> WhatsApp (bila token Fonnte dan nomor sekolah diatur)
    registri = RegistriRiwayat(data_dir, toko)
    penghubung_aktif: dict[int, WebSocket] = {}
    penghubung_kirim: dict[int, Callable] = {}               # dev_id -> fungsi kirim (berkunci) milik sambungan penghubung itu
    perintah_menunggu: dict[int, tuple[int, asyncio.Future]] = {}    # dev_id -> (nomor perintah, jawaban); satu perintah sekaligus per penghubung
    nomor_perintah = [0]
    sesi_hub: dict[tuple[int, str], tuple[str, SesiKamera]] = {}     # (sekolah, kunci di Hub) -> (kunci pengaturan tetap, sesi berjalan)
    sesi_aktif: dict[tuple[int, str], SesiKamera] = {}        # (sekolah, kunci kamera di Riwayat) -> sesi yang sedang berjalan
    kata_terakhir: dict[tuple[int, str, str], float] = {}
    app.state.kamera_suara = lambda sekolah_id, kunci: sesi_aktif.get((sekolah_id, kunci))   # untuk AI pendengar: gambar + alarm
    app.state.sesi_aktif = sesi_aktif
    status_sensor = StatusSensor()                            # ringkasan sensor WiFi tiap detik, untuk pemicu kamera terkait
    app.state.status_sensor = status_sensor

    def pasang_pemicu(sesi: SesiKamera, sekolah_id: int, atur: dict) -> None:
        """Kaitan sensor WiFi kamera ini (dari pengaturan kamera): dipakai sesi (mode hemat) dan AI penentu (pindai karena gerak)."""
        sesi.pemicu_sensor = PemicuSensor(status_sensor, sekolah_id, atur["sensor"], atur["hemat"]) if atur.get("sensor") else None
        ai = getattr(sesi.engine, "ai", None)
        if ai is not None and hasattr(ai, "sensor"):
            ai.sensor = lambda sesi=sesi: sesi.pemicu_sensor

    def ganti_model_semua() -> int:
        """Model baru dipasang superadmin: semua kamera yang berjalan memakainya mulai penilaian berikutnya."""
        n = 0
        for sesi in list(sesi_aktif.values()):
            engine = getattr(sesi, "engine", None)
            if engine is not None and hasattr(engine, "ganti_model"):
                pasang_posisi(engine, getattr(engine, "posisi_cloud", "dada"))
                n += 1
        return n
    cincin = CincinSuara(toko)                                # suara beberapa detik terakhir di memori, hanya untuk sekolah yang menyalakan
    app.state.cincin_suara = cincin
    app.state.hub, app.state.registri = hub, registri

    @app.middleware("http")
    async def kebijakan_halaman(request, call_next):
        response = await call_next(request)
        if not request.url.path.startswith("/api/"):
            response.headers["Content-Security-Policy"] = CSP
            response.headers["Permissions-Policy"] = "camera=(self), microphone=(self), serial=(self), geolocation=()"
        return response

    @app.get("/", include_in_schema=False)
    async def halaman():
        return FileResponse(WEB_DIR / "index.html")

    @app.get("/pasang-papan", include_in_schema=False)
    async def halaman_pasang_papan():
        return FileResponse(WEB_DIR / "pasang-papan.html")

    if WEB_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")
    if (WEB_DIR / "bantuan").is_dir():                      # Pusat Bantuan: halaman publik tanpa login (html=True: /bantuan/ memuat index.html)
        app.mount("/bantuan", StaticFiles(directory=WEB_DIR / "bantuan", html=True), name="bantuan")

    async def terima_hello(ws: WebSocket) -> dict | None:
        try:
            awal = json.loads(await asyncio.wait_for(ws.receive_text(), TOKEN_TUNGGU_S))
        except (asyncio.TimeoutError, ValueError, RuntimeError, KeyError):
            return None
        return awal if isinstance(awal, dict) else None

    def terapkan_atur(engine, atur: dict) -> None:
        """Zona dan posisi kamera yang tersimpan (diatur admin). Mesin tiruan di tes yang tidak punya metodenya dilewati."""
        if atur.get("zona") and hasattr(engine, "set_zone"):
            try:
                engine.set_zone(atur["zona"])
            except ValueError:
                pass
        if atur.get("posisi", "dada") != "dada":
            pasang_posisi(engine, atur["posisi"])

    def pasang_posisi(engine, posisi: str) -> None:
        """Model untuk posisi kamera (sama dengan pilihan Posisi kamera di aplikasi lokal)."""
        if not hasattr(engine, "ganti_model"):
            return
        models = model_kamera(posisi)
        engine.ganti_model(models.violence, models.fall)
        engine.posisi_cloud = posisi
        if hasattr(engine, "atur_profil"):
            engine.atur_profil(models.confirm_window_s, posisi == "dekat")

    app.state.ganti_model_semua = ganti_model_semua

    async def buka_sesi(sekolah_id: int, perangkat: dict, kamera: tuple[str, str]) -> SesiKamera:
        """Riwayat bersama sekolah + mesin baru untuk kamera ini. Bila gagal, semuanya dikembalikan."""
        riwayat = registri.ambil(sekolah_id)
        try:
            engine = await run_in_threadpool(buat_engine, riwayat, kamera)
        except BaseException:
            registri.lepas(sekolah_id)
            raise
        ai = getattr(app.state, "ai_cloud", None)
        if ai is not None:
            engine.ai = ai.untuk(sekolah_id, riwayat)          # anotasi saja; aktif hanya bila admin sekolah menyalakannya
        sesi = SesiKamera(engine, riwayat, toko, perangkat, kamera=kamera)
        wajah = getattr(app.state, "wajah", None)
        if wajah is not None:
            sesi.kenali_wajah = lambda frames, sid=sekolah_id: wajah.kenali_kejadian(toko.lingkup(sid), frames)
        atur = toko.atur_kamera(sekolah_id, kamera[0] or "browser")
        await run_in_threadpool(terapkan_atur, engine, atur)
        pasang_pemicu(sesi, sekolah_id, atur)
        sesi_aktif[(sekolah_id, kamera[0])] = sesi
        return sesi

    def selesai_sesi(sekolah_id: int, sesi: SesiKamera) -> None:
        """Pembukuan yang TIDAK boleh terlewat: sengaja tanpa await. Tugas penanganan WebSocket bisa dibatalkan di tengah blok
        pembersihan (klien putus, server dimatikan); await di sini berarti kapasitas tidak pernah kembali sampai server hidup
        ulang. Penghentian mesin berjalan di thread sendiri supaya tidak menunggu."""
        kapasitas.lepas(sekolah_id)
        registri.lepas(sekolah_id)
        if sesi_aktif.get((sekolah_id, sesi.kamera[0])) is sesi:
            del sesi_aktif[(sekolah_id, sesi.kamera[0])]
        threading.Thread(target=sesi.tutup, name="tutup-sesi", daemon=True).start()

    def catat_kata(sekolah_id: int, kamera_kunci: str, nama: str, notice: str, note: str = "", jenis: str = "kata_kasar") -> None:
        """Kata kasar -> Riwayat (jalan di thread pool; tidak pernah melempar galat). Satu entri per kamera tiap 30 detik, supaya
        satu percakapan kasar tidak membanjiri Riwayat. Memakai sesi kamera yang sedang berjalan (klipnya ikut), atau Riwayat
        sekolah langsung (tanpa klip) bila mikrofon dipakai tanpa kamera."""
        try:
            sekarang = time.monotonic()
            kunci = (sekolah_id, kamera_kunci, jenis)
            if sekarang - kata_terakhir.get(kunci, -1e9) < 30.0:
                return
            kata_terakhir[kunci] = sekarang
            teks = notice.split(": ", 1)[-1][:80]
            sesi = sesi_aktif.get((sekolah_id, kamera_kunci))
            if sesi is not None:
                rec = sesi.catat_kata(teks, note, jenis)
                if rec is not None:                              # suara di sekitar kata ini, bila sekolah menyalakannya
                    cincin.simpan_di_sekitar(sekolah_id, kamera_kunci, sesi.riwayat, rec.id, sekarang)
                return
            riwayat = registri.ambil(sekolah_id)
            try:
                rec = catat_kata_kasar(riwayat, sekarang, kamera_kunci, nama, teks, note, jenis)
                if rec is not None:
                    cincin.simpan_di_sekitar(sekolah_id, kamera_kunci, riwayat, rec.id, sekarang)
            finally:
                registri.lepas(sekolah_id)
        except Exception as exc:
            print(f"[kata] gagal dicatat di Riwayat: {exc.__class__.__name__}", flush=True)

    app.state.catat_kata = catat_kata

    # ---------------------------------------------------------------- kamera dari browser
    @app.websocket("/ws/kamera")
    async def kamera(ws: WebSocket):
        if not _origin_sah(ws):
            await ws.close(code=KODE_DITOLAK)
            return
        await ws.accept()
        awal = await terima_hello(ws)
        pengguna = toko.pengguna_dari_token(awal.get("token") if awal else None)
        if pengguna is None:
            await ws.send_json({"ok": False, "error": "Belum masuk atau sesi sudah habis."})
            await ws.close(code=KODE_BELUM_MASUK)
            return
        sekolah_id = pengguna["sekolah_id"]
        if not kapasitas.ambil(sekolah_id):
            await ws.send_json({"ok": False, "error": "Server sedang penuh. Coba lagi beberapa menit lagi."})
            await ws.close(code=KODE_PENUH)
            return
        sesi, kunci = None, f"browser:{secrets.token_hex(3)}"
        # Kamera tambahan dari perangkat yang sama (kamera USB kedua, dst.) membawa id tetap dan namanya sendiri, supaya klip, zona, dan
        # posisinya tidak tercampur dengan kamera utama. Tanpa id: kamera utama browser seperti sebelumnya.
        alat_id, alat_nama = awal.get("id"), awal.get("nama")
        if isinstance(alat_id, str) and _ALAT_ID.match(alat_id):
            nama_kamera = alat_nama.strip() if isinstance(alat_nama, str) and 1 <= len(alat_nama.strip()) <= 40 \
                and not any(ord(c) < 32 for c in alat_nama) else "Kamera browser"
            identitas, atur_kunci = (f"web-{alat_id}", nama_kamera), f"web-{alat_id}"
        else:
            identitas, atur_kunci = ("", "Kamera browser"), "browser"
        try:
            pengaturan = toko.sekolah(sekolah_id)
            sesi = await buka_sesi(sekolah_id, toko.perangkat_browser(sekolah_id), identitas)
            sesi.simpan_kerangka = True                          # kerangka ikut tersimpan untuk kartu di halaman penonton lain
            hub.kamera_muncul(sekolah_id, kunci, identitas[1], "browser")
            sesi_hub[(sekolah_id, kunci)] = (atur_kunci, sesi)
            hub.daftar_ack(sekolah_id, kunci, lambda sesi=sesi: run_in_threadpool(sesi.ack))
            hub.daftar_terlewat(sekolah_id, kunci, lambda sesi=sesi: run_in_threadpool(sesi.simpan_terlewat))
            await ws.send_json({"ok": True, "sekolah": pengaturan["nama"], "klip": pengaturan["unggah_klip"],
                                "samarkan": pengaturan["samarkan_klip"], "tulang": [list(e) for e in SKELETON_EDGES],
                                "kunci": kunci, "fps": FPS_CLOUD})        # browser mengirim frame dengan laju ini
            print(f"[kamera] sesi browser dimulai: sekolah {sekolah_id}, aktif {kapasitas.aktif()}", flush=True)
            while True:
                pesan = await asyncio.wait_for(ws.receive(), IDLE_S)
                if pesan["type"] == "websocket.disconnect":
                    break
                if pesan.get("bytes") is not None:
                    sesi.tampilkan(pesan["bytes"])               # kamera browser juga bisa ditonton dari perangkat lain (akun atau grup yang sama)
                    status = await run_in_threadpool(sesi.proses, pesan["bytes"], True)       # True: sertakan kerangka
                    hub.status(sekolah_id, kunci, status)
                    await ws.send_json(status)
                elif pesan.get("text"):
                    try:
                        isi = json.loads(pesan["text"])
                    except ValueError:
                        continue
                    if isinstance(isi, dict) and isi.get("aksi") == "ack":
                        await ws.send_json({"ok": True, "ack": await run_in_threadpool(sesi.ack)})
        except asyncio.TimeoutError:
            pass                                          # sesi diam terlalu lama: ditutup
        except WebSocketDisconnect:
            pass                                          # klien menutup sambungan: wajar
        except Exception as exc:                          # mesin gagal: sesi ditutup, server tetap hidup, TAPI jangan diam
            print(f"[kamera] sesi sekolah {sekolah_id} gagal: {exc.__class__.__name__}: {exc}", flush=True)
            traceback.print_exc()
            try:
                await ws.send_json({"ok": False, "error": f"Mesin deteksi di server gagal ({exc.__class__.__name__}). "
                                                          "Lapor ke pengelola; lognya sudah tercatat."})
            except Exception:
                pass                                      # sambungan sudah putus
        finally:
            hub.kamera_hilang(sekolah_id, kunci)
            sesi_hub.pop((sekolah_id, kunci), None)
            if sesi is not None:
                selesai_sesi(sekolah_id, sesi)
                print(f"[kamera] sesi browser selesai: sekolah {sekolah_id}", flush=True)
            else:
                kapasitas.lepas(sekolah_id)
            try:
                await ws.close()
            except Exception:
                pass

    # ---------------------------------------------------------------- penghubung CCTV
    @app.websocket("/ws/penghubung")
    async def penghubung(ws: WebSocket):
        if ws.headers.get("origin") is not None:          # penghubung bukan browser: halaman web mana pun tidak boleh memakainya
            await ws.close(code=KODE_DITOLAK)
            return
        await ws.accept()
        awal = await terima_hello(ws)
        perangkat = toko.perangkat_dari_token(awal.get("token") if awal else None)
        if perangkat is None:
            await ws.send_json({"ok": False, "error": "Penghubung tidak dikenal atau sudah dicabut."})
            await ws.close(code=KODE_BELUM_MASUK)
            return
        sensor_sah = _daftar_sensor_sah(awal.get("sensor") if awal else None)
        daftar = _daftar_kamera_sah(awal.get("kamera"))
        if daftar is None and awal.get("kamera") == []:
            daftar = []                                    # penghubung tanpa kamera: hanya sensor WiFi, atau menunggu kamera ditambah dari halaman web
        if daftar is None or sensor_sah is None:
            await ws.send_json({"ok": False, "error": f"Daftar kamera tidak valid (1-{MAKS_KAMERA_PENGHUBUNG} kamera, id 0-63)."})
            await ws.close(code=KODE_DAFTAR_SALAH)
            return
        sekolah_id, dev_id = perangkat["sekolah_id"], perangkat["id"]
        lama = penghubung_aktif.get(dev_id)
        penghubung_aktif[dev_id] = ws
        if lama is not None:                              # sambungan lama yang menggantung (jaringan putus) digantikan
            try:
                await lama.close(code=KODE_DIGANTI)
            except Exception:
                pass
        sesi_per: dict[int, SesiKamera] = {}
        kunci_per: dict[int, str] = {}
        sensor_tampak: set[int] = set()                    # sensor yang sudah melapor: dibersihkan dari Hub saat sambungan berakhir
        audio_per: dict[int, object] = {}                 # kamera -> AudioKamera (hanya yang diminta penghubung dan diterima server)
        minta_audio = {k["id"] for k in awal["kamera"] if isinstance(k, dict) and k.get("audio") is True}
        relay = getattr(app.state, "ruview", None)
        ruview_ok = relay is not None and relay.boleh(sekolah_id) and bool(sensor_sah)        # hanya sekolah yang didaftarkan admin server, dan hanya penghubung bersensor
        minta_terima = awal.get("terima") is True          # penghubung baru: tiap frame dikonfirmasi SEKETIKA, terpisah dari hasil penilaian
        mulai_audio = getattr(app.state, "audio_cctv", None)
        antre: dict[int, asyncio.Queue] = {}
        tugas: list[asyncio.Task] = []
        kunci_kirim = asyncio.Lock()

        async def kirim(data: dict) -> None:
            async with kunci_kirim:
                await ws.send_json(data)

        penghubung_kirim[dev_id] = kirim

        async def kerja(cid: int) -> None:
            sesi, kunci = sesi_per[cid], kunci_per[cid]
            while True:
                jpeg = await antre[cid].get()
                try:
                    status = await run_in_threadpool(sesi.proses, jpeg)
                except Exception as exc:
                    print(f"[penghubung] kamera {cid} sekolah {sekolah_id} gagal: {exc.__class__.__name__}: {exc}", flush=True)
                    traceback.print_exc()
                    await kirim({"kamera": cid, "ok": False, "error": f"Mesin deteksi gagal ({exc.__class__.__name__})."})
                    return
                hub.status(sekolah_id, kunci, status)
                await kirim({"kamera": cid, **status})

        try:
            diterima, ditolak = [], []
            for cid, nama in daftar:
                if not kapasitas.ambil(sekolah_id):
                    ditolak.append({"id": cid, "alasan": "Server sedang penuh."})
                    continue
                try:
                    sesi_per[cid] = await buka_sesi(sekolah_id, perangkat, (f"cctv{dev_id}-{cid}", nama))   # unik per penghubung
                except Exception as exc:
                    kapasitas.lepas(sekolah_id)
                    print(f"[penghubung] kamera {cid} sekolah {sekolah_id} gagal dibuka: {exc.__class__.__name__}: {exc}", flush=True)
                    traceback.print_exc()
                    ditolak.append({"id": cid, "alasan": f"Mesin deteksi gagal dimuat ({exc.__class__.__name__})."})
                    continue
                except BaseException:                      # dibatalkan saat mesin dibangun: tempat yang diambil harus kembali
                    kapasitas.lepas(sekolah_id)
                    raise
                sesi_per[cid].simpan_kerangka = True               # kerangka frame terakhir disimpan untuk kartu CCTV di halaman
                kunci_per[cid] = f"cctv:{dev_id}:{cid}"
                antre[cid] = asyncio.Queue(maxsize=1)
                hub.kamera_muncul(sekolah_id, kunci_per[cid], nama, "cctv")
                sesi_hub[(sekolah_id, kunci_per[cid])] = (f"cctv{dev_id}-{cid}", sesi_per[cid])
                hub.daftar_ack(sekolah_id, kunci_per[cid], lambda sesi=sesi_per[cid]: run_in_threadpool(sesi.ack))
                hub.daftar_terlewat(sekolah_id, kunci_per[cid], lambda sesi=sesi_per[cid]: run_in_threadpool(sesi.simpan_terlewat))
                diterima.append(cid)
                if cid in minta_audio and mulai_audio is not None:
                    kunci_k, loop = kunci_per[cid], asyncio.get_running_loop()

                    def pada_kata(teks, note="", jenis="kata_kasar", k=kunci_k, n=nama, rk=f"cctv{dev_id}-{cid}"):
                        hub.kata(sekolah_id, k, n, teks, jenis)
                        loop.run_in_executor(None, catat_kata, sekolah_id, rk, n, teks, note, jenis)   # ke Riwayat, di luar event loop
                    h = mulai_audio(sekolah_id, nama, pada_kata, kunci_riwayat=f"cctv{dev_id}-{cid}")
                    if h is not None:
                        audio_per[cid] = h
            await kirim({"ok": bool(diterima) or not daftar, "diterima": diterima, "ditolak": ditolak, "audio": sorted(audio_per),
                         **({"terima": True} if minta_terima else {}), **({"ruview": True} if ruview_ok else {})})
            if not diterima and daftar:
                await ws.close(code=KODE_PENUH)
                return
            print(f"[penghubung] tersambung: sekolah {sekolah_id}, kamera {diterima}, sensor {sorted(sensor_sah)}, aktif {kapasitas.aktif()}", flush=True)
            tugas = [asyncio.create_task(kerja(cid)) for cid in diterima]
            while True:
                pesan = await asyncio.wait_for(ws.receive(), IDLE_S)
                if pesan["type"] == "websocket.disconnect":
                    break
                data = pesan.get("bytes")
                if data is not None and len(data) > 1 and data[0] & BIT_RUVIEW:
                    if ruview_ok and (data[0] & 0x3F) in sensor_sah:                      # hanya sensor yang didaftarkan penghubung ini
                        relay.teruskan(sekolah_id, dev_id, bytes(data[1:]))
                    continue
                if data is not None and len(data) > 1 and data[0] & BIT_AUDIO:
                    h = audio_per.get(data[0] & 0x3F)
                    if h is not None:
                        h.masuk(bytes(data[1:]))
                        cincin.masuk(sekolah_id, f"cctv{dev_id}-{data[0] & 0x3F}", bytes(data[1:]))
                elif data is not None and len(data) > 1:
                    q = antre.get(data[0])
                    if q is not None:
                        sesi_per[data[0]].tampilkan(bytes(data[1:]))
                        if q.full():
                            q.get_nowait()                # hanya frame terbaru yang berguna
                        q.put_nowait(bytes(data[1:]))
                        if minta_terima:                          # laju kirim penghubung tidak lagi terikat pada kecepatan YOLO di server
                            await kirim({"kamera": data[0], "terima": True})
                elif pesan.get("text"):
                    try:
                        isi = json.loads(pesan["text"])
                    except ValueError:
                        continue
                    if isinstance(isi, dict) and isinstance(isi.get("jawab"), int):
                        tunggu = perintah_menunggu.get(dev_id)
                        if tunggu is not None and tunggu[0] == isi["jawab"] and not tunggu[1].done():
                            tunggu[1].set_result({k: v for k, v in isi.items() if k != "jawab"})
                        continue
                    if isinstance(isi, dict) and isinstance(isi.get("sensor"), list):
                        for item in isi["sensor"][:MAKS_SENSOR_PENGHUBUNG]:
                            sah = _ringkas_sensor_sah(item, sensor_sah)
                            if sah is not None:
                                hub.sensor(sekolah_id, f"sensor:{dev_id}:{sah[0]}", sensor_sah[sah[0]], sah[1])
                                status_sensor.catat(sekolah_id, f"sensor:{dev_id}:{sah[0]}", sah[1])
                                sensor_tampak.add(sah[0])
                        continue
                    if isinstance(isi, dict) and isi.get("aksi") == "ack" and isi.get("kamera") in sesi_per:
                        await kirim({"kamera": isi["kamera"], "ok": True,
                                     "ack": await run_in_threadpool(sesi_per[isi["kamera"]].ack)})
        except asyncio.TimeoutError:
            pass
        except WebSocketDisconnect:
            pass
        except Exception as exc:
            print(f"[penghubung] sekolah {sekolah_id} gagal: {exc.__class__.__name__}: {exc}", flush=True)
            traceback.print_exc()
        finally:
            for t in tugas:                                # dibatalkan saja; selesai sendiri di putaran berikutnya
                t.cancel()
            for sid in sensor_tampak:
                hub.sensor_hilang(sekolah_id, f"sensor:{dev_id}:{sid}")
                status_sensor.hilang(sekolah_id, f"sensor:{dev_id}:{sid}")
            for h in audio_per.values():
                h.tutup()
            for cid, sesi in sesi_per.items():
                hub.kamera_hilang(sekolah_id, kunci_per[cid])
                sesi_hub.pop((sekolah_id, kunci_per[cid]), None)
                selesai_sesi(sekolah_id, sesi)
            if penghubung_aktif.get(dev_id) is ws:
                del penghubung_aktif[dev_id]
                penghubung_kirim.pop(dev_id, None)
                tunggu = perintah_menunggu.pop(dev_id, None)
                if tunggu is not None and not tunggu[1].done():
                    tunggu[1].set_result({"ok": False, "error": "Penyambung terputus."})
            if sesi_per:
                print(f"[penghubung] selesai: sekolah {sekolah_id}, kamera {list(sesi_per)}", flush=True)
            try:
                await ws.close()
            except Exception:
                pass

    # ---------------------------------------------------------------- perintah dari halaman guru ke penghubung
    AKSI_PERINTAH = ("daftar", "cari", "uji", "tambah", "hapus", "daftar_sensor", "cari_sensor", "tambah_sensor", "hapus_sensor", "info_jaringan", "kalibrasi_sensor")
    TUNGGU_PERINTAH_S = {"cari": 25.0, "uji": 30.0, "tambah": 40.0, "daftar": 10.0, "hapus": 10.0,
                         "daftar_sensor": 10.0, "cari_sensor": 20.0, "tambah_sensor": 15.0, "hapus_sensor": 10.0, "info_jaringan": 10.0, "kalibrasi_sensor": 170.0}

    def admin_dari(request: Request, ubah: bool = False) -> dict | None:
        """Pengguna dari token Bearer, atau dari cookie sesi (halaman yang dibuka di tab baru, mis. Pasang papan). Permintaan yang MENGUBAH atau memerintah dan
        memakai cookie wajib datang dari situs ini (Origin = Host), karena cookie ikut terkirim otomatis oleh situs lain."""
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            return toko.pengguna_dari_token(auth[7:].strip())
        if ubah:
            origin = request.headers.get("origin")
            if origin is None or urlsplit(origin).netloc.lower() != (request.headers.get("host") or "").lower():
                return None
        return toko.pengguna_dari_token(request.cookies.get(COOKIE_SESI, ""))

    @app.get("/api/penghubung")
    async def penghubung_daring(request: Request):
        p = admin_dari(request)
        if p is None:
            return JSONResponse({"ok": False, "error": "Belum masuk."}, status_code=401)
        from sahabat.merek import MEREK
        return {"ok": True, "daring": [x["id"] for x in toko.daftar_perangkat(p["sekolah_id"]) if x["id"] in penghubung_kirim and not x["dicabut"]],
                "merek": [{"id": k, "nama": v["nama"], "port": v["port"], "channel": v["channel"]} for k, v in MEREK.items()]}

    @app.post("/api/penghubung/{dev_id}/perintah")
    async def perintah_penghubung(dev_id: int, request: Request):
        """Hanya admin sekolah. Meneruskan satu perintah (pindai, tes, tambah, hapus kamera) ke penghubung di jaringan sekolah dan menunggu
        jawabannya. Isi perintah (termasuk kata sandi kamera) tidak disimpan dan tidak dicatat di server."""
        p = admin_dari(request, ubah=True)
        if p is None:
            return JSONResponse({"ok": False, "error": "Belum masuk."}, status_code=401)
        if p["peran"] != "admin":
            return JSONResponse({"ok": False, "error": "Hanya admin sekolah yang boleh mengatur kamera."}, status_code=403)
        if not any(x["id"] == dev_id and not x["dicabut"] for x in toko.daftar_perangkat(p["sekolah_id"])):
            return JSONResponse({"ok": False, "error": "Penyambung tidak ditemukan."}, status_code=404)
        try:
            isi = await request.json()
        except ValueError:
            isi = None
        if not isinstance(isi, dict) or isi.get("aksi") not in AKSI_PERINTAH or len(json.dumps(isi)) > 4000:
            return JSONResponse({"ok": False, "error": "Perintah tidak valid."}, status_code=400)
        kirim_ke = penghubung_kirim.get(dev_id)
        if kirim_ke is None:
            return JSONResponse({"ok": False, "error": "Penyambung belum tersambung. Nyalakan program Penyambung di komputer sekolah."}, status_code=409)
        if dev_id in perintah_menunggu:
            return JSONResponse({"ok": False, "error": "Masih ada pekerjaan lain yang berjalan. Tunggu sebentar."}, status_code=429)
        nomor_perintah[0] += 1
        rid = nomor_perintah[0]
        jawab = asyncio.get_running_loop().create_future()
        perintah_menunggu[dev_id] = (rid, jawab)
        try:
            await kirim_ke({"perintah": rid, **isi})
            hasil = await asyncio.wait_for(jawab, TUNGGU_PERINTAH_S[isi["aksi"]])
        except asyncio.TimeoutError:
            hasil = {"ok": False, "error": "Penyambung tidak menjawab. Coba lagi."}
        except Exception:
            hasil = {"ok": False, "error": "Perintah belum bisa dikirim ke Penyambung. Coba lagi."}
        finally:
            if perintah_menunggu.get(dev_id, (0,))[0] == rid:
                del perintah_menunggu[dev_id]
        return hasil

    # ---------------------------------------------------------------- pengaturan per kamera: zona pantau dan posisi kamera
    def kamera_dari(request: Request, kunci, perlu_admin: bool):
        """(pengguna, kunci pengaturan tetap, sesi) untuk kamera yang sedang berjalan di sekolah pengguna, atau JSONResponse galat."""
        p = admin_dari(request, ubah=perlu_admin)
        if p is None:
            return JSONResponse({"ok": False, "error": "Belum masuk."}, status_code=401)
        if perlu_admin and p["peran"] != "admin":
            return JSONResponse({"ok": False, "error": "Hanya admin sekolah yang boleh mengubah pengaturan kamera."}, status_code=403)
        tujuan = urai(toko.lingkup(p["sekolah_id"]), kunci)
        if tujuan is not None and perlu_admin and tujuan[0] != p["sekolah_id"]:
            return JSONResponse({"ok": False, "error": "Pengaturan kamera akun lain diubah oleh admin akun itu."}, status_code=403)
        ada = sesi_hub.get(tujuan) if tujuan is not None else None
        if ada is None:
            return JSONResponse({"ok": False, "error": "Kamera itu sedang tidak menyala."}, status_code=404)
        return {**p, "sekolah_id": tujuan[0]}, ada[0], ada[1]

    def bentuk_atur(atur: dict, sekolah_id: int) -> dict:
        aktif = {z["kunci"]: z for z in hub.snapshot_sensor(sekolah_id)}
        pilihan = [{"kunci": k, "nama": z["nama"], "tingkat": z.get("tingkat"), "aktif": True} for k, z in sorted(aktif.items())]
        pilihan += [{"kunci": k, "nama": "Sensor tidak tersambung", "tingkat": None, "aktif": False} for k in atur["sensor"] if k not in aktif]
        return {"ok": True, "zona": atur["zona"], "posisi": atur["posisi"], "sensor": atur["sensor"], "hemat": atur["hemat"],
                "pilihan_sensor": pilihan, "pilihan_posisi": [{"id": k, "label": LABEL_POSISI[k]} for k in POSISI]}

    @app.get("/api/kamera/pengaturan")
    async def kamera_atur_baca(request: Request, kunci: str = ""):
        h = kamera_dari(request, kunci, False)
        if isinstance(h, JSONResponse):
            return h
        p, atur_kunci, _ = h
        return bentuk_atur(toko.atur_kamera(p["sekolah_id"], atur_kunci), p["sekolah_id"])

    @app.post("/api/kamera/pengaturan")
    async def kamera_atur_simpan(request: Request):
        """Hanya admin. {kunci, titik?: [[x,y],...] | null, posisi?: dada|tinggi|dekat, sensor?: [kunci sensor], hemat?: bool}.
        Berlaku seketika pada kamera yang menyala dan diingat untuk sesi berikutnya kamera yang sama."""
        try:
            isi = await request.json()
        except ValueError:
            isi = None
        if not isinstance(isi, dict):
            return JSONResponse({"ok": False, "error": "Isian tidak valid."}, status_code=400)
        h = kamera_dari(request, isi.get("kunci"), True)
        if isinstance(h, JSONResponse):
            return h
        p, atur_kunci, sesi = h
        zona, posisi = ..., ...
        if "titik" in isi:
            try:
                z = zona_pantau.normalize(isi["titik"])
            except ValueError as exc:
                return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
            zona = [list(t) for t in z] if z else None
        if "posisi" in isi:
            if isi["posisi"] not in POSISI:
                return JSONResponse({"ok": False, "error": "Pilih posisi kamera dari daftar."}, status_code=400)
            posisi = isi["posisi"]
        sensor, hemat = ..., ...
        if "sensor" in isi:
            sensor = kunci_sah(isi["sensor"])
            if sensor is None:
                return JSONResponse({"ok": False, "error": "Pilih paling banyak 4 sensor dari daftar."}, status_code=400)
        if "hemat" in isi:
            if not isinstance(isi["hemat"], bool):
                return JSONResponse({"ok": False, "error": "Isian hemat tidak valid."}, status_code=400)
            hemat = isi["hemat"]
        if zona is ... and posisi is ... and sensor is ... and hemat is ...:
            return JSONResponse({"ok": False, "error": "Tidak ada yang diubah."}, status_code=400)
        atur = toko.simpan_atur_kamera(p["sekolah_id"], atur_kunci, zona=zona, posisi=posisi, sensor=sensor, hemat=hemat)
        if sensor is not ... or hemat is not ...:
            pasang_pemicu(sesi, p["sekolah_id"], atur)
        # berlaku seketika; di thread karena mengganti model bisa memuat berkas
        if zona is not ... and hasattr(sesi.engine, "set_zone"):
            await run_in_threadpool(sesi.engine.set_zone, atur["zona"])
        if posisi is not ...:
            await run_in_threadpool(pasang_posisi, sesi.engine, atur["posisi"])
        return bentuk_atur(atur, p["sekolah_id"])

    @app.get("/api/kamera/gambar")
    async def kamera_gambar(request: Request, kunci: str = ""):
        """Satu gambar terakhir dari kamera yang menyala, sebagai acuan menggambar zona (bukan siaran video)."""
        h = kamera_dari(request, kunci, False)
        if isinstance(h, JSONResponse):
            return h
        jpeg = h[2].jpeg_terakhir
        if not jpeg:
            return JSONResponse({"ok": False, "error": "Belum ada gambar dari kamera ini."}, status_code=404)
        return Response(jpeg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.get("/api/kamera/bingkai")
    async def kamera_bingkai(request: Request, kunci: str = ""):
        """Gambar terakhir dan kerangka dari frame yang SAMA (untuk kartu CCTV): {jpeg (base64), ukuran, orang, tulang}. Bukan siaran video."""
        h = kamera_dari(request, kunci, False)
        if isinstance(h, JSONResponse):
            return h
        bingkai = h[2].bingkai_terakhir
        if bingkai is None:
            return JSONResponse({"ok": False, "error": "Belum ada gambar dari kamera ini."}, status_code=404)
        jpeg, ukuran, orang = bingkai
        return JSONResponse({"ok": True, "jpeg": base64.b64encode(jpeg).decode("ascii"), "ukuran": ukuran, "orang": orang,
                             "tulang": [list(e) for e in SKELETON_EDGES]}, headers={"Cache-Control": "no-store"})

    kenali_terakhir: dict[int, float] = {}

    @app.post("/api/kamera/kenali")
    async def kamera_kenali(request: Request, kunci: str = ""):
        """{id}: guru mengeklik orang di kartu kamera -> nama dari wajahnya pada frame yang SAMA dengan kerangka yang tampil.
        Hanya untuk akun (dan grup) pemilik kamera; paling sering 2 kali per detik per pengguna. Gambar tidak disimpan."""
        h = kamera_dari(request, kunci, False)
        if isinstance(h, JSONResponse):
            return h
        wajah = getattr(app.state, "wajah", None)
        if wajah is None:
            return JSONResponse({"ok": False, "error": "Pengenalan wajah tidak aktif di server ini."}, status_code=404)
        sekarang = time.monotonic()
        if sekarang - kenali_terakhir.get(h[0]["id"], -1e9) < 0.5:
            return JSONResponse({"ok": False, "error": "Terlalu cepat. Coba lagi."}, status_code=429)
        kenali_terakhir[h[0]["id"]] = sekarang
        try:
            body = await request.json()
        except ValueError:
            body = {}
        oid = body.get("id") if isinstance(body, dict) else None
        bingkai = h[2].bingkai_terakhir
        if bingkai is None or not isinstance(oid, int):
            return JSONResponse({"ok": False, "error": "Orang itu tidak ditemukan di gambar."}, status_code=404)
        jpeg, _, orang = bingkai
        o = next((x for x in orang if x.get("id") == oid), None)
        if o is None:
            return JSONResponse({"ok": False, "error": "Orang itu sudah tidak terlihat. Klik lagi."}, status_code=404)
        hasil, alasan = await run_in_threadpool(wajah.kenali_orang, toko.lingkup(h[0]["sekolah_id"]), jpeg, o.get("kp"), o.get("conf"))
        if hasil is None or hasil.orang_id is None:
            return {"ok": True, "id": oid, "nama": None, "alasan": alasan}
        return {"ok": True, "id": oid, "nama": hasil.nama, "kelas": hasil.kelas, "label": hasil.label, "skor": hasil.skor}

    # ---------------------------------------------------------------- halaman guru (pantau)
    @app.websocket("/ws/pantau")
    async def pantau(ws: WebSocket):
        if not _origin_sah(ws):
            await ws.close(code=KODE_DITOLAK)
            return
        await ws.accept()
        awal = await terima_hello(ws)
        token = awal.get("token") if awal else None
        pengguna = toko.pengguna_dari_token(token)
        if pengguna is None:
            await ws.send_json({"tipe": "keluar", "error": "Belum masuk atau sesi sudah habis."})
            await ws.close(code=KODE_BELUM_MASUK)
            return
        sekolah_id = pengguna["sekolah_id"]
        lingkup = toko.lingkup(sekolah_id)                  # akun ini + anggota lain satu grup (diatur superadmin)
        nama_akun = {sid: toko.nama_akun(sid) for sid in lingkup}
        antrean: asyncio.Queue = asyncio.Queue(maxsize=400)
        sumber_hub = {sid: hub.daftar_penonton(sid) for sid in lingkup}

        def ubah(sid: int, pesan: dict) -> dict:
            """Kunci dan nama kamera milik anggota grup lain diberi awalan akunnya; milik sendiri tidak berubah."""
            if sid == sekolah_id:
                return pesan
            pesan = dict(pesan)
            if "kunci" in pesan:
                pesan["kunci"] = awali(sekolah_id, sid, pesan["kunci"])
            if pesan.get("nama"):
                pesan["nama"] = f"{nama_akun[sid]} · {pesan['nama']}"
            return pesan

        def daftar_gabungan() -> dict:
            kamera, sensor = [], []
            for sid in lingkup:
                kamera += [ubah(sid, k) for k in hub.snapshot(sid)]
                sensor += [ubah(sid, z) for z in hub.snapshot_sensor(sid)]
            hasil = {"tipe": "daftar", "kamera": kamera, "sensor": sensor}
            if len(lingkup) > 1:                                 # akun berdiri sendiri: bentuk pesan sama persis seperti sebelum ada grup
                hasil["grup"] = [{"id": sid, "nama": nama_akun[sid]} for sid in lingkup[1:]]
            return hasil

        def taruh(pesan: dict) -> None:
            if antrean.full():
                try:
                    antrean.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            antrean.put_nowait(pesan)

        async def penerus(sid: int, q: asyncio.Queue) -> None:
            while True:
                pesan = await q.get()
                taruh(daftar_gabungan() if pesan.get("tipe") == "daftar" else ubah(sid, pesan))

        async def penyiar() -> None:
            terakhir = time.monotonic()
            await ws.send_json(daftar_gabungan())
            while True:
                try:
                    pesan = await asyncio.wait_for(antrean.get(), PERIKSA_SESI_S)
                except asyncio.TimeoutError:
                    pesan = None
                if time.monotonic() - terakhir >= PERIKSA_SESI_S:       # sesi yang habis atau dicabut tidak boleh terus menonton
                    terakhir = time.monotonic()
                    if toko.pengguna_dari_token(token) is None:
                        await ws.send_json({"tipe": "keluar", "error": "Sesi sudah habis. Masuk lagi."})
                        return
                    if toko.lingkup(sekolah_id) != lingkup:             # grup diubah superadmin: tutup, halaman menyambung ulang
                        return
                if pesan is not None:
                    await ws.send_json(pesan)

        async def pembaca() -> None:
            while True:
                pesan = await ws.receive()
                if pesan["type"] == "websocket.disconnect":
                    return
                if not pesan.get("text"):
                    continue
                try:
                    isi = json.loads(pesan["text"])
                except ValueError:
                    continue
                if not isinstance(isi, dict) or isi.get("aksi") not in ("ack", "terlewat"):
                    continue
                kunci = isi.get("kunci")
                tujuan = urai(lingkup, kunci)
                if isi["aksi"] == "ack":
                    hasil = None if tujuan is None else await hub.ack(*tujuan)
                    taruh({"tipe": "ack", "kunci": kunci, "ok": hasil is not None, "ditutup": bool(hasil)})
                else:
                    hasil = None if tujuan is None else await hub.terlewat(*tujuan)
                    status = "tidak_ada" if hasil is None else hasil[0]
                    taruh({"tipe": "terlewat", "kunci": kunci, "status": status, "pesan": PESAN_TERLEWAT.get(status, "Belum tersimpan.")})

        tugas = [asyncio.create_task(penyiar()), asyncio.create_task(pembaca()),
                 *(asyncio.create_task(penerus(sid, q)) for sid, q in sumber_hub.items())]
        try:
            await asyncio.wait(tugas, return_when=asyncio.FIRST_COMPLETED)
        except Exception:
            pass
        finally:
            for t in tugas:
                t.cancel()
            for sid, q in sumber_hub.items():
                hub.lepas_penonton(sid, q)
            try:
                await ws.close()
            except Exception:
                pass

    # ---------------------------------------------------------------- siaran CCTV ke halaman guru (gerak mulus)
    siaran_aktif: dict[int, int] = {}

    @app.websocket("/ws/siaran")
    async def siaran(ws: WebSocket):
        """Siaran frame satu kamera CCTV: pesan teks {"ukuran", "orang"} bila kerangka berubah, pesan biner = JPEG tiap frame yang masuk.
        Gambar dan kerangka dipisah: gambar mengalir selaju kamera, kerangka mengikuti penilaian terakhir."""
        if not _origin_sah(ws):
            await ws.close(code=KODE_DITOLAK)
            return
        await ws.accept()
        awal = await terima_hello(ws)
        token = awal.get("token") if awal else None
        pengguna = toko.pengguna_dari_token(token)
        if pengguna is None:
            await ws.send_json({"ok": False, "error": "Belum masuk atau sesi sudah habis."})
            await ws.close(code=KODE_BELUM_MASUK)
            return
        milik_id = pengguna["sekolah_id"]
        tujuan = urai(toko.lingkup(milik_id), awal.get("kunci"))
        sekolah_id, kunci = tujuan if tujuan is not None else (milik_id, None)
        ada = sesi_hub.get((sekolah_id, kunci)) if isinstance(kunci, str) else None
        if ada is None or not hasattr(ada[1], "tampil_no"):
            await ws.send_json({"ok": False, "error": "Kamera itu sedang tidak menyala."})
            await ws.close()
            return
        if siaran_aktif.get(milik_id, 0) >= MAKS_SIARAN_SEKOLAH:
            await ws.send_json({"ok": False, "error": "Terlalu banyak tampilan CCTV terbuka. Tutup yang tidak dipakai."})
            await ws.close(code=KODE_PENUH)
            return
        siaran_aktif[milik_id] = siaran_aktif.get(milik_id, 0) + 1

        async def pembaca() -> None:                       # hanya untuk tahu kapan penonton pergi
            while True:
                if (await ws.receive())["type"] == "websocket.disconnect":
                    return

        async def pengirim() -> None:
            await ws.send_json({"ok": True, "tulang": [list(e) for e in SKELETON_EDGES]})
            no, bingkai, periksa = 0, None, time.monotonic()
            while True:
                sesi = (sesi_hub.get((sekolah_id, kunci)) or (None, None))[1]
                if sesi is None:
                    await ws.send_json({"akhir": True})
                    return
                if time.monotonic() - periksa >= PERIKSA_SESI_S:
                    periksa = time.monotonic()
                    if toko.pengguna_dari_token(token) is None:
                        await ws.send_json({"akhir": True, "error": "Sesi sudah habis. Masuk lagi."})
                        return
                if sesi.tampil_no != no and sesi.tampil_jpeg is not None:
                    no, jpeg = sesi.tampil_no, sesi.tampil_jpeg
                    b = sesi.bingkai_terakhir
                    if b is not None and b is not bingkai:
                        bingkai = b
                        await ws.send_json({"ukuran": b[1], "orang": b[2]})
                    await ws.send_bytes(jpeg)
                await asyncio.sleep(JEDA_SIARAN_S)

        tugas = [asyncio.create_task(pengirim()), asyncio.create_task(pembaca())]
        try:
            await asyncio.wait(tugas, return_when=asyncio.FIRST_COMPLETED)
        except Exception:
            pass
        finally:
            for t in tugas:
                t.cancel()
            siaran_aktif[milik_id] = max(0, siaran_aktif.get(milik_id, 1) - 1)
            try:
                await ws.close()
            except Exception:
                pass

    return kapasitas

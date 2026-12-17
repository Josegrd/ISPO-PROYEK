"""Pengenalan wajah (versi cloud): data wajah per akun, cek mutu foto, dan pencocokan. Berjalan di CPU server sendiri.

Mesin bawaan: YuNet (menemukan wajah) + SFace (128 angka ciri per wajah) dari OpenCV. Berkas modelnya di SAHABAT_WAJAH_DIR
(bawaan models/wajah); tanpa berkas itu fitur ini mati dengan rapi (`tersedia` False) dan bagian lain tetap jalan.

- Daftar: superadmin mengunggah 1 atau 3 foto per orang. Tiap foto dicek mutunya (satu wajah, cukup besar, tidak buram, tidak terlalu
  gelap/terang). Dari tiap foto dibuat juga variasi buatan (cermin, lebih terang, lebih gelap, buram, diperkecil seperti CCTV), supaya
  orang yang hanya punya 1 foto tetap bisa dikenali dari kamera yang jauh atau redup.
- Kenali: hanya saat guru mengeklik orang di video dan saat ada kejadian (bukan tiap frame). Nama hanya diberikan bila kemiripan
  >= AMBANG_KENAL DAN jauh lebih mirip daripada orang kedua (SELISIH_MIN); selain itu "tidak dikenal". Salah nama lebih buruk
  daripada tidak dikenal, karena nama dikirim lewat WhatsApp.
- Galeri tumbuh sendiri: kecocokan live yang sangat yakin (>= AMBANG_TUMBUH) menambah ciri orang itu, paling banyak MAKS_LIVE per orang
  dan paling sering sekali per JEDA_TUMBUH_S, supaya wajah dari sudut kamera sekolah ikut dikenal.
- Yang disimpan: foto daftar (berkas 0600, untuk dilihat superadmin dan dihitung ulang bila model berganti) dan ciri angka.
  Gambar dari kamera TIDAK disimpan di sini; hanya ciri angkanya bila galeri tumbuh.
"""
from __future__ import annotations

import os
import shutil
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import cv2
import numpy as np

from .store import CloudError, Toko

BERKAS_DETEKSI = "face_detection_yunet_2023mar.onnx"
BERKAS_CIRI = "face_recognition_sface_2021dec.onnx"
NAMA_MODEL = "sface-2021dec"

AMBANG_KENAL = 0.42             # kemiripan kosinus minimal untuk menyebut nama (SFace: 0,363 di data wajah rapi; kamera sekolah lebih buruk)
SELISIH_MIN = 0.05              # orang terbaik harus selisih sekian dari orang kedua
AMBANG_TUMBUH = 0.60
SELISIH_TUMBUH = 0.10
MAKS_LIVE = 10
JEDA_TUMBUH_S = 3600.0
MAKS_FOTO = 3
MAKS_ORANG = 3000               # per akun
MAKS_SISI_FOTO = 960            # foto daftar diperkecil sebelum disimpan
LEBAR_DAFTAR_MIN = 80           # lebar wajah minimal di foto daftar (piksel)
LEBAR_KENAL_MIN = 24            # wajah lebih kecil dari ini di kamera tidak dicoba dikenali
TAJAM_MIN = 25.0                # varians Laplacian wajah
TERANG_MIN, TERANG_MAKS = 45.0, 220.0
SKOR_WAJAH = 0.7                # keyakinan YuNet


@dataclass
class Wajah:
    kotak: tuple[float, float, float, float]     # x, y, lebar, tinggi
    baris: np.ndarray                             # baris mentah detektor (kotak, 5 titik, skor): dipakai untuk meluruskan
    skor: float


@dataclass
class Kenal:
    orang_id: int | None
    nama: str
    kelas: str
    skor: float
    kotak: tuple[float, float, float, float]

    @property
    def label(self) -> str:
        return f"{self.nama} ({self.kelas})" if self.kelas else self.nama


class Mesin(Protocol):
    tersedia: bool

    def deteksi(self, gambar: np.ndarray) -> list[Wajah]: ...

    def selaras(self, gambar: np.ndarray, wajah: Wajah) -> np.ndarray: ...

    def ciri(self, selaras: np.ndarray) -> np.ndarray: ...


class MesinOpenCV:
    """YuNet + SFace. Jaringan OpenCV tidak aman dipakai banyak utas sekaligus: dikunci."""

    def __init__(self, folder: Path | str) -> None:
        self.folder = Path(folder)
        self._lock = threading.Lock()
        self._det = self._rec = None

    @property
    def tersedia(self) -> bool:
        return all((self.folder / b).is_file() and (self.folder / b).stat().st_size > 0 for b in (BERKAS_DETEKSI, BERKAS_CIRI))

    def _siapkan(self) -> None:
        if self._det is None:
            self._det = cv2.FaceDetectorYN.create(str(self.folder / BERKAS_DETEKSI), "", (320, 320), SKOR_WAJAH, 0.3, 5000)
            self._rec = cv2.FaceRecognizerSF.create(str(self.folder / BERKAS_CIRI), "")

    def deteksi(self, gambar: np.ndarray) -> list[Wajah]:
        with self._lock:
            self._siapkan()
            self._det.setInputSize((int(gambar.shape[1]), int(gambar.shape[0])))
            _, baris = self._det.detect(gambar)
        if baris is None:
            return []
        return [Wajah((float(b[0]), float(b[1]), float(b[2]), float(b[3])), np.asarray(b, np.float32), float(b[-1])) for b in baris]

    def selaras(self, gambar: np.ndarray, wajah: Wajah) -> np.ndarray:
        with self._lock:
            self._siapkan()
            return self._rec.alignCrop(gambar, wajah.baris)

    def ciri(self, selaras: np.ndarray) -> np.ndarray:
        with self._lock:
            self._siapkan()
            v = self._rec.feature(selaras)
        return normal(v)


def normal(v) -> np.ndarray:
    v = np.asarray(v, np.float32).reshape(-1)
    n = float(np.linalg.norm(v))
    return v / n if n > 0 else v


def baca_gambar(data: bytes) -> np.ndarray | None:
    if not isinstance(data, (bytes, bytearray)) or not data:
        return None
    gambar = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if gambar is None:
        return None
    sisi = max(gambar.shape[:2])
    if sisi > MAKS_SISI_FOTO:
        s = MAKS_SISI_FOTO / sisi
        gambar = cv2.resize(gambar, (round(gambar.shape[1] * s), round(gambar.shape[0] * s)), interpolation=cv2.INTER_AREA)
    return gambar


def _potong(gambar: np.ndarray, kotak) -> np.ndarray:
    x, y, w, h = (int(round(v)) for v in kotak)
    x0, y0 = max(0, x), max(0, y)
    return gambar[y0:max(y0, y + h), x0:max(x0, x + w)]


def _berhimpit(a, b, longgar: float = 0.15) -> bool:
    """Dua kotak wajah saling menempel/menimpa (dengan kelonggaran sekian kali lebar kotak a). Pada foto samping penuh YuNet sering
    membaca pipi dan telinga sebagai dua wajah yang berhimpit; dua orang sungguhan di satu foto biasanya berjarak."""
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    m = longgar * aw
    return ax - m < bx + bw and bx < ax + aw + m and ay - m < by + bh and by < ay + ah + m


def cek_mutu(gambar: np.ndarray, wajah: list[Wajah]) -> tuple[Wajah | None, str]:
    """(wajah utama, "") bila foto layak didaftarkan; (None, alasan) bila tidak. Wajah lain yang jauh lebih kecil (orang di latar)
    diabaikan."""
    if not wajah:
        return None, "Wajah tidak ditemukan. Pakai foto wajah menghadap kamera."
    urut = sorted(wajah, key=lambda w: w.kotak[2], reverse=True)
    utama = urut[0]
    if len(urut) > 1 and urut[1].kotak[2] >= 0.5 * utama.kotak[2]:
        if _berhimpit(utama.kotak, urut[1].kotak):
            return None, ("Wajah terlalu menyamping (telinga ikut terbaca sebagai wajah). Pakai foto lurus atau agak serong "
                          "dengan kedua mata terlihat, satu orang saja.")
        return None, "Ada lebih dari satu wajah. Pakai foto satu orang saja."
    if utama.kotak[2] < LEBAR_DAFTAR_MIN:
        return None, "Wajah terlalu kecil. Pakai foto yang lebih dekat ke wajah."
    potong = _potong(gambar, utama.kotak)
    if potong.size == 0:
        return None, "Wajah terpotong di tepi foto."
    abu = cv2.cvtColor(potong, cv2.COLOR_BGR2GRAY)
    if float(cv2.Laplacian(abu, cv2.CV_64F).var()) < TAJAM_MIN:
        return None, "Foto buram. Ambil ulang dengan kamera diam."
    terang = float(abu.mean())
    if terang < TERANG_MIN:
        return None, "Foto terlalu gelap."
    if terang > TERANG_MAKS:
        return None, "Foto terlalu terang."
    return utama, ""


def _gamma(img: np.ndarray, g: float) -> np.ndarray:
    tabel = np.clip(((np.arange(256) / 255.0) ** g) * 255.0, 0, 255).astype(np.uint8)
    return cv2.LUT(img, tabel)


def variasi(selaras: np.ndarray) -> list[np.ndarray]:
    """Variasi buatan dari satu wajah yang sudah diluruskan: menyerupai keadaan kamera sekolah."""
    h, w = selaras.shape[:2]
    kecil = cv2.resize(cv2.resize(selaras, (max(8, w // 4), max(8, h // 4)), interpolation=cv2.INTER_AREA), (w, h),
                       interpolation=cv2.INTER_LINEAR)
    return [cv2.flip(selaras, 1), _gamma(selaras, 0.6), _gamma(selaras, 1.6), cv2.GaussianBlur(selaras, (5, 5), 0), kecil]


SKEMA_WAJAH = """
CREATE TABLE IF NOT EXISTS wajah_orang (id INTEGER PRIMARY KEY, sekolah_id INTEGER NOT NULL REFERENCES sekolah(id),
  nama TEXT NOT NULL, kelas TEXT NOT NULL DEFAULT '', foto INTEGER NOT NULL DEFAULT 0, dibuat REAL NOT NULL);
CREATE INDEX IF NOT EXISTS wajah_orang_sekolah ON wajah_orang (sekolah_id);
CREATE TABLE IF NOT EXISTS wajah_ciri (id INTEGER PRIMARY KEY, orang_id INTEGER NOT NULL REFERENCES wajah_orang(id),
  sumber TEXT NOT NULL, model TEXT NOT NULL, vektor BLOB NOT NULL, dibuat REAL NOT NULL);
CREATE INDEX IF NOT EXISTS wajah_ciri_orang ON wajah_ciri (orang_id);
"""


def _teks(nilai, nama: str, maks: int, wajib: bool) -> str:
    if nilai is None:
        nilai = ""
    if not isinstance(nilai, str):
        raise CloudError(f"{nama} harus berupa teks.")
    nilai = " ".join(nilai.split())
    if wajib and not nilai:
        raise CloudError(f"{nama} wajib diisi.")
    if len(nilai) > maks or any(c in nilai for c in "<>"):
        raise CloudError(f"{nama} paling banyak {maks} huruf, tanpa tanda < >.")
    return nilai


class LayananWajah:
    def __init__(self, toko: Toko, folder: Path | str, mesin: Mesin, clock=time.time) -> None:
        self.toko, self.folder, self.mesin, self._clock = toko, Path(folder), mesin, clock
        self._galeri: dict[int, list] = {}
        self._tumbuh: dict[int, float] = {}
        self._lock = threading.Lock()
        with toko._lock:
            toko._db.executescript(SKEMA_WAJAH)

    @property
    def tersedia(self) -> bool:
        try:
            return bool(self.mesin.tersedia)
        except Exception:
            return False

    # ---- data -----------------------------------------------------------------------------------

    def tambah_orang(self, sekolah_id: int, nama, kelas) -> dict:
        nama = _teks(nama, "Nama", 80, True)
        kelas = _teks(kelas, "Kelas", 30, False)
        if not self.toko.nama_akun(sekolah_id):
            raise CloudError("Akun tidak ditemukan.")
        with self.toko._lock:
            n = self.toko._db.execute("SELECT count(*) FROM wajah_orang WHERE sekolah_id = ?", (sekolah_id,)).fetchone()[0]
            if n >= MAKS_ORANG:
                raise CloudError(f"Paling banyak {MAKS_ORANG} orang per akun.")
            oid = self.toko._db.execute("INSERT INTO wajah_orang (sekolah_id, nama, kelas, dibuat) VALUES (?, ?, ?, ?)",
                                        (sekolah_id, nama, kelas, self._clock())).lastrowid
        return self.orang(oid)

    def orang(self, orang_id: int) -> dict | None:
        with self.toko._lock:
            r = self.toko._db.execute(
                "SELECT o.id, o.sekolah_id, o.nama, o.kelas, o.foto, o.dibuat, "
                "(SELECT count(*) FROM wajah_ciri c WHERE c.orang_id = o.id AND c.sumber = 'live') AS live "
                "FROM wajah_orang o WHERE o.id = ?", (int(orang_id),)).fetchone()
        return dict(r) if r else None

    def daftar(self, sekolah_id: int) -> list[dict]:
        with self.toko._lock:
            rows = self.toko._db.execute(
                "SELECT o.id, o.sekolah_id, o.nama, o.kelas, o.foto, o.dibuat, "
                "(SELECT count(*) FROM wajah_ciri c WHERE c.orang_id = o.id AND c.sumber = 'live') AS live "
                "FROM wajah_orang o WHERE o.sekolah_id = ? ORDER BY o.kelas, o.nama", (sekolah_id,)).fetchall()
        return [dict(r) for r in rows]

    def _folder_orang(self, o: dict) -> Path:
        return self.folder / str(int(o["sekolah_id"])) / str(int(o["id"]))

    def tambah_foto(self, orang_id: int, data: bytes) -> dict:
        """Satu foto daftar. CloudError berisi alasan bila foto tidak layak (foto tidak disimpan)."""
        if not self.tersedia:
            raise CloudError("Model wajah belum terpasang di server.")
        o = self.orang(orang_id)
        if o is None:
            raise CloudError("Orang tidak ditemukan.")
        if o["foto"] >= MAKS_FOTO:
            raise CloudError(f"Paling banyak {MAKS_FOTO} foto per orang. Hapus orangnya lalu daftar ulang untuk mengganti foto.")
        gambar = baca_gambar(data)
        if gambar is None:
            raise CloudError("Berkas bukan gambar JPEG/PNG yang sah.")
        utama, alasan = cek_mutu(gambar, self.mesin.deteksi(gambar))
        if utama is None:
            raise CloudError(alasan)
        selaras = self.mesin.selaras(gambar, utama)
        ciri = [("foto", self.mesin.ciri(selaras))] + [("variasi", self.mesin.ciri(v)) for v in variasi(selaras)]
        folder = self._folder_orang(o)
        folder.mkdir(parents=True, exist_ok=True)
        n = o["foto"] + 1
        ok, buf = cv2.imencode(".jpg", gambar, [cv2.IMWRITE_JPEG_QUALITY, 90])
        if not ok:
            raise CloudError("Foto gagal disimpan.")
        berkas = folder / f"{n}.jpg"
        fd = os.open(berkas, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(buf.tobytes())
        sekarang = self._clock()
        with self.toko._lock:
            self.toko._db.executemany("INSERT INTO wajah_ciri (orang_id, sumber, model, vektor, dibuat) VALUES (?, ?, ?, ?, ?)",
                                      [(o["id"], s, NAMA_MODEL, v.astype(np.float32).tobytes(), sekarang) for s, v in ciri])
            self.toko._db.execute("UPDATE wajah_orang SET foto = ? WHERE id = ?", (n, o["id"]))
        self._lupakan(o["sekolah_id"])
        return self.orang(o["id"])

    def foto(self, orang_id: int, n: int) -> bytes | None:
        o = self.orang(orang_id)
        if o is None or not 1 <= int(n) <= o["foto"]:
            return None
        try:
            return (self._folder_orang(o) / f"{int(n)}.jpg").read_bytes()
        except OSError:
            return None

    def hapus_orang(self, orang_id: int) -> bool:
        """Foto dan semua ciri orang ini dihapus permanen."""
        o = self.orang(orang_id)
        if o is None:
            return False
        with self.toko._lock:
            self.toko._db.execute("DELETE FROM wajah_ciri WHERE orang_id = ?", (o["id"],))
            self.toko._db.execute("DELETE FROM wajah_orang WHERE id = ?", (o["id"],))
        shutil.rmtree(self._folder_orang(o), ignore_errors=True)
        self._lupakan(o["sekolah_id"])
        return True

    # ---- galeri -----------------------------------------------------------------------------------

    def _lupakan(self, sekolah_id: int) -> None:
        with self._lock:
            self._galeri.pop(int(sekolah_id), None)

    def _galeri_akun(self, sekolah_id: int) -> list:
        """[(orang_id, nama, kelas, matriks n x 128)] untuk satu akun, disimpan di memori sampai datanya berubah."""
        with self._lock:
            ada = self._galeri.get(int(sekolah_id))
        if ada is not None:
            return ada
        with self.toko._lock:
            rows = self.toko._db.execute(
                "SELECT o.id, o.nama, o.kelas, c.vektor FROM wajah_orang o JOIN wajah_ciri c ON c.orang_id = o.id "
                "WHERE o.sekolah_id = ? AND c.model = ? ORDER BY o.id", (int(sekolah_id), NAMA_MODEL)).fetchall()
        per: dict[int, list] = {}
        for r in rows:
            per.setdefault(r["id"], [r["id"], r["nama"], r["kelas"], []])[3].append(np.frombuffer(r["vektor"], np.float32))
        galeri = [(oid, nama, kelas, np.vstack(v)) for oid, nama, kelas, v in per.values()]
        with self._lock:
            self._galeri[int(sekolah_id)] = galeri
        return galeri

    def cocokkan(self, lingkup: list[int], vektor: np.ndarray) -> tuple[tuple | None, float, float]:
        """(orang terbaik (id, nama, kelas, sekolah_id), skor terbaik, skor orang kedua)."""
        terbaik, s1, s2 = None, -1.0, -1.0
        for sid in lingkup:
            for oid, nama, kelas, m in self._galeri_akun(sid):
                s = float((m @ vektor).max())
                if s > s1:
                    terbaik, s1, s2 = (oid, nama, kelas, sid), s, s1
                elif s > s2:
                    s2 = s
        return terbaik, s1, s2

    def _kenali_wajah(self, lingkup: list[int], gambar: np.ndarray, w: Wajah, tumbuh: bool) -> Kenal:
        v = self.mesin.ciri(self.mesin.selaras(gambar, w))
        o, s1, s2 = self.cocokkan(lingkup, v)
        if o is None or s1 < AMBANG_KENAL or s1 - max(s2, 0.0) < SELISIH_MIN:
            return Kenal(None, "", "", round(max(s1, 0.0), 3), w.kotak)
        if tumbuh and s1 >= AMBANG_TUMBUH and s1 - max(s2, 0.0) >= SELISIH_TUMBUH:
            self._tambah_live(o[0], o[3], v)
        return Kenal(o[0], o[1], o[2], round(s1, 3), w.kotak)

    def _tambah_live(self, orang_id: int, sekolah_id: int, v: np.ndarray) -> None:
        sekarang = self._clock()
        if sekarang - self._tumbuh.get(orang_id, -1e12) < JEDA_TUMBUH_S:
            return
        self._tumbuh[orang_id] = sekarang
        with self.toko._lock:
            n = self.toko._db.execute("SELECT count(*) FROM wajah_ciri WHERE orang_id = ? AND sumber = 'live'", (orang_id,)).fetchone()[0]
            if n >= MAKS_LIVE:
                return
            self.toko._db.execute("INSERT INTO wajah_ciri (orang_id, sumber, model, vektor, dibuat) VALUES (?, 'live', ?, ?, ?)",
                                  (orang_id, NAMA_MODEL, v.astype(np.float32).tobytes(), sekarang))
        self._lupakan(sekolah_id)

    def ada_data(self, lingkup: list[int]) -> bool:
        return any(self._galeri_akun(sid) for sid in lingkup)

    # ---- kenali -----------------------------------------------------------------------------------

    def kenali_gambar(self, lingkup: list[int], gambar: np.ndarray, tumbuh: bool = True) -> list[Kenal]:
        """Semua wajah yang cukup besar di satu gambar (dikenal maupun tidak)."""
        if not self.tersedia or gambar is None or not self.ada_data(lingkup):
            return []
        return [self._kenali_wajah(lingkup, gambar, w, tumbuh) for w in self.mesin.deteksi(gambar) if w.kotak[2] >= LEBAR_KENAL_MIN]

    def kenali_orang(self, lingkup: list[int], jpeg: bytes, kp, conf) -> tuple[Kenal | None, str]:
        """Orang yang diklik guru: wajah di sekitar kepala kerangkanya. (hasil, "") atau (None, alasan untuk layar)."""
        if not self.tersedia:
            return None, "Model wajah belum terpasang di server."
        if not self.ada_data(lingkup):
            return None, "Belum ada data wajah untuk akun ini."
        gambar = baca_gambar(jpeg)
        if gambar is None:
            return None, "Gambar kamera tidak terbaca."
        try:
            k, c = np.asarray(kp, float).reshape(-1, 2), np.asarray(conf, float).reshape(-1)
        except (TypeError, ValueError):
            return None, "Kerangka orang itu tidak terbaca."
        kepala = k[:5][c[:5] >= 0.3] if len(k) >= 5 and len(c) >= 5 else np.empty((0, 2))
        if len(kepala) < 2:
            return None, "Kepalanya tidak terlihat (membelakangi atau tertutup)."
        badan = k[c >= 0.3]
        tinggi = float(badan[:, 1].max() - badan[:, 1].min()) if len(badan) >= 4 else 0.0
        pusat = kepala.mean(axis=0)
        sisi = max(48.0, 2.2 * float(np.ptp(kepala[:, 0])), 0.35 * tinggi)
        x0, y0 = int(max(0, pusat[0] - sisi)), int(max(0, pusat[1] - sisi))
        x1, y1 = int(min(gambar.shape[1], pusat[0] + sisi)), int(min(gambar.shape[0], pusat[1] + sisi))
        potong = gambar[y0:y1, x0:x1]
        if potong.size == 0:
            return None, "Kepalanya di luar gambar."
        skala = max(1.0, 160.0 / max(potong.shape[:2]))
        if skala > 1.0:
            potong = cv2.resize(potong, (round(potong.shape[1] * skala), round(potong.shape[0] * skala)), interpolation=cv2.INTER_CUBIC)
        wajah = self.mesin.deteksi(potong)
        if not wajah:
            return None, "Wajahnya tidak terlihat jelas (terlalu jauh, menunduk, atau membelakangi)."
        tengah = np.array([potong.shape[1] / 2, potong.shape[0] / 2])
        w = min(wajah, key=lambda w: float(np.hypot(w.kotak[0] + w.kotak[2] / 2 - tengah[0], w.kotak[1] + w.kotak[3] / 2 - tengah[1])))
        hasil = self._kenali_wajah(lingkup, potong, w, tumbuh=True)
        return hasil, ("" if hasil.orang_id is not None else "Tidak dikenal (belum terdaftar atau wajah kurang jelas).")

    def kenali_kejadian(self, lingkup: list[int], frames: list[bytes], maks_frame: int = 5) -> list[str]:
        """Nama orang yang terlihat di beberapa frame sekitar kejadian (urut dari yang paling yakin)."""
        if not self.tersedia or not frames or not self.ada_data(lingkup):
            return []
        langkah = max(1, len(frames) // maks_frame)
        terbaik: dict[int, tuple[float, str]] = {}
        for jpeg in frames[::-1][::langkah][:maks_frame]:
            for k in self.kenali_gambar(lingkup, baca_gambar(jpeg)):
                if k.orang_id is not None and k.skor > terbaik.get(k.orang_id, (-1.0, ""))[0]:
                    terbaik[k.orang_id] = (k.skor, k.label)
        return [label for _, label in sorted(terbaik.values(), reverse=True)]


def dari_env(toko: Toko, folder_data: Path | str, env=os.environ) -> LayananWajah:
    model = Path(env.get("SAHABAT_WAJAH_DIR") or Path(__file__).resolve().parent.parent / "models" / "wajah")
    return LayananWajah(toko, Path(folder_data) / "wajah", MesinOpenCV(model))

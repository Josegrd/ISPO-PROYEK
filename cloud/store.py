"""Lapisan data layanan cloud SAHABAT: sekolah, pengguna, pairing perangkat, dan kejadian (SQLite, tanpa HTTP).

Prinsip:
- Token (sesi pengguna dan perangkat) acak 256 bit; yang tersimpan hanya hash SHA-256-nya. Kata sandi memakai scrypt.
- Pairing seperti TV: PERANGKAT yang membuat kode (jadi tidak ada rahasia yang diketik di perangkat), guru yang sudah masuk
  memasukkan kode itu, lalu perangkat menukar kode + rahasia pribadinya dengan token sekali saja. Kode berlaku singkat.
- Tiap sekolah hanya melihat datanya sendiri: semua kueri memakai sekolah_id dari token, bukan dari isi permintaan.
- Kejadian bersifat idempoten per (perangkat, id_lokal), jadi pengirim ulang setelah koneksi putus tidak menggandakan.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from typing import Callable

SANDI_MIN = 10
SESI_S = 12 * 3600
PAIRING_S = 600
PAIRING_AKTIVASI_S = 24 * 3600          # aktivasi dari paket unduhan: berlaku sehari, sekali pakai (sempat dipasang pelan-pelan)
KODE_HURUF = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"      # tanpa 0/O/1/I supaya mudah dibaca dari layar
KODE_PANJANG = 8
JENIS = ("jatuh", "kekerasan", "kerumunan", "kata_kasar", "suara_darurat", "terlewat")
TANDA = ("", "benar", "keliru", "tindak")
PERAN = ("admin", "guru")
AI_MODE = ("penuh", "ragu", "catat")         # penuh: pemeriksa penentu + pindai; ragu: pemeriksa hanya memeriksa alarm model kita; catat: pemeriksa hanya mencatat
AI_LABEL = ("kekerasan", "jatuh", "bukan", "tidak_yakin", "galat", "kerumunan",
            "kata_kasar", "ejekan", "ancaman", "pengucilan", "minta_tolong", "teriak", "tangis")      # baris kedua: pemeriksa pendengar
_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,}$")

SKEMA = """
CREATE TABLE IF NOT EXISTS sekolah (id INTEGER PRIMARY KEY, nama TEXT NOT NULL, dibuat REAL NOT NULL,
  unggah_klip INTEGER NOT NULL DEFAULT 0, samarkan_klip INTEGER NOT NULL DEFAULT 0, retensi_hari INTEGER NOT NULL DEFAULT 30);
CREATE TABLE IF NOT EXISTS pengguna (id INTEGER PRIMARY KEY, sekolah_id INTEGER NOT NULL REFERENCES sekolah(id),
  email TEXT NOT NULL UNIQUE, sandi TEXT NOT NULL, peran TEXT NOT NULL, dibuat REAL NOT NULL);
CREATE TABLE IF NOT EXISTS sesi (token_hash TEXT PRIMARY KEY, pengguna_id INTEGER NOT NULL REFERENCES pengguna(id),
  kedaluwarsa REAL NOT NULL);
CREATE TABLE IF NOT EXISTS pairing (kode_hash TEXT PRIMARY KEY, rahasia_hash TEXT NOT NULL, kedaluwarsa REAL NOT NULL,
  sekolah_id INTEGER, nama_perangkat TEXT NOT NULL DEFAULT '', selesai INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS perangkat (id INTEGER PRIMARY KEY, sekolah_id INTEGER NOT NULL REFERENCES sekolah(id),
  nama TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE, dibuat REAL NOT NULL, terakhir REAL, dicabut INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS kejadian (id INTEGER PRIMARY KEY, sekolah_id INTEGER NOT NULL REFERENCES sekolah(id),
  perangkat_id INTEGER NOT NULL REFERENCES perangkat(id), id_lokal TEXT NOT NULL, waktu REAL NOT NULL, jenis TEXT NOT NULL,
  kamera_nama TEXT NOT NULL DEFAULT '', sumber TEXT NOT NULL DEFAULT '', skor REAL, tanda TEXT NOT NULL DEFAULT '',
  catatan TEXT NOT NULL DEFAULT '', ai TEXT, klip TEXT, klip_byte INTEGER, diterima REAL NOT NULL,
  UNIQUE (perangkat_id, id_lokal));
CREATE INDEX IF NOT EXISTS kejadian_sekolah_waktu ON kejadian (sekolah_id, waktu DESC);
CREATE TABLE IF NOT EXISTS grup (id INTEGER PRIMARY KEY, nama TEXT NOT NULL UNIQUE, dibuat REAL NOT NULL);
CREATE TABLE IF NOT EXISTS penilaian_ai (id INTEGER PRIMARY KEY, sekolah_id INTEGER NOT NULL REFERENCES sekolah(id),
  kamera TEXT NOT NULL DEFAULT '', waktu REAL NOT NULL, pemicu TEXT NOT NULL, kita TEXT NOT NULL, prob_kita REAL, ai TEXT NOT NULL,
  keyakinan REAL, penyedia TEXT NOT NULL DEFAULT '', model TEXT NOT NULL DEFAULT '', tingkat INTEGER NOT NULL DEFAULT 1,
  detik REAL, token_masuk INTEGER NOT NULL DEFAULT 0, token_keluar INTEGER NOT NULL DEFAULT 0, berkas TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS penilaian_ai_waktu ON penilaian_ai (waktu, sekolah_id);
CREATE TABLE IF NOT EXISTS kamera_atur (sekolah_id INTEGER NOT NULL REFERENCES sekolah(id), kunci TEXT NOT NULL,
  zona TEXT, posisi TEXT NOT NULL DEFAULT 'dada', sensor TEXT NOT NULL DEFAULT '[]', hemat INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (sekolah_id, kunci));
CREATE TABLE IF NOT EXISTS log_aktivitas (id INTEGER PRIMARY KEY, waktu REAL NOT NULL, pengguna_id INTEGER, sekolah_id INTEGER,
  email TEXT NOT NULL DEFAULT '', aksi TEXT NOT NULL, rincian TEXT NOT NULL DEFAULT '', ip TEXT NOT NULL DEFAULT '', agen TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS log_aktivitas_waktu ON log_aktivitas (waktu DESC);
CREATE TABLE IF NOT EXISTS mode_kamera (id INTEGER PRIMARY KEY, sekolah_id INTEGER NOT NULL, kamera TEXT NOT NULL, nama TEXT NOT NULL DEFAULT '',
  waktu REAL NOT NULL, mode TEXT NOT NULL, alasan TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS mode_kamera_waktu ON mode_kamera (waktu);
"""


class CloudError(ValueError):
    """Alasan yang boleh ditampilkan ke pemanggil (tanpa rahasia)."""


def _sha(teks: str) -> str:
    return hashlib.sha256(teks.encode("utf-8")).hexdigest()


def hash_sandi(sandi: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(sandi.encode("utf-8"), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${digest.hex()}"


def cek_sandi(sandi: str, tersimpan: str) -> bool:
    try:
        _, salt, digest = tersimpan.split("$")
        got = hashlib.scrypt(sandi.encode("utf-8"), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1, dklen=32)
        return hmac.compare_digest(got.hex(), digest)
    except (ValueError, TypeError):
        return False


def _bersih_teks(nilai, nama: str, batas: int, wajib: bool = False) -> str:
    if nilai is None:
        nilai = ""
    if not isinstance(nilai, str) or len(nilai) > batas or any(ord(c) < 32 for c in nilai):
        raise CloudError(f"{nama} tidak valid.")
    nilai = nilai.strip()
    if wajib and not nilai:
        raise CloudError(f"{nama} wajib diisi.")
    return nilai


MAKS_NOMOR_WA = 5


def normalkan_nomor(teks) -> str | None:
    """'0812-3456-7890', '+62 812 3456 7890', '812...' -> '6281234567890'. None bila bukan nomor ponsel Indonesia yang masuk akal."""
    if not isinstance(teks, str):
        return None
    angka = "".join(c for c in teks if c.isdigit())
    if len(teks.strip()) > 20 or any(not (c.isdigit() or c in " -+().") for c in teks):
        return None
    if angka.startswith("62"):
        pass
    elif angka.startswith("0"):
        angka = "62" + angka[1:]
    elif angka.startswith("8"):
        angka = "62" + angka
    else:
        return None
    return angka if angka.startswith("628") and 11 <= len(angka) <= 15 else None


def normalkan_nomor_dunia(teks) -> str | None:
    """Nomor Indonesia (seperti normalkan_nomor) ATAU nomor negara lain yang diawali "+" dan kode negara (E.164, 8-15 angka), mis.
    "+66 81 234 5678" -> "66812345678", "+86 138 0013 8000" -> "8613800138000". Tanpa "+", hanya nomor Indonesia yang diterima."""
    if not isinstance(teks, str):
        return None
    pakai_plus = teks.strip().startswith("+")
    if not pakai_plus or "".join(c for c in teks if c.isdigit()).startswith("62"):
        return normalkan_nomor(teks)              # tanpa "+" atau kode negara +62: aturan nomor Indonesia (awalan 0 dan 8 dilengkapi 62)
    if len(teks.strip()) > 22:
        return None
    if any(not (c.isdigit() or c in " -+().") for c in teks):
        return None
    angka = "".join(c for c in teks if c.isdigit())
    return angka if 8 <= len(angka) <= 15 and not angka.startswith("0") else None


BAHASA_SEKOLAH = ("id", "en", "zh", "th")
ZONA_BAWAAN = "Asia/Jakarta"


def zona_sah(nama) -> bool:
    if not isinstance(nama, str) or not 1 <= len(nama) <= 64 or not all(c.isalnum() or c in "/_+-" for c in nama):
        return False
    try:
        from zoneinfo import ZoneInfo
        ZoneInfo(nama)
        return True
    except Exception:                                   # noqa: BLE001 - zona tak dikenal atau basis data zona tidak ada
        return False


class Toko:
    def __init__(self, path: Path | str, clock: Callable[[], float] = time.time) -> None:
        self._db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA foreign_keys = ON")
        self._lock = threading.RLock()
        self._now = clock
        with self._lock:
            self._db.executescript(SKEMA)
            kolom = {r["name"] for r in self._db.execute("PRAGMA table_info(sekolah)")}
            self._db.execute("UPDATE sekolah SET samarkan_klip = 0 WHERE samarkan_klip != 0")   # klip = barang bukti: tidak pernah disamarkan
            if "alarm_otomatis" not in kolom:                # alarm: ditahan sampai diperiksa (0) atau kembali normal sendiri (1)
                self._db.execute("ALTER TABLE sekolah ADD COLUMN alarm_otomatis INTEGER NOT NULL DEFAULT 0")
            if "rekam_suara" not in kolom:                   # suara di sekitar kata kasar: mati sampai admin menyalakannya
                self._db.execute("ALTER TABLE sekolah ADD COLUMN rekam_suara INTEGER NOT NULL DEFAULT 0")
            if "ai_aktif" not in kolom:                      # pemeriksa kedua: mati sampai admin menyalakannya
                self._db.execute("ALTER TABLE sekolah ADD COLUMN ai_aktif INTEGER NOT NULL DEFAULT 0")
            if "ai_mode" not in kolom:                       # cara pemeriksa dipakai (diatur superadmin); bawaan: pemeriksa penentu
                self._db.execute("ALTER TABLE sekolah ADD COLUMN ai_mode TEXT NOT NULL DEFAULT 'penuh'")
            if "grup_id" not in kolom:                       # gabungan beberapa akun (diatur superadmin); NULL = berdiri sendiri
                self._db.execute("ALTER TABLE sekolah ADD COLUMN grup_id INTEGER REFERENCES grup(id)")
            if "super" not in {r["name"] for r in self._db.execute("PRAGMA table_info(pengguna)")}:
                self._db.execute("ALTER TABLE pengguna ADD COLUMN super INTEGER NOT NULL DEFAULT 0")
            kolom_p = {r["name"] for r in self._db.execute("PRAGMA table_info(pengguna)")}
            for nama_k, ddl in (("nama", "TEXT NOT NULL DEFAULT ''"), ("aktif", "INTEGER NOT NULL DEFAULT 1"),
                                ("login_terakhir", "REAL"), ("jumlah_masuk", "INTEGER NOT NULL DEFAULT 0")):
                if nama_k not in kolom_p:                    # nama tampilan, nonaktifkan, dan jejak masuk (log aktivitas superadmin)
                    self._db.execute(f"ALTER TABLE pengguna ADD COLUMN {nama_k} {ddl}")
            if "aktif" not in kolom:                         # akun sekolah dinonaktifkan superadmin: tidak bisa masuk
                self._db.execute("ALTER TABLE sekolah ADD COLUMN aktif INTEGER NOT NULL DEFAULT 1")
            kolom_s = {r["name"] for r in self._db.execute("PRAGMA table_info(sesi)")}
            for nama_k, ddl in (("terakhir", "REAL"), ("ip", "TEXT NOT NULL DEFAULT ''"), ("agen", "TEXT NOT NULL DEFAULT ''")):
                if nama_k not in kolom_s:                    # untuk "sedang aktif" di analitik
                    self._db.execute(f"ALTER TABLE sesi ADD COLUMN {nama_k} {ddl}")
            if "bahasa" not in kolom:                        # bahasa sekolah: pesan WhatsApp, pengenal ucapan, dan daftar kata kasar
                self._db.execute("ALTER TABLE sekolah ADD COLUMN bahasa TEXT NOT NULL DEFAULT 'id'")
            if "zona_waktu" not in kolom:                    # zona waktu sekolah: jam di pesan WhatsApp
                self._db.execute("ALTER TABLE sekolah ADD COLUMN zona_waktu TEXT NOT NULL DEFAULT 'Asia/Jakarta'")
            if "wa_nomor" not in kolom:                      # basis data dari versi sebelum notifikasi WhatsApp
                self._db.execute("ALTER TABLE sekolah ADD COLUMN wa_nomor TEXT NOT NULL DEFAULT ''")
                self._db.execute("ALTER TABLE sekolah ADD COLUMN wa_aktif INTEGER NOT NULL DEFAULT 1")
            if "sensor" not in {r["name"] for r in self._db.execute("PRAGMA table_info(kamera_atur)")}:   # kaitan sensor WiFi (ESP32)
                self._db.execute("ALTER TABLE kamera_atur ADD COLUMN sensor TEXT NOT NULL DEFAULT '[]'")
                self._db.execute("ALTER TABLE kamera_atur ADD COLUMN hemat INTEGER NOT NULL DEFAULT 0")

        from .aktivitas import Aktivitas
        from .kelola import Kelola
        self.aktivitas = Aktivitas(self)                     # log aktivitas dan analitik superadmin
        self.kelola = Kelola(self)                           # pengelolaan pengguna dan akun sekolah

    def catat_mode(self, sekolah_id: int, kamera: str, nama: str, mode: str, alasan: str) -> None:
        """Rekaman mode kamera: penuh | hemat | mati, beserta alasannya. Disimpan 30 hari."""
        if mode not in ("penuh", "hemat", "mati"):
            return
        with self._lock:
            self._db.execute("INSERT INTO mode_kamera (sekolah_id, kamera, nama, waktu, mode, alasan) VALUES (?,?,?,?,?,?)",
                             (sekolah_id, str(kamera)[:80], str(nama)[:80], self._now(), mode, str(alasan)[:40]))
            self._tulis_mode = getattr(self, "_tulis_mode", 0) + 1
            if self._tulis_mode % 500 == 0:
                self._db.execute("DELETE FROM mode_kamera WHERE waktu < ?", (self._now() - 30 * 86400,))

    def tutup(self) -> None:
        self._db.close()

    # ---- akun ----
    def daftar_sekolah(self, nama_sekolah, email, sandi) -> dict:
        """Sekolah baru beserta admin pertamanya."""
        nama = _bersih_teks(nama_sekolah, "Nama sekolah", 80, wajib=True)
        email = _bersih_teks(email, "Email", 254, wajib=True).lower()
        if not _EMAIL.match(email):
            raise CloudError("Email tidak valid.")
        if not isinstance(sandi, str) or len(sandi) < SANDI_MIN or len(sandi) > 200:
            raise CloudError(f"Kata sandi minimal {SANDI_MIN} karakter.")
        with self._lock:
            if self._db.execute("SELECT 1 FROM pengguna WHERE email = ?", (email,)).fetchone():
                raise CloudError("Email sudah terdaftar.")
            self._db.execute("BEGIN")
            try:
                sid = self._db.execute("INSERT INTO sekolah (nama, dibuat) VALUES (?, ?)", (nama, self._now())).lastrowid
                uid = self._db.execute("INSERT INTO pengguna (sekolah_id, email, sandi, peran, dibuat) VALUES (?,?,?,?,?)",
                                       (sid, email, hash_sandi(sandi), "admin", self._now())).lastrowid
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
        return {"sekolah_id": sid, "pengguna_id": uid}

    def masuk(self, email, sandi, ip: str = "", agen: str = "") -> str | None:
        """Token sesi, atau None. Pemeriksaan sandi tetap dijalankan untuk email yang tidak ada (tidak membocorkan akun).
        Akun yang dinonaktifkan ditolak seperti sandi salah; alasannya hanya tercatat di log aktivitas."""
        email = email.strip().lower() if isinstance(email, str) else ""
        with self._lock:
            row = self._db.execute("SELECT p.id, p.sandi, p.sekolah_id, p.aktif, s.aktif AS sekolah_aktif FROM pengguna p "
                                   "JOIN sekolah s ON s.id = p.sekolah_id WHERE p.email = ?", (email,)).fetchone()
        tersimpan = row["sandi"] if row else hash_sandi("tidak-ada")
        benar = cek_sandi(sandi if isinstance(sandi, str) else "", tersimpan)
        if not row or not benar:
            self.aktivitas.catat("masuk_gagal", None, row["sekolah_id"] if row else None, email, "email tidak ada" if not row else "sandi salah", ip, agen)
            return None
        if not row["aktif"] or not row["sekolah_aktif"]:
            self.aktivitas.catat("masuk_ditolak", {"id": row["id"], "sekolah_id": row["sekolah_id"], "email": email}, None, "",
                                 "pengguna dinonaktifkan" if not row["aktif"] else "akun sekolah dinonaktifkan", ip, agen)
            return None
        token = secrets.token_urlsafe(32)
        sekarang = self._now()
        with self._lock:
            self._db.execute("INSERT INTO sesi (token_hash, pengguna_id, kedaluwarsa, terakhir, ip, agen) VALUES (?,?,?,?,?,?)",
                             (_sha(token), row["id"], sekarang + SESI_S, sekarang, str(ip)[:64], str(agen)[:200]))
            self._db.execute("UPDATE pengguna SET login_terakhir = ?, jumlah_masuk = jumlah_masuk + 1 WHERE id = ?", (sekarang, row["id"]))
        self.aktivitas.catat("masuk", {"id": row["id"], "sekolah_id": row["sekolah_id"], "email": email}, None, "", "", ip, agen)
        return token

    def pengguna_dari_token(self, token) -> dict | None:
        if not isinstance(token, str) or not token:
            return None
        sekarang = self._now()
        with self._lock:
            row = self._db.execute(
                "SELECT p.id, p.sekolah_id, p.email, p.nama, p.peran, p.super, s.nama AS sekolah, x.terakhir AS terlihat FROM sesi x "
                "JOIN pengguna p ON p.id = x.pengguna_id JOIN sekolah s ON s.id = p.sekolah_id "
                "WHERE x.token_hash = ? AND x.kedaluwarsa > ? AND p.aktif = 1 AND s.aktif = 1",
                (_sha(token), sekarang)).fetchone()
            if row and (row["terlihat"] is None or sekarang - row["terlihat"] > 60):      # tandai aktif paling sering sekali semenit
                self._db.execute("UPDATE sesi SET terakhir = ? WHERE token_hash = ?", (sekarang, _sha(token)))
        if not row:
            return None
        d = dict(row)
        d.pop("terlihat", None)
        d["super"] = bool(d["super"])
        return d

    def hash_token(self, token) -> str:
        return _sha(str(token))

    def keluar(self, token) -> None:
        with self._lock:
            self._db.execute("DELETE FROM sesi WHERE token_hash = ?", (_sha(str(token)),))

    # ---- superadmin: akun, kata sandi, dan grup ----
    def jadikan_superadmin(self, email, nyala: bool = True) -> bool:
        """Dipanggil dari baris perintah di server (bukan lewat web). True bila akunnya ada."""
        email = email.strip().lower() if isinstance(email, str) else ""
        with self._lock:
            cur = self._db.execute("UPDATE pengguna SET super = ? WHERE email = ?", (int(bool(nyala)), email))
        return cur.rowcount > 0

    def daftar_akun(self) -> list[dict]:
        """Semua akun sekolah beserta admin dan grupnya (untuk panel superadmin)."""
        with self._lock:
            rows = self._db.execute(
                "SELECT s.id, s.nama, s.dibuat, s.grup_id, g.nama AS grup, s.ai_mode, s.ai_aktif, s.unggah_klip, "
                "(SELECT group_concat(email, ', ') FROM pengguna p WHERE p.sekolah_id = s.id) AS email, "
                "(SELECT max(super) FROM pengguna p WHERE p.sekolah_id = s.id) AS super, s.aktif, "
                "(SELECT count(*) FROM pengguna p WHERE p.sekolah_id = s.id) AS jumlah_pengguna, "
                "(SELECT max(login_terakhir) FROM pengguna p WHERE p.sekolah_id = s.id) AS login_terakhir "
                "FROM sekolah s LEFT JOIN grup g ON g.id = s.grup_id ORDER BY s.id").fetchall()
        return [{**dict(r), "super": bool(r["super"]), "email": r["email"] or "", "ai_aktif": bool(r["ai_aktif"]),
                 "unggah_klip": bool(r["unggah_klip"]), "aktif": bool(r["aktif"])} for r in rows]

    def atur_sandi(self, sekolah_id: int, sandi) -> int:
        """Superadmin mengganti kata sandi semua pengguna satu akun; semua sesi akun itu ikut berakhir. Mengembalikan jumlah pengguna."""
        if not isinstance(sandi, str) or len(sandi) < SANDI_MIN or len(sandi) > 200:
            raise CloudError(f"Kata sandi minimal {SANDI_MIN} karakter.")
        with self._lock:
            cur = self._db.execute("UPDATE pengguna SET sandi = ? WHERE sekolah_id = ?", (hash_sandi(sandi), sekolah_id))
            self._db.execute("DELETE FROM sesi WHERE pengguna_id IN (SELECT id FROM pengguna WHERE sekolah_id = ?)", (sekolah_id,))
        if cur.rowcount == 0:
            raise CloudError("Akun tidak ditemukan.")
        return cur.rowcount

    def daftar_grup(self) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT g.id, g.nama, g.dibuat, (SELECT count(*) FROM sekolah s WHERE s.grup_id = g.id) AS anggota "
                                    "FROM grup g ORDER BY g.id").fetchall()
        return [dict(r) for r in rows]

    def buat_grup(self, nama) -> dict:
        nama = _bersih_teks(nama, "Nama grup", 60, wajib=True)
        with self._lock:
            if self._db.execute("SELECT 1 FROM grup WHERE nama = ?", (nama,)).fetchone():
                raise CloudError("Nama grup sudah dipakai.")
            gid = self._db.execute("INSERT INTO grup (nama, dibuat) VALUES (?, ?)", (nama, self._now())).lastrowid
        return {"id": gid, "nama": nama}

    def hapus_grup(self, grup_id: int) -> bool:
        """Anggotanya kembali berdiri sendiri; data tiap akun tidak tersentuh."""
        with self._lock:
            self._db.execute("UPDATE sekolah SET grup_id = NULL WHERE grup_id = ?", (grup_id,))
            cur = self._db.execute("DELETE FROM grup WHERE id = ?", (grup_id,))
        return cur.rowcount > 0

    def atur_grup_akun(self, sekolah_id: int, grup_id) -> None:
        """grup_id None = keluarkan dari grup. Satu akun paling banyak di satu grup."""
        if grup_id is not None and (isinstance(grup_id, bool) or not isinstance(grup_id, int)):
            raise CloudError("Grup tidak valid.")
        with self._lock:
            if grup_id is not None and not self._db.execute("SELECT 1 FROM grup WHERE id = ?", (grup_id,)).fetchone():
                raise CloudError("Grup tidak ditemukan.")
            cur = self._db.execute("UPDATE sekolah SET grup_id = ? WHERE id = ?", (grup_id, sekolah_id))
        if cur.rowcount == 0:
            raise CloudError("Akun tidak ditemukan.")

    def lingkup(self, sekolah_id: int) -> list[int]:
        """Akun yang boleh dipantau bersama: akun ini sendiri (pertama), lalu anggota lain satu grup. Tanpa grup: hanya akun ini."""
        with self._lock:
            row = self._db.execute("SELECT grup_id FROM sekolah WHERE id = ?", (sekolah_id,)).fetchone()
            if not row or row["grup_id"] is None:
                return [sekolah_id]
            lain = [r["id"] for r in self._db.execute("SELECT id FROM sekolah WHERE grup_id = ? AND id != ? ORDER BY id",
                                                       (row["grup_id"], sekolah_id))]
        return [sekolah_id, *lain]

    def nama_akun(self, sekolah_id: int) -> str:
        with self._lock:
            row = self._db.execute("SELECT nama FROM sekolah WHERE id = ?", (sekolah_id,)).fetchone()
        return row["nama"] if row else ""

    # ---- pairing ----
    def pairing_mulai(self, nama_perangkat="") -> tuple[str, str]:
        """Dipanggil PERANGKAT: (kode untuk ditampilkan di layar, rahasia yang hanya diketahui perangkat)."""
        nama = _bersih_teks(nama_perangkat, "Nama perangkat", 60)
        kode = "".join(secrets.choice(KODE_HURUF) for _ in range(KODE_PANJANG))
        rahasia = secrets.token_urlsafe(24)
        with self._lock:
            self._db.execute("DELETE FROM pairing WHERE kedaluwarsa < ?", (self._now(),))
            self._db.execute("INSERT INTO pairing (kode_hash, rahasia_hash, kedaluwarsa, nama_perangkat) VALUES (?,?,?,?)",
                             (_sha(kode), _sha(rahasia), self._now() + PAIRING_S, nama))
        return kode, rahasia

    def pairing_langsung(self, sekolah_id: int, nama_perangkat="") -> tuple[str, str]:
        """Aktivasi sekali pakai yang SUDAH terikat ke satu sekolah (dibuat admin saat mengunduh paket Penyambung): (kode, rahasia).
        Penyambung menukarnya dengan token lewat pairing_cek tanpa ada yang mengetik kode. Berlaku PAIRING_AKTIVASI_S, sekali pakai."""
        nama = _bersih_teks(nama_perangkat, "Nama perangkat", 60)
        kode = "".join(secrets.choice(KODE_HURUF) for _ in range(KODE_PANJANG))
        rahasia = secrets.token_urlsafe(24)
        with self._lock:
            self._db.execute("DELETE FROM pairing WHERE kedaluwarsa < ?", (self._now(),))
            self._db.execute("INSERT INTO pairing (kode_hash, rahasia_hash, kedaluwarsa, sekolah_id, nama_perangkat) VALUES (?,?,?,?,?)",
                             (_sha(kode), _sha(rahasia), self._now() + PAIRING_AKTIVASI_S, sekolah_id, nama))
        return kode, rahasia

    @staticmethod
    def _kode_bersih(kode) -> str:
        return re.sub(r"[\s-]", "", kode).upper() if isinstance(kode, str) else ""

    def pairing_klaim(self, pengguna: dict, kode) -> str:
        """Guru yang sudah masuk memasangkan kode ke sekolahnya. Mengembalikan nama perangkat."""
        kode = self._kode_bersih(kode)
        with self._lock:
            row = self._db.execute("SELECT * FROM pairing WHERE kode_hash = ? AND kedaluwarsa > ? AND selesai = 0 AND sekolah_id IS NULL",
                                   (_sha(kode), self._now())).fetchone()
            if not row:
                raise CloudError("Kode tidak ditemukan atau sudah kedaluwarsa.")
            self._db.execute("UPDATE pairing SET sekolah_id = ? WHERE kode_hash = ?", (pengguna["sekolah_id"], _sha(kode)))
        return row["nama_perangkat"]

    def pairing_cek(self, kode, rahasia) -> dict:
        """Dipanggil PERANGKAT berulang. {"status": "menunggu"|"kedaluwarsa"|"siap", "token", "sekolah"}; token hanya sekali."""
        kode = self._kode_bersih(kode)
        with self._lock:
            row = self._db.execute("SELECT * FROM pairing WHERE kode_hash = ?", (_sha(kode),)).fetchone()
            if (not row or not isinstance(rahasia, str)
                    or not hmac.compare_digest(row["rahasia_hash"], _sha(rahasia)) or row["selesai"]):
                raise CloudError("Kode atau rahasia tidak cocok.")
            if row["kedaluwarsa"] <= self._now():
                return {"status": "kedaluwarsa"}
            if row["sekolah_id"] is None:
                return {"status": "menunggu"}
            token = secrets.token_urlsafe(32)
            self._db.execute("BEGIN")
            try:
                self._db.execute("UPDATE pairing SET selesai = 1 WHERE kode_hash = ?", (row["kode_hash"],))
                self._db.execute("INSERT INTO perangkat (sekolah_id, nama, token_hash, dibuat) VALUES (?,?,?,?)",
                                 (row["sekolah_id"], row["nama_perangkat"] or "Perangkat SAHABAT", _sha(token), self._now()))
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            nama = self._db.execute("SELECT nama FROM sekolah WHERE id = ?", (row["sekolah_id"],)).fetchone()["nama"]
        return {"status": "siap", "token": token, "sekolah": nama}

    def perangkat_dari_token(self, token) -> dict | None:
        if not isinstance(token, str) or not token:
            return None
        with self._lock:
            row = self._db.execute("SELECT id, sekolah_id, nama FROM perangkat WHERE token_hash = ? AND dicabut = 0",
                                   (_sha(token),)).fetchone()
            if row:
                self._db.execute("UPDATE perangkat SET terakhir = ? WHERE id = ?", (self._now(), row["id"]))
        return dict(row) if row else None

    def daftar_perangkat(self, sekolah_id: int) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT id, nama, dibuat, terakhir, dicabut FROM perangkat WHERE sekolah_id = ? ORDER BY id",
                                    (sekolah_id,)).fetchall()
        return [dict(r) for r in rows]

    def cabut_perangkat(self, sekolah_id: int, perangkat_id: int) -> bool:
        with self._lock:
            cur = self._db.execute("UPDATE perangkat SET dicabut = 1 WHERE id = ? AND sekolah_id = ?", (perangkat_id, sekolah_id))
        return cur.rowcount > 0

    # ---- pengaturan per kamera (zona pantau, posisi kamera, sensor WiFi terkait, mode hemat);
    #      kunci tetap antar sesi: "browser", "web-<id>", atau "cctv<perangkat>-<id>" ----
    def atur_kamera(self, sekolah_id: int, kunci: str) -> dict:
        with self._lock:
            r = self._db.execute("SELECT zona, posisi, sensor, hemat FROM kamera_atur WHERE sekolah_id = ? AND kunci = ?",
                                 (sekolah_id, kunci)).fetchone()
        if r is None:
            return {"zona": None, "posisi": "dada", "sensor": [], "hemat": False}
        try:
            zona = json.loads(r["zona"]) if r["zona"] else None
        except ValueError:
            zona = None
        try:
            sensor = json.loads(r["sensor"] or "[]")
            sensor = [k for k in sensor if isinstance(k, str)] if isinstance(sensor, list) else []
        except ValueError:
            sensor = []
        return {"zona": zona, "posisi": r["posisi"], "sensor": sensor, "hemat": bool(r["hemat"])}

    def simpan_atur_kamera(self, sekolah_id: int, kunci: str, zona=..., posisi=..., sensor=..., hemat=...) -> dict:
        """Hanya isian yang diberikan yang berubah (zona None = seluruh gambar). Validasi bentuk dilakukan pemanggil."""
        if not isinstance(kunci, str) or not _ID.match(kunci):
            raise CloudError("Kamera tidak valid.")
        saat_ini = self.atur_kamera(sekolah_id, kunci)
        if zona is not ...:
            saat_ini["zona"] = zona
        if posisi is not ...:
            saat_ini["posisi"] = posisi
        if sensor is not ...:
            saat_ini["sensor"] = list(sensor)
        if hemat is not ...:
            saat_ini["hemat"] = bool(hemat)
        with self._lock:
            self._db.execute("INSERT INTO kamera_atur (sekolah_id, kunci, zona, posisi, sensor, hemat) VALUES (?, ?, ?, ?, ?, ?) "
                             "ON CONFLICT (sekolah_id, kunci) DO UPDATE SET zona = excluded.zona, posisi = excluded.posisi, "
                             "sensor = excluded.sensor, hemat = excluded.hemat",
                             (sekolah_id, kunci, json.dumps(saat_ini["zona"]) if saat_ini["zona"] else None, saat_ini["posisi"],
                              json.dumps(saat_ini["sensor"]), int(saat_ini["hemat"])))
        return saat_ini

    # ---- pengaturan sekolah dan perangkat browser ----
    def sekolah(self, sekolah_id: int) -> dict:
        with self._lock:
            row = self._db.execute("SELECT id, nama, unggah_klip, samarkan_klip, retensi_hari, ai_aktif, rekam_suara, alarm_otomatis, bahasa, zona_waktu FROM sekolah WHERE id = ?",
                                   (sekolah_id,)).fetchone()
        if not row:
            raise CloudError("Sekolah tidak ditemukan.")
        d = dict(row)
        d["unggah_klip"], d["samarkan_klip"], d["ai_aktif"], d["rekam_suara"], d["alarm_otomatis"] = (
            bool(d["unggah_klip"]), bool(d["samarkan_klip"]), bool(d["ai_aktif"]), bool(d["rekam_suara"]), bool(d["alarm_otomatis"]))
        return d

    def atur_regional(self, sekolah_id: int, bahasa=None, zona_waktu=None) -> dict:
        """Bahasa (id|en|zh|th) dan zona waktu (nama IANA, mis. Asia/Bangkok) sekolah; hanya yang diberikan yang berubah."""
        if bahasa is not None and bahasa not in BAHASA_SEKOLAH:
            raise CloudError("Bahasa tidak didukung.")
        if zona_waktu is not None and not zona_sah(zona_waktu):
            raise CloudError("Zona waktu tidak dikenal.")
        with self._lock:
            if bahasa is not None:
                self._db.execute("UPDATE sekolah SET bahasa = ? WHERE id = ?", (bahasa, sekolah_id))
            if zona_waktu is not None:
                self._db.execute("UPDATE sekolah SET zona_waktu = ? WHERE id = ?", (zona_waktu, sekolah_id))
        return self.sekolah(sekolah_id)

    def bahasa(self, sekolah_id: int) -> str:
        with self._lock:
            r = self._db.execute("SELECT bahasa FROM sekolah WHERE id = ?", (sekolah_id,)).fetchone()
        return r["bahasa"] if r and r["bahasa"] in BAHASA_SEKOLAH else "id"

    def atur_alarm(self, sekolah_id: int, otomatis: bool) -> dict:
        if not isinstance(otomatis, bool):
            raise CloudError("otomatis harus true atau false.")
        with self._lock:
            self._db.execute("UPDATE sekolah SET alarm_otomatis = ? WHERE id = ?", (int(otomatis), sekolah_id))
        return self.sekolah(sekolah_id)

    def atur_suara(self, sekolah_id: int, aktif: bool) -> dict:
        if not isinstance(aktif, bool):
            raise CloudError("aktif harus true atau false.")
        with self._lock:
            self._db.execute("UPDATE sekolah SET rekam_suara = ? WHERE id = ?", (int(aktif), sekolah_id))
        return self.sekolah(sekolah_id)

    def ai_mode(self, sekolah_id: int) -> str:
        with self._lock:
            row = self._db.execute("SELECT ai_mode FROM sekolah WHERE id = ?", (sekolah_id,)).fetchone()
        return row["ai_mode"] if row is not None and row["ai_mode"] in AI_MODE else "catat"

    def atur_ai_mode(self, sekolah_id: int, mode) -> str:
        """Superadmin: penuh (Pemeriksa yang memutuskan, termasuk memindai saat ramai), ragu (Pemeriksa hanya memeriksa alarm model kita), atau
        catat (model kita memutuskan, pemeriksa hanya mencatat pendapat). Berlaku langsung tanpa menyambung ulang kamera."""
        if mode not in AI_MODE:
            raise CloudError("Mode pemeriksa harus penuh, ragu, atau catat.")
        with self._lock:
            if self._db.execute("UPDATE sekolah SET ai_mode = ? WHERE id = ?", (mode, sekolah_id)).rowcount == 0:
                raise CloudError("Akun tidak ditemukan.")
        return mode

    # ---- penilaian pemeriksa (bahan latih model kita) ----

    def catat_penilaian_ai(self, sekolah_id: int, kamera: str, waktu: float, pemicu: str, kita: str, prob_kita, ai: str, keyakinan,
                           penyedia: str = "", model: str = "", tingkat: int = 1, detik=None, token_masuk: int = 0, token_keluar: int = 0,
                           berkas: str = "") -> int:
        if ai not in AI_LABEL or kita not in AI_LABEL:
            raise CloudError("Label penilaian tidak sah.")
        with self._lock:
            cur = self._db.execute(
                "INSERT INTO penilaian_ai (sekolah_id, kamera, waktu, pemicu, kita, prob_kita, ai, keyakinan, penyedia, model, tingkat, "
                "detik, token_masuk, token_keluar, berkas) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (sekolah_id, str(kamera)[:80], float(waktu), str(pemicu)[:20], kita, None if prob_kita is None else float(prob_kita), ai,
                 None if keyakinan is None else float(keyakinan), str(penyedia)[:20], str(model)[:80], int(tingkat),
                 None if detik is None else float(detik), int(token_masuk), int(token_keluar), str(berkas)[:200]))
            return int(cur.lastrowid)

    def ringkasan_ai(self, sejak: float, sekolah_ids: list[int] | None = None) -> dict:
        """Kecocokan model kita dengan pemeriksa sejak waktu tertentu. Hanya jawaban pemeriksa yang tegas (kekerasan/jatuh/bukan) yang dihitung
        cocok/tidak; "tidak_yakin" dan galat dihitung terpisah."""
        syarat, arg = "waktu >= ?", [float(sejak)]
        if sekolah_ids is not None:
            if not sekolah_ids:
                return {"jumlah": 0, "per_label": {}, "tegas": 0, "cocok": 0, "ai_saja": 0, "kita_saja": 0, "per_pemicu": {},
                        "per_penyedia": [], "token_masuk": 0, "token_keluar": 0, "suara": {}, "kerumunan": {}}
            syarat += " AND sekolah_id IN (%s)" % ",".join("?" * len(sekolah_ids))
            arg += [int(i) for i in sekolah_ids]
        with self._lock:
            per_label = {r["ai"]: r["n"] for r in self._db.execute(f"SELECT ai, count(*) n FROM penilaian_ai WHERE {syarat} GROUP BY ai", arg)}
            per_pemicu = {r["pemicu"]: r["n"] for r in self._db.execute(
                f"SELECT pemicu, count(*) n FROM penilaian_ai WHERE {syarat} GROUP BY pemicu", arg)}
            suara = {r["ai"]: r["n"] for r in self._db.execute(
                f"SELECT ai, count(*) n FROM penilaian_ai WHERE {syarat} AND pemicu LIKE 'suara%' GROUP BY ai", arg)}
            kerumunan = {r["ai"]: r["n"] for r in self._db.execute(
                f"SELECT ai, count(*) n FROM penilaian_ai WHERE {syarat} AND pemicu = 'kerumunan' GROUP BY ai", arg)}
            kamera = "pemicu NOT LIKE 'suara%' AND pemicu != 'kerumunan' AND "     # kecocokan: hanya pertanyaan yang sama dengan model kita
            r = self._db.execute(
                "SELECT count(*) jumlah, "
                f"sum(CASE WHEN {kamera}ai IN ('kekerasan','jatuh','bukan') THEN 1 ELSE 0 END) tegas, "
                f"sum(CASE WHEN {kamera}ai IN ('kekerasan','jatuh','bukan') AND ((ai = 'bukan') = (kita = 'bukan')) THEN 1 ELSE 0 END) cocok, "
                f"sum(CASE WHEN {kamera}ai IN ('kekerasan','jatuh') AND kita = 'bukan' THEN 1 ELSE 0 END) ai_saja, "
                f"sum(CASE WHEN {kamera}ai = 'bukan' AND kita != 'bukan' THEN 1 ELSE 0 END) kita_saja, "
                f"coalesce(sum(token_masuk), 0) tin, coalesce(sum(token_keluar), 0) tout FROM penilaian_ai WHERE {syarat}", arg).fetchone()
            penyedia = [dict(x) for x in self._db.execute(
                "SELECT penyedia, count(*) n, round(avg(detik), 1) rata_detik, sum(CASE WHEN ai = 'galat' THEN 1 ELSE 0 END) galat "
                f"FROM penilaian_ai WHERE {syarat} AND penyedia != '' GROUP BY penyedia ORDER BY n DESC", arg)]
        return {"jumlah": r["jumlah"] or 0, "per_label": per_label, "tegas": r["tegas"] or 0, "cocok": r["cocok"] or 0,
                "ai_saja": r["ai_saja"] or 0, "kita_saja": r["kita_saja"] or 0, "per_pemicu": per_pemicu, "per_penyedia": penyedia,
                "token_masuk": r["tin"], "token_keluar": r["tout"], "suara": suara, "kerumunan": kerumunan}

    def atur_ai(self, sekolah_id: int, aktif: bool) -> dict:
        if not isinstance(aktif, bool):
            raise CloudError("aktif harus true atau false.")
        with self._lock:
            self._db.execute("UPDATE sekolah SET ai_aktif = ? WHERE id = ?", (int(aktif), sekolah_id))
        return self.sekolah(sekolah_id)

    def atur_sekolah(self, sekolah_id: int, unggah_klip=None, samarkan_klip=None, retensi_hari=None) -> dict:
        """Hanya bidang yang diberikan yang diubah. Nilai harus bool/bilangan bulat yang sah."""
        for nama, nilai in (("unggah_klip", unggah_klip), ("samarkan_klip", samarkan_klip)):
            if nilai is not None and not isinstance(nilai, bool):
                raise CloudError(f"{nama} harus true atau false.")
        if samarkan_klip is True:
            raise CloudError("Klip dipakai sebagai barang bukti: wajah dan video tidak disamarkan.")
        if retensi_hari is not None and (isinstance(retensi_hari, bool) or not isinstance(retensi_hari, int)
                                         or not 1 <= retensi_hari <= 365):
            raise CloudError("Retensi harus 1 sampai 365 hari.")
        with self._lock:
            klip_baru = unggah_klip is True and not self._db.execute("SELECT unggah_klip FROM sekolah WHERE id = ?", (sekolah_id,)).fetchone()[0]
            for kolom, nilai in (("unggah_klip", unggah_klip), ("samarkan_klip", samarkan_klip), ("retensi_hari", retensi_hari)):
                if nilai is not None:
                    self._db.execute(f"UPDATE sekolah SET {kolom} = ? WHERE id = ?", (int(nilai), sekolah_id))
            if klip_baru:                                    # persetujuan orang tua (menyebut pemeriksa, wajah, dan suara) baru diberikan
                self._db.execute("UPDATE sekolah SET ai_aktif = 1, rekam_suara = 1 WHERE id = ?", (sekolah_id,))
            if unggah_klip is False:                         # tanpa klip, pemeriksa dan perekaman suara ikut mati
                self._db.execute("UPDATE sekolah SET ai_aktif = 0, rekam_suara = 0 WHERE id = ?", (sekolah_id,))
        return self.sekolah(sekolah_id)

    # ---- notifikasi WhatsApp (token Fonnte ada di env server, bukan di sini; di sini hanya nomor penerima) ----
    def wa(self, sekolah_id: int) -> dict:
        with self._lock:
            row = self._db.execute("SELECT wa_nomor, wa_aktif FROM sekolah WHERE id = ?", (sekolah_id,)).fetchone()
        if not row:
            raise CloudError("Sekolah tidak ditemukan.")
        return {"nomor": [n for n in row["wa_nomor"].split(",") if n], "aktif": bool(row["wa_aktif"])}

    def penerima_wa(self, sekolah_id: int) -> list[str]:
        """Nomor yang diberi tahu saat kamera akun ini berbunyi: nomor akun ini, ditambah nomor anggota lain satu grup (yang aktif)."""
        nomor: list[str] = []
        for sid in self.lingkup(sekolah_id):
            with self._lock:
                akun = self._db.execute("SELECT aktif FROM sekolah WHERE id = ?", (sid,)).fetchone()
            if akun is not None and not akun["aktif"]:             # akun yang dinonaktifkan superadmin tidak menerima apa pun
                continue
            wa = self.wa(sid)
            if wa["aktif"]:
                nomor += [n for n in wa["nomor"] if n not in nomor]
        return nomor

    def atur_wa(self, sekolah_id: int, nomor=None, aktif=None) -> dict:
        """nomor: daftar nomor (maks. MAKS_NOMOR_WA) yang dinormalkan ke format 62...; aktif: bool. Hanya yang diberikan yang diubah."""
        if aktif is not None and not isinstance(aktif, bool):
            raise CloudError("aktif harus true atau false.")
        if nomor is not None:
            if not isinstance(nomor, list) or len(nomor) > MAKS_NOMOR_WA:
                raise CloudError(f"Nomor WhatsApp maksimal {MAKS_NOMOR_WA}.")
            bersih = []
            for n in nomor:
                n2 = normalkan_nomor_dunia(n)
                if n2 is None:
                    raise CloudError("Nomor WhatsApp tidak valid. Contoh: 081234567890, atau +66812345678 untuk nomor luar negeri.")
                if n2 not in bersih:
                    bersih.append(n2)
            with self._lock:
                self._db.execute("UPDATE sekolah SET wa_nomor = ? WHERE id = ?", (",".join(bersih), sekolah_id))
        if aktif is not None:
            with self._lock:
                self._db.execute("UPDATE sekolah SET wa_aktif = ? WHERE id = ?", (int(aktif), sekolah_id))
        return self.wa(sekolah_id)

    def perangkat_browser(self, sekolah_id: int) -> dict:
        """Perangkat "Browser" milik sekolah (dibuat bila belum ada). Tokennya tidak pernah bisa dipakai: hanya penanda."""
        with self._lock:
            row = self._db.execute("SELECT id, sekolah_id, nama FROM perangkat WHERE sekolah_id = ? AND token_hash LIKE 'browser:%'",
                                   (sekolah_id,)).fetchone()
            if row:
                return dict(row)
            new_id = self._db.execute("INSERT INTO perangkat (sekolah_id, nama, token_hash, dibuat) VALUES (?,?,?,?)",
                                      (sekolah_id, "Browser", "browser:" + secrets.token_hex(8), self._now())).lastrowid
        return {"id": new_id, "sekolah_id": sekolah_id, "nama": "Browser"}

    # ---- kejadian ----
    def simpan_kejadian(self, perangkat: dict, data) -> bool:
        """True bila baru, False bila id_lokal yang sama sudah pernah diterima dari perangkat ini."""
        if not isinstance(data, dict):
            raise CloudError("Isi kejadian tidak valid.")
        id_lokal = data.get("id")
        if not isinstance(id_lokal, str) or not _ID.match(id_lokal):
            raise CloudError("ID kejadian tidak valid.")
        waktu = data.get("waktu")
        if isinstance(waktu, bool) or not isinstance(waktu, (int, float)) or not 0 < waktu < 4_102_444_800:
            raise CloudError("Waktu kejadian tidak valid.")
        if data.get("jenis") not in JENIS:
            raise CloudError("Jenis kejadian tidak valid.")
        tanda = data.get("tanda") or ""
        if tanda not in TANDA:
            raise CloudError("Tanda tidak valid.")
        skor = data.get("skor")
        if skor is not None and (isinstance(skor, bool) or not isinstance(skor, (int, float)) or not 0 <= skor <= 1):
            raise CloudError("Skor tidak valid.")
        ai = data.get("ai")
        ai_json = None
        if ai is not None:
            if not isinstance(ai, dict):
                raise CloudError("Pendapat pemeriksa tidak valid.")
            ai_json = json.dumps(ai, ensure_ascii=False, separators=(",", ":"))
            if len(ai_json) > 2000:
                raise CloudError("Pendapat pemeriksa tidak valid.")
        kolom = (perangkat["sekolah_id"], perangkat["id"], id_lokal, float(waktu), data["jenis"],
                 _bersih_teks(data.get("kamera_nama"), "Nama kamera", 80), _bersih_teks(data.get("sumber"), "Sumber", 80),
                 None if skor is None else float(skor), tanda, _bersih_teks(data.get("catatan"), "Catatan", 300), ai_json,
                 self._now())
        with self._lock:
            cur = self._db.execute(
                "INSERT OR IGNORE INTO kejadian (sekolah_id, perangkat_id, id_lokal, waktu, jenis, kamera_nama, sumber, skor, "
                "tanda, catatan, ai, diterima) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", kolom)
        return cur.rowcount > 0

    def daftar_kejadian(self, sekolah_id: int, limit: int = 100) -> list[dict]:
        limit = max(1, min(int(limit), 500))
        with self._lock:
            rows = self._db.execute(
                "SELECT k.id_lokal AS id, k.waktu, k.jenis, k.kamera_nama, k.sumber, k.skor, k.tanda, k.catatan, k.ai, "
                "k.klip IS NOT NULL AS ada_klip, p.nama AS perangkat FROM kejadian k JOIN perangkat p ON p.id = k.perangkat_id "
                "WHERE k.sekolah_id = ? ORDER BY k.waktu DESC LIMIT ?", (sekolah_id, limit)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["ai"] = json.loads(d["ai"]) if d["ai"] else None
            d["ada_klip"] = bool(d["ada_klip"])
            out.append(d)
        return out

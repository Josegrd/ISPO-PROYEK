"""Pengelolaan pengguna dan akun sekolah (tambah, ubah, nonaktifkan, hapus). Hanya tiga tingkat hak:

    superadmin     penanda `super` pada pengguna (hanya dari baris perintah di server, tidak pernah lewat web)
    admin sekolah  peran "admin"
    guru           peran "guru"

Semua fungsi di sini tanpa HTTP. `sekolah_id` yang diisi membatasi pekerjaan ke satu sekolah (dipakai admin sekolah); None = seluruh
sistem (dipakai superadmin). Dipasang di Toko sebagai `toko.kelola`.
"""
from __future__ import annotations

from .store import _EMAIL, PERAN, SANDI_MIN, CloudError, _bersih_teks, hash_sandi

LABEL_PERAN = {"admin": "admin_sekolah", "guru": "guru"}


def label_peran(peran: str, super_: bool) -> str:
    return "superadmin" if super_ else LABEL_PERAN.get(peran, peran)


class Kelola:
    def __init__(self, toko) -> None:
        self.t = toko

    # ---- baca ----
    def daftar_pengguna(self, sekolah_id: int | None = None) -> list[dict]:
        sql = ("SELECT p.id, p.sekolah_id, s.nama AS sekolah, p.email, p.nama, p.peran, p.super, p.aktif, p.dibuat, p.login_terakhir, "
               "p.jumlah_masuk, (SELECT max(x.terakhir) FROM sesi x WHERE x.pengguna_id = p.id) AS terlihat "
               "FROM pengguna p JOIN sekolah s ON s.id = p.sekolah_id")
        arg: tuple = ()
        if sekolah_id is not None:
            sql += " WHERE p.sekolah_id = ?"
            arg = (sekolah_id,)
        with self.t._lock:
            rows = self.t._db.execute(sql + " ORDER BY p.sekolah_id, p.id", arg).fetchall()
        return [{**dict(r), "super": bool(r["super"]), "aktif": bool(r["aktif"]), "label": label_peran(r["peran"], bool(r["super"]))}
                for r in rows]

    def _ambil(self, pid, sekolah_id=None, izinkan_super: bool = False) -> dict:
        if isinstance(pid, bool) or not isinstance(pid, int):
            raise CloudError("Pengguna tidak valid.")
        with self.t._lock:
            r = self.t._db.execute("SELECT id, sekolah_id, email, nama, peran, super, aktif FROM pengguna WHERE id = ?", (pid,)).fetchone()
        if r is None or (sekolah_id is not None and r["sekolah_id"] != sekolah_id):
            raise CloudError("Pengguna tidak ditemukan.")
        if r["super"] and not izinkan_super:
            raise CloudError("Akun superadmin hanya bisa diubah dari baris perintah di server.")
        return dict(r)

    def _admin_lain(self, sekolah_id: int, kecuali: int) -> int:
        with self.t._lock:
            return self.t._db.execute("SELECT count(*) FROM pengguna WHERE sekolah_id = ? AND peran = 'admin' AND aktif = 1 AND id != ?",
                                      (sekolah_id, kecuali)).fetchone()[0]

    # ---- pengguna ----
    def tambah_pengguna(self, sekolah_id: int, email, nama, sandi, peran) -> dict:
        email = _bersih_teks(email, "Email", 254, wajib=True).lower()
        if not _EMAIL.match(email):
            raise CloudError("Email tidak valid.")
        nama = _bersih_teks(nama, "Nama", 80)
        if peran not in PERAN:
            raise CloudError("Peran harus admin atau guru.")
        if not isinstance(sandi, str) or not SANDI_MIN <= len(sandi) <= 200:
            raise CloudError(f"Kata sandi minimal {SANDI_MIN} karakter.")
        with self.t._lock:
            if not self.t._db.execute("SELECT 1 FROM sekolah WHERE id = ?", (sekolah_id,)).fetchone():
                raise CloudError("Akun sekolah tidak ditemukan.")
            if self.t._db.execute("SELECT 1 FROM pengguna WHERE email = ?", (email,)).fetchone():
                raise CloudError("Email sudah terdaftar.")
            pid = self.t._db.execute("INSERT INTO pengguna (sekolah_id, email, nama, sandi, peran, dibuat) VALUES (?,?,?,?,?,?)",
                                     (sekolah_id, email, nama, hash_sandi(sandi), peran, self.t._now())).lastrowid
        return {"id": pid, "email": email, "peran": peran}

    def ubah_pengguna(self, pid, sekolah_id=None, nama=None, email=None, peran=None, aktif=None, pindah_ke=None) -> dict:
        """Hanya bidang yang diberikan yang diubah. Sekolah wajib punya minimal satu admin aktif. pindah_ke: akun sekolah lain."""
        o = self._ambil(pid, sekolah_id)
        sets, arg = [], []
        if nama is not None:
            sets.append("nama = ?")
            arg.append(_bersih_teks(nama, "Nama", 80))
        if email is not None:
            email = _bersih_teks(email, "Email", 254, wajib=True).lower()
            if not _EMAIL.match(email):
                raise CloudError("Email tidak valid.")
            with self.t._lock:
                if self.t._db.execute("SELECT 1 FROM pengguna WHERE email = ? AND id != ?", (email, o["id"])).fetchone():
                    raise CloudError("Email sudah terdaftar.")
            sets.append("email = ?")
            arg.append(email)
        peran_baru = o["peran"] if peran is None else peran
        if peran is not None:
            if peran not in PERAN:
                raise CloudError("Peran harus admin atau guru.")
            sets.append("peran = ?")
            arg.append(peran)
        if aktif is not None:
            if not isinstance(aktif, bool):
                raise CloudError("aktif harus true atau false.")
            sets.append("aktif = ?")
            arg.append(int(aktif))
        aktif_baru = bool(o["aktif"]) if aktif is None else aktif
        tujuan = o["sekolah_id"]
        if pindah_ke is not None:
            if isinstance(pindah_ke, bool) or not isinstance(pindah_ke, int):
                raise CloudError("Akun sekolah tidak valid.")
            with self.t._lock:
                if not self.t._db.execute("SELECT 1 FROM sekolah WHERE id = ?", (pindah_ke,)).fetchone():
                    raise CloudError("Akun sekolah tidak ditemukan.")
            tujuan = pindah_ke
            sets.append("sekolah_id = ?")
            arg.append(pindah_ke)
        melepas_admin = o["peran"] == "admin" and o["aktif"] and (peran_baru != "admin" or not aktif_baru or tujuan != o["sekolah_id"])
        if melepas_admin and self._admin_lain(o["sekolah_id"], o["id"]) == 0:
            raise CloudError("Akun sekolah harus punya minimal satu admin yang aktif.")
        if not sets:
            return o
        with self.t._lock:
            self.t._db.execute(f"UPDATE pengguna SET {', '.join(sets)} WHERE id = ?", (*arg, o["id"]))
            if aktif is False or pindah_ke is not None:
                self.t._db.execute("DELETE FROM sesi WHERE pengguna_id = ?", (o["id"],))
        return self._ambil(pid, None, izinkan_super=True)

    def atur_sandi_pengguna(self, pid, sandi, sekolah_id=None) -> None:
        o = self._ambil(pid, sekolah_id)
        if not isinstance(sandi, str) or not SANDI_MIN <= len(sandi) <= 200:
            raise CloudError(f"Kata sandi minimal {SANDI_MIN} karakter.")
        with self.t._lock:
            self.t._db.execute("UPDATE pengguna SET sandi = ? WHERE id = ?", (hash_sandi(sandi), o["id"]))
            self.t._db.execute("DELETE FROM sesi WHERE pengguna_id = ?", (o["id"],))

    def hapus_pengguna(self, pid, sekolah_id=None) -> dict:
        o = self._ambil(pid, sekolah_id)
        if o["peran"] == "admin" and o["aktif"] and self._admin_lain(o["sekolah_id"], o["id"]) == 0:
            raise CloudError("Akun sekolah harus punya minimal satu admin yang aktif. Hapus akun sekolahnya bila memang tidak dipakai lagi.")
        with self.t._lock:
            self.t._db.execute("DELETE FROM sesi WHERE pengguna_id = ?", (o["id"],))
            self.t._db.execute("DELETE FROM pengguna WHERE id = ?", (o["id"],))
        return o

    def ganti_sandi_sendiri(self, pid: int, lama, baru, token_sekarang_hash: str) -> None:
        """Pengguna mengganti sandinya sendiri; sesi lain berakhir, sesi yang dipakai tetap hidup."""
        from .store import cek_sandi
        if not isinstance(baru, str) or not SANDI_MIN <= len(baru) <= 200:
            raise CloudError(f"Kata sandi minimal {SANDI_MIN} karakter.")
        with self.t._lock:
            r = self.t._db.execute("SELECT sandi FROM pengguna WHERE id = ?", (pid,)).fetchone()
            if r is None or not cek_sandi(lama if isinstance(lama, str) else "", r["sandi"]):
                raise CloudError("Kata sandi lama salah.")
            self.t._db.execute("UPDATE pengguna SET sandi = ? WHERE id = ?", (hash_sandi(baru), pid))
            self.t._db.execute("DELETE FROM sesi WHERE pengguna_id = ? AND token_hash != ?", (pid, token_sekarang_hash))

    # ---- akun sekolah ----
    def ubah_akun(self, sekolah_id: int, nama=None, aktif=None) -> dict:
        sets, arg = [], []
        if nama is not None:
            sets.append("nama = ?")
            arg.append(_bersih_teks(nama, "Nama akun", 80, wajib=True))
        if aktif is not None:
            if not isinstance(aktif, bool):
                raise CloudError("aktif harus true atau false.")
            sets.append("aktif = ?")
            arg.append(int(aktif))
        with self.t._lock:
            if not self.t._db.execute("SELECT 1 FROM sekolah WHERE id = ?", (sekolah_id,)).fetchone():
                raise CloudError("Akun tidak ditemukan.")
            if sets:
                self.t._db.execute(f"UPDATE sekolah SET {', '.join(sets)} WHERE id = ?", (*arg, sekolah_id))
            if aktif is False:                              # semua yang sedang masuk di akun ini langsung keluar
                self.t._db.execute("DELETE FROM sesi WHERE pengguna_id IN (SELECT id FROM pengguna WHERE sekolah_id = ?)", (sekolah_id,))
                self.t._db.execute("UPDATE perangkat SET dicabut = 1 WHERE sekolah_id = ? AND token_hash NOT LIKE 'browser:%'", (sekolah_id,))
        return {"id": sekolah_id}

    def hapus_akun(self, sekolah_id: int) -> dict:
        """Menghapus akun beserta semua pengguna, perangkat, kejadian, dan data wajahnya dari basis data. Tidak bisa dibatalkan."""
        db = self.t._db
        with self.t._lock:
            row = db.execute("SELECT nama FROM sekolah WHERE id = ?", (sekolah_id,)).fetchone()
            if row is None:
                raise CloudError("Akun tidak ditemukan.")
            if db.execute("SELECT 1 FROM pengguna WHERE sekolah_id = ? AND super = 1", (sekolah_id,)).fetchone():
                raise CloudError("Akun ini berisi superadmin. Cabut dulu hak superadminnya dari baris perintah di server.")
            ada = {r["name"] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            db.execute("BEGIN")
            try:
                db.execute("DELETE FROM sesi WHERE pengguna_id IN (SELECT id FROM pengguna WHERE sekolah_id = ?)", (sekolah_id,))
                if "wajah_ciri" in ada:
                    db.execute("DELETE FROM wajah_ciri WHERE orang_id IN (SELECT id FROM wajah_orang WHERE sekolah_id = ?)", (sekolah_id,))
                    db.execute("DELETE FROM wajah_orang WHERE sekolah_id = ?", (sekolah_id,))
                for tabel in ("kejadian", "penilaian_ai", "kamera_atur", "pairing", "perangkat", "pengguna"):
                    if tabel in ada:
                        db.execute(f"DELETE FROM {tabel} WHERE sekolah_id = ?", (sekolah_id,))
                db.execute("DELETE FROM sekolah WHERE id = ?", (sekolah_id,))
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        return {"id": sekolah_id, "nama": row["nama"]}

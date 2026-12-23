"""Log aktivitas dan analitik untuk superadmin (dipasang di Toko sebagai `toko.aktivitas`).

Log mencatat siapa melakukan apa dan dari mana (masuk, gagal masuk, keluar, perubahan pengaturan, pengelolaan pengguna). Tidak
menyimpan kata sandi, token, atau isi rekaman; alamat IP dan User-Agent dipotong panjangnya. Log lebih dari 90 hari dibuang sendiri.
Analitik mengikuti pola dasbor Djuara-Web-V2.0: rentang waktu, perbandingan dengan periode sebelumnya, tren harian, jam tersibuk,
peta panas hari x jam, peringkat, dan "sedang aktif". Semua jam memakai WIB (UTC+7).
"""
from __future__ import annotations

from .agen_pengguna import baca_agen

WIB = 7 * 3600
HARI = 86400
SIMPAN_HARI = 90
SEDANG_AKTIF_S = 300


def selisih_zona(zona: str, ts: float) -> int:
    """Selisih detik zona waktu `zona` (nama IANA) terhadap UTC pada saat ts; zona tak dikenal memakai WIB."""
    try:
        from datetime import datetime
        from zoneinfo import ZoneInfo
        return int(datetime.fromtimestamp(ts, ZoneInfo(zona)).utcoffset().total_seconds())
    except Exception:                                         # noqa: BLE001
        return WIB


class Aktivitas:
    def __init__(self, toko) -> None:
        self.t = toko
        self._tulis = 0

    # ---- log ----
    def catat(self, aksi: str, pengguna: dict | None = None, sekolah_id: int | None = None, email: str = "", rincian: str = "",
              ip: str = "", agen: str = "") -> None:
        """Tidak pernah melempar galat: gagal mencatat tidak boleh menggagalkan pekerjaan yang dicatat."""
        try:
            pid = pengguna["id"] if pengguna else None
            if pengguna:
                sekolah_id = pengguna.get("sekolah_id", sekolah_id)
                email = pengguna.get("email", email)
            with self.t._lock:
                self.t._db.execute(
                    "INSERT INTO log_aktivitas (waktu, pengguna_id, sekolah_id, email, aksi, rincian, ip, agen) VALUES (?,?,?,?,?,?,?,?)",
                    (self.t._now(), pid, sekolah_id, str(email)[:254], str(aksi)[:40], str(rincian)[:300], str(ip)[:64], str(agen)[:200]))
                self._tulis += 1
                if self._tulis % 500 == 0:
                    self.t._db.execute("DELETE FROM log_aktivitas WHERE waktu < ?", (self.t._now() - SIMPAN_HARI * HARI,))
        except Exception:                                      # noqa: BLE001
            pass

    def _syarat(self, sekolah_id, aksi, q, sejak, sampai) -> tuple[str, list]:
        s, arg = ["1 = 1"], []
        if sekolah_id is not None:
            s.append("l.sekolah_id = ?")
            arg.append(sekolah_id)
        if aksi:
            s.append("l.aksi = ?")
            arg.append(aksi)
        if q:
            s.append("(l.email LIKE ? OR l.rincian LIKE ? OR l.ip LIKE ?)")
            arg += [f"%{q}%"] * 3
        if sejak is not None:
            s.append("l.waktu >= ?")
            arg.append(float(sejak))
        if sampai is not None:
            s.append("l.waktu < ?")
            arg.append(float(sampai))
        return " AND ".join(s), arg

    def daftar(self, limit: int = 100, offset: int = 0, sekolah_id=None, aksi=None, q=None, sejak=None, sampai=None) -> dict:
        limit, offset = max(1, min(int(limit), 1000)), max(0, int(offset))
        syarat, arg = self._syarat(sekolah_id, aksi, (q or "").strip()[:60] or None, sejak, sampai)
        with self.t._lock:
            total = self.t._db.execute(f"SELECT count(*) FROM log_aktivitas l WHERE {syarat}", arg).fetchone()[0]
            rows = self.t._db.execute(
                "SELECT l.id, l.waktu, l.pengguna_id, l.sekolah_id, s.nama AS sekolah, l.email, l.aksi, l.rincian, l.ip, l.agen "
                f"FROM log_aktivitas l LEFT JOIN sekolah s ON s.id = l.sekolah_id WHERE {syarat} ORDER BY l.waktu DESC, l.id DESC LIMIT ? OFFSET ?",
                (*arg, limit, offset)).fetchall()
            aksi_ada = [r[0] for r in self.t._db.execute("SELECT DISTINCT aksi FROM log_aktivitas ORDER BY aksi")]
        baris = []
        for r in rows:
            d = dict(r)
            d["perangkat"], d["browser"], d["sistem"] = baca_agen(d.pop("agen"))
            baris.append(d)
        return {"total": total, "baris": baris, "aksi": aksi_ada}

    def untuk_ekspor(self, **kw) -> list[dict]:
        return self.daftar(limit=1000, **kw)["baris"]

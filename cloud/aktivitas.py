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
RENTANG = {"hari_ini": ("Hari ini", 1), "7h": ("7 hari", 7), "30h": ("30 hari", 30), "90h": ("90 hari", 90)}
AKSI_SESI = ("masuk", "masuk_gagal", "masuk_ditolak", "keluar")        # sisanya dihitung sebagai "perubahan"
NAMA_HARI = ["Min", "Sen", "Sel", "Rab", "Kam", "Jum", "Sab"]


def awal_hari_wib(ts: float, off: int = WIB) -> float:
    return ((int(ts) + off) // HARI) * HARI - off


def selisih_zona(zona: str, ts: float) -> int:
    """Selisih detik zona waktu `zona` (nama IANA) terhadap UTC pada saat ts; zona tak dikenal memakai WIB."""
    try:
        from datetime import datetime
        from zoneinfo import ZoneInfo
        return int(datetime.fromtimestamp(ts, ZoneInfo(zona)).utcoffset().total_seconds())
    except Exception:                                         # noqa: BLE001
        return WIB


def rentang(kunci: str, sekarang: float, off: int = WIB) -> dict:
    nama, hari = RENTANG.get(kunci, RENTANG["7h"])
    akhir = awal_hari_wib(sekarang, off) + HARI               # sampai akhir hari ini menurut zona pemirsa
    awal = akhir - hari * HARI
    return {"kunci": kunci if kunci in RENTANG else "7h", "nama": nama, "hari": hari, "dari": awal, "sampai": akhir,
            "dari_lalu": awal - hari * HARI, "sampai_lalu": awal}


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

    # ---- analitik ----
    def _scalar(self, sql: str, arg: tuple) -> int:
        with self.t._lock:
            return int(self.t._db.execute(sql, arg).fetchone()[0] or 0)

    def _kpi(self, a: float, b: float) -> dict:
        with self.t._lock:
            db = self.t._db
            kj = db.execute("SELECT count(*) n, coalesce(sum(tanda='benar'),0) b, coalesce(sum(tanda='keliru'),0) k, coalesce(sum(tanda='tindak'),0) t "
                            "FROM kejadian WHERE waktu >= ? AND waktu < ?", (a, b)).fetchone()
            login = db.execute("SELECT count(*) FROM log_aktivitas WHERE aksi = 'masuk' AND waktu >= ? AND waktu < ?", (a, b)).fetchone()[0]
            gagal = db.execute("SELECT count(*) FROM log_aktivitas WHERE aksi IN ('masuk_gagal','masuk_ditolak') AND waktu >= ? AND waktu < ?",
                               (a, b)).fetchone()[0]
            peng = db.execute("SELECT count(DISTINCT pengguna_id) FROM log_aktivitas WHERE aksi = 'masuk' AND waktu >= ? AND waktu < ?",
                              (a, b)).fetchone()[0]
            sek = db.execute("SELECT count(*) FROM (SELECT sekolah_id FROM kejadian WHERE waktu >= ?1 AND waktu < ?2 "
                             "UNION SELECT sekolah_id FROM log_aktivitas WHERE aksi = 'masuk' AND sekolah_id IS NOT NULL AND waktu >= ?1 AND waktu < ?2)",
                             (a, b)).fetchone()[0]
            ubah = db.execute("SELECT count(*) FROM log_aktivitas WHERE aksi NOT IN ('masuk','masuk_gagal','masuk_ditolak','keluar') "
                              "AND waktu >= ? AND waktu < ?", (a, b)).fetchone()[0]
            nilai = db.execute("SELECT count(*) FROM penilaian_ai WHERE waktu >= ? AND waktu < ?", (a, b)).fetchone()[0]
        diperiksa = kj["b"] + kj["k"]
        return {"kejadian": kj["n"], "benar": kj["b"], "keliru": kj["k"], "tindak": kj["t"], "belum_diperiksa": kj["n"] - diperiksa - kj["t"],
                "akurasi": round(kj["b"] / diperiksa * 100, 1) if diperiksa else None, "login": login, "login_gagal": gagal,
                "pengguna_aktif": peng, "sekolah_aktif": sek, "perubahan": ubah, "pemeriksaan_lanjutan": nilai}

    def mode_kamera(self, a: float, b: float, off: int = WIB) -> dict:
        """Berapa lama kamera dinilai penuh dan hemat pada [a, b), menurut hari, alasan, dan kamera. Dihitung dari rekaman perubahan mode;
        selang tanpa denyut lebih dari 6 menit dianggap sesi sudah hilang (tidak dihitung)."""
        batas_denyut = 360.0
        sekarang = self.t._now()
        with self.t._lock:
            rows = self.t._db.execute("SELECT sekolah_id, kamera, nama, waktu, mode, alasan FROM mode_kamera WHERE waktu >= ? AND waktu < ? "
                                      "ORDER BY sekolah_id, kamera, waktu", (a - batas_denyut, b)).fetchall()
            nama_akun = {r[0]: r[1] for r in self.t._db.execute("SELECT id, nama FROM sekolah")}
        per_hari: dict[str, dict] = {}
        per_alasan: dict[tuple[str, str], float] = {}
        per_kamera: dict[tuple[int, str], dict] = {}
        total = {"penuh": 0.0, "hemat": 0.0}
        oleh: dict[tuple[int, str], list] = {}
        for r in rows:
            oleh.setdefault((r["sekolah_id"], r["kamera"]), []).append(r)
        for (sid, kam), daftar in oleh.items():
            for i, r in enumerate(daftar):
                if r["mode"] == "mati":
                    continue
                akhir = daftar[i + 1]["waktu"] if i + 1 < len(daftar) else sekarang
                akhir = min(akhir, r["waktu"] + batas_denyut, b)
                mulai = max(r["waktu"], a)
                if akhir <= mulai:
                    continue
                d = mulai
                while d < akhir:                                          # dipecah per hari menurut zona pemirsa
                    batas_hari = awal_hari_wib(d, off) + HARI
                    potong = min(akhir, batas_hari)
                    hari = _tanggal(d, off)
                    h = per_hari.setdefault(hari, {"hari": hari, "penuh_s": 0.0, "hemat_s": 0.0})
                    h[r["mode"] + "_s"] += potong - d
                    d = potong
                durasi = akhir - mulai
                total[r["mode"]] += durasi
                per_alasan[(r["mode"], r["alasan"])] = per_alasan.get((r["mode"], r["alasan"]), 0.0) + durasi
                k = per_kamera.setdefault((sid, kam), {"akun": nama_akun.get(sid, ""), "kamera": r["nama"] or kam, "penuh_s": 0.0, "hemat_s": 0.0})
                k[r["mode"] + "_s"] += durasi
        bulat = lambda x: round(x)                                         # noqa: E731
        return {"penuh_s": bulat(total["penuh"]), "hemat_s": bulat(total["hemat"]), "ada_data": bool(rows),
                "per_alasan": sorted(({"mode": m, "alasan": al, "s": bulat(s)} for (m, al), s in per_alasan.items()), key=lambda x: -x["s"]),
                "per_hari": [{**h, "penuh_s": bulat(h["penuh_s"]), "hemat_s": bulat(h["hemat_s"])} for h in sorted(per_hari.values(), key=lambda h: h["hari"])],
                "per_kamera": sorted(({**k, "penuh_s": bulat(k["penuh_s"]), "hemat_s": bulat(k["hemat_s"])} for k in per_kamera.values()),
                                     key=lambda k: -(k["penuh_s"] + k["hemat_s"]))[:10]}

    def analitik(self, kunci: str = "7h", kamera_aktif: int = 0, zona: str = "Asia/Jakarta") -> dict:
        t = self.t
        sekarang = t._now()
        off = selisih_zona(zona, sekarang)
        r = rentang(kunci, sekarang, off)
        from .store import zona_sah
        r["zona"] = zona if zona_sah(zona) else "Asia/Jakarta"
        a, b = r["dari"], r["sampai"]
        kini, lalu = self._kpi(a, b), self._kpi(r["dari_lalu"], r["sampai_lalu"])
        with t._lock:
            db = t._db
            tren_kj = {x[0]: x[1] for x in db.execute(
                "SELECT strftime('%Y-%m-%d', waktu + ?, 'unixepoch') d, count(*) FROM kejadian WHERE waktu >= ? AND waktu < ? GROUP BY d", (off, a, b))}
            tren_login = {x[0]: x[1] for x in db.execute(
                "SELECT strftime('%Y-%m-%d', waktu + ?, 'unixepoch') d, count(*) FROM log_aktivitas WHERE aksi = 'masuk' AND waktu >= ? AND waktu < ? GROUP BY d",
                (off, a, b))}
            per_jenis = [dict(x) for x in db.execute(
                "SELECT jenis, count(*) n, coalesce(sum(tanda='benar'),0) benar, coalesce(sum(tanda='keliru'),0) keliru FROM kejadian "
                "WHERE waktu >= ? AND waktu < ? GROUP BY jenis ORDER BY n DESC", (a, b))]
            jam = [0] * 24
            heat = [[0] * 24 for _ in range(7)]
            for h, w, n in db.execute(
                    "SELECT CAST(strftime('%H', waktu + ?, 'unixepoch') AS INTEGER), CAST(strftime('%w', waktu + ?, 'unixepoch') AS INTEGER), count(*) "
                    "FROM kejadian WHERE waktu >= ? AND waktu < ? GROUP BY 1, 2", (off, off, a, b)):
                jam[h] += n
                heat[w][h] += n
            top = [dict(x) for x in db.execute(
                "SELECT s.id, s.nama, count(k.id) kejadian, coalesce(sum(k.tanda='benar'),0) benar, coalesce(sum(k.tanda='keliru'),0) keliru, "
                "(SELECT count(*) FROM log_aktivitas l WHERE l.sekolah_id = s.id AND l.aksi = 'masuk' AND l.waktu >= ?1 AND l.waktu < ?2) login "
                "FROM sekolah s LEFT JOIN kejadian k ON k.sekolah_id = s.id AND k.waktu >= ?1 AND k.waktu < ?2 "
                "GROUP BY s.id ORDER BY kejadian DESC, login DESC LIMIT 10", (a, b))]
            aktif = [dict(x) for x in db.execute(
                "SELECT p.id, p.email, p.nama, p.peran, p.super, s.nama AS sekolah, max(x.terakhir) terakhir FROM sesi x "
                "JOIN pengguna p ON p.id = x.pengguna_id JOIN sekolah s ON s.id = p.sekolah_id WHERE x.terakhir >= ? GROUP BY p.id "
                "ORDER BY terakhir DESC LIMIT 30", (sekarang - SEDANG_AKTIF_S,))]
            logins = db.execute("SELECT l.pengguna_id, l.ip, l.agen, l.waktu, p.dibuat, p.peran, p.super FROM log_aktivitas l "
                                "LEFT JOIN pengguna p ON p.id = l.pengguna_id WHERE l.aksi = 'masuk' AND l.waktu >= ? AND l.waktu < ? "
                                "ORDER BY l.waktu DESC LIMIT 5000", (a, b)).fetchall()
            per_aksi = [dict(x) for x in db.execute(
                "SELECT aksi, count(*) n FROM log_aktivitas WHERE waktu >= ? AND waktu < ? GROUP BY aksi ORDER BY n DESC LIMIT 12", (a, b))]
            nilai = [dict(x) for x in db.execute(
                "SELECT ai AS label, count(*) n FROM penilaian_ai WHERE waktu >= ? AND waktu < ? GROUP BY ai ORDER BY n DESC", (a, b))]
            pemicu = [dict(x) for x in db.execute(
                "SELECT pemicu, count(*) n, coalesce(sum(ai IN ('kekerasan','jatuh')), 0) terbukti, coalesce(sum(ai = 'bukan'), 0) bukan, "
                "coalesce(sum(ai IN ('tidak_yakin','galat')), 0) ragu FROM penilaian_ai WHERE waktu >= ? AND waktu < ? AND pemicu NOT LIKE 'suara%' "
                "GROUP BY pemicu ORDER BY n DESC", (a, b))]
            nilai_penyedia = [dict(x) for x in db.execute(
                "SELECT penyedia, count(*) n, round(avg(detik), 1) rata_detik, coalesce(sum(ai = 'galat'), 0) galat FROM penilaian_ai "
                "WHERE waktu >= ? AND waktu < ? AND penyedia != '' GROUP BY penyedia ORDER BY n DESC", (a, b))]
            total = {
                "akun": db.execute("SELECT count(*) FROM sekolah").fetchone()[0],
                "akun_nonaktif": db.execute("SELECT count(*) FROM sekolah WHERE aktif = 0").fetchone()[0],
                "pengguna": db.execute("SELECT count(*) FROM pengguna").fetchone()[0],
                "superadmin": db.execute("SELECT count(*) FROM pengguna WHERE super = 1").fetchone()[0],
                "admin_sekolah": db.execute("SELECT count(*) FROM pengguna WHERE peran = 'admin' AND super = 0").fetchone()[0],
                "guru": db.execute("SELECT count(*) FROM pengguna WHERE peran = 'guru' AND super = 0").fetchone()[0],
                "pengguna_nonaktif": db.execute("SELECT count(*) FROM pengguna WHERE aktif = 0").fetchone()[0],
                "perangkat": db.execute("SELECT count(*) FROM perangkat WHERE dicabut = 0 AND token_hash NOT LIKE 'browser:%'").fetchone()[0],
                "perangkat_hidup": db.execute("SELECT count(*) FROM perangkat WHERE dicabut = 0 AND terakhir >= ?",
                                              (sekarang - SEDANG_AKTIF_S,)).fetchone()[0],
                "grup": db.execute("SELECT count(*) FROM grup").fetchone()[0],
                "kejadian": db.execute("SELECT count(*) FROM kejadian").fetchone()[0],
            }
        hari_daftar = []
        d = a
        while d < b:
            kunci_hari = _tanggal(d, off)
            hari_daftar.append({"hari": kunci_hari, "kejadian": tren_kj.get(kunci_hari, 0), "login": tren_login.get(kunci_hari, 0)})
            d += HARI
        perangkat, browser, sistem, ip_hitung = {}, {}, {}, {}
        baru, kembali, per_peran = set(), set(), {}
        for l in logins:
            p, br, os_ = baca_agen(l["agen"])
            perangkat[p] = perangkat.get(p, 0) + 1
            browser[br] = browser.get(br, 0) + 1
            sistem[os_] = sistem.get(os_, 0) + 1
            if l["ip"]:
                e = ip_hitung.setdefault(l["ip"], {"ip": l["ip"], "login": 0, "terakhir": 0.0, "pengguna": set(), "perangkat": p, "browser": br, "sistem": os_})
                e["login"] += 1
                e["terakhir"] = max(e["terakhir"], l["waktu"])
                e["pengguna"].add(l["pengguna_id"])
            if l["pengguna_id"] is not None:
                (baru if (l["dibuat"] or 0) >= a else kembali).add(l["pengguna_id"])
                label = "superadmin" if l["super"] else ("admin_sekolah" if l["peran"] == "admin" else "guru")
                per_peran[label] = per_peran.get(label, 0) + 1
        ip_teratas = sorted(({**e, "pengguna": len(e["pengguna"])} for e in ip_hitung.values()), key=lambda e: -e["login"])[:10]
        urut = lambda dct: [{"nama": k, "n": v} for k, v in sorted(dct.items(), key=lambda kv: -kv[1])]       # noqa: E731
        return {"ok": True, "rentang": r, "kini": kini, "lalu": lalu, "tren": hari_daftar, "per_jenis": per_jenis, "jam": jam, "heat": heat,
                "nama_hari": NAMA_HARI, "top_akun": top, "sedang_aktif": [{**x, "super": bool(x["super"])} for x in aktif],
                "perangkat": urut(perangkat), "browser": urut(browser), "sistem": urut(sistem), "ip_teratas": ip_teratas,
                "pengguna_baru": len(baru - kembali), "pengguna_kembali": len(kembali), "per_peran": urut(per_peran), "per_aksi": per_aksi,
                "pemeriksaan_lanjutan": {"per_label": nilai, "per_penyedia": nilai_penyedia}, "pemicu": pemicu,
                "mode": self.mode_kamera(a, b, off), "total": total, "kamera_aktif": kamera_aktif}


def _tanggal(ts: float, off: int = WIB) -> str:
    import time
    return time.strftime("%Y-%m-%d", time.gmtime(ts + off))

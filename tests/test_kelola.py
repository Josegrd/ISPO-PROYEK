"""Tiga tingkat hak (superadmin, admin sekolah, guru), pengelolaan pengguna dan akun, log aktivitas, dan analitik superadmin."""
import pytest
from fastapi.testclient import TestClient

from cloud.app import create_app
from cloud.store import CloudError, Toko

SANDI = "sandi-panjang-123"
UA_HP = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Mobile Safari/604.1"


@pytest.fixture()
def dunia(tmp_path):
    t = Toko(tmp_path / "c.db")
    t.daftar_sekolah("Pusat", "super@x.id", SANDI)
    t.jadikan_superadmin("super@x.id")
    t.daftar_sekolah("SMP 1", "admin1@x.id", SANDI)
    t.daftar_sekolah("SMP 2", "admin2@x.id", SANDI)
    c = TestClient(create_app(t, kode_daftar="kode"))

    def masuk(email, sandi=SANDI):
        r = c.post("/api/masuk", json={"email": email, "sandi": sandi}, headers={"user-agent": UA_HP})
        return {"authorization": "Bearer " + r.json()["token"]} if r.status_code == 200 else None
    return t, c, masuk


def tambah_guru(c, h, email="guru@x.id", **kw):
    return c.post("/api/pengguna", json={"email": email, "nama": "Bu Ani", "sandi": SANDI, **kw}, headers=h)


def test_admin_sekolah_mengelola_guru_di_sekolahnya_dan_guru_hanya_membuka(dunia):
    t, c, masuk = dunia
    a1 = masuk("admin1@x.id")
    assert tambah_guru(c, a1).status_code == 201
    g = masuk("guru@x.id")
    assert g is not None
    assert c.get("/api/saya", headers=g).json()["tingkat"] == "guru"
    # guru: tidak ada hak mengubah apa pun
    assert c.get("/api/pengguna", headers=g).status_code == 403
    assert c.post("/api/pengguna", json={"email": "z@x.id", "sandi": SANDI}, headers=g).status_code == 403
    assert c.post("/api/sekolah/alarm", json={"otomatis": True}, headers=g).status_code == 403
    assert c.post("/api/perangkat/1/cabut", headers=g).status_code == 403
    assert c.get("/api/super", headers=g).status_code == 403
    # admin sekolah: bukan superadmin
    assert c.get("/api/super", headers=a1).status_code == 403
    assert c.get("/api/saya", headers=a1).json()["tingkat"] == "admin_sekolah"


def test_admin_sekolah_tidak_bisa_menyentuh_pengguna_sekolah_lain(dunia):
    t, c, masuk = dunia
    a1, a2 = masuk("admin1@x.id"), masuk("admin2@x.id")
    tambah_guru(c, a2, "guru2@x.id")
    id_guru2 = next(u["id"] for u in t.kelola.daftar_pengguna() if u["email"] == "guru2@x.id")
    for jalur, badan in (("ubah", {"nama": "x"}), ("sandi", {"sandi": SANDI + "x"}), ("hapus", {})):
        assert c.post(f"/api/pengguna/{id_guru2}/{jalur}", json=badan, headers=a1).status_code == 400
    assert [u["email"] for u in c.get("/api/pengguna", headers=a1).json()["pengguna"]] == ["admin1@x.id"]
    assert c.get("/api/saya", headers=masuk("guru2@x.id")).status_code == 200      # tidak terganggu


def test_admin_tidak_bisa_mengubah_diri_sendiri_dan_sekolah_wajib_punya_admin(dunia):
    t, c, masuk = dunia
    a1 = masuk("admin1@x.id")
    saya = c.get("/api/pengguna", headers=a1).json()["saya"]
    assert c.post(f"/api/pengguna/{saya}/hapus", headers=a1).status_code == 400
    assert c.post(f"/api/pengguna/{saya}/ubah", json={"aktif": False}, headers=a1).status_code == 400
    assert c.post(f"/api/pengguna/{saya}/ubah", json={"peran": "guru"}, headers=a1).status_code == 400
    with pytest.raises(CloudError):                                        # satu-satunya admin tidak boleh dilepas lewat jalur mana pun
        t.kelola.ubah_pengguna(saya, peran="guru")
    with pytest.raises(CloudError):
        t.kelola.hapus_pengguna(saya)


def test_nonaktifkan_pengguna_memutus_sesi_dan_menolak_masuk(dunia):
    t, c, masuk = dunia
    a1 = masuk("admin1@x.id")
    tambah_guru(c, a1)
    g = masuk("guru@x.id")
    gid = next(u["id"] for u in t.kelola.daftar_pengguna() if u["email"] == "guru@x.id")
    assert c.post(f"/api/pengguna/{gid}/ubah", json={"aktif": False}, headers=a1).json()["ok"]
    assert c.get("/api/saya", headers=g).status_code == 401                # sesi lama langsung mati
    assert masuk("guru@x.id") is None                                      # tidak bisa masuk lagi
    assert c.post(f"/api/pengguna/{gid}/ubah", json={"aktif": True}, headers=a1).json()["ok"]
    assert masuk("guru@x.id") is not None


def test_superadmin_bisa_semuanya_dan_superadmin_tidak_bisa_diubah_lewat_web(dunia):
    t, c, masuk = dunia
    s = masuk("super@x.id")
    r = c.post("/api/super/pengguna", json={"sekolah_id": 2, "email": "adm2b@x.id", "nama": "B", "sandi": SANDI, "peran": "admin"}, headers=s)
    assert r.status_code == 201
    daftar = c.get("/api/super/pengguna", headers=s).json()["pengguna"]
    assert {u["label"] for u in daftar} == {"superadmin", "admin_sekolah"}
    sid = next(u["id"] for u in daftar if u["email"] == "super@x.id")
    assert c.post(f"/api/super/pengguna/{sid}/hapus", headers=s).status_code == 400             # dirinya sendiri
    adm = next(u["id"] for u in daftar if u["email"] == "adm2b@x.id")
    assert c.post(f"/api/super/pengguna/{adm}/ubah", json={"peran": "guru", "nama": "Baru"}, headers=s).json()["ok"]
    assert c.post(f"/api/super/pengguna/{adm}/ubah", json={"pindah_ke": 3}, headers=s).json()["ok"]
    # akun superadmin lain tidak bisa disentuh lewat web, bahkan oleh superadmin
    t.daftar_sekolah("Pusat 2", "super2@x.id", SANDI)
    t.jadikan_superadmin("super2@x.id")
    s2 = next(u["id"] for u in t.kelola.daftar_pengguna() if u["email"] == "super2@x.id")
    assert c.post(f"/api/super/pengguna/{s2}/ubah", json={"aktif": False}, headers=s).status_code == 400
    # hak superadmin tidak bisa diberikan lewat peran
    assert c.post(f"/api/super/pengguna/{adm}/ubah", json={"peran": "super"}, headers=s).status_code == 400


def test_nonaktifkan_dan_hapus_akun_sekolah(dunia):
    t, c, masuk = dunia
    s, a1 = masuk("super@x.id"), masuk("admin1@x.id")
    assert c.post("/api/super/akun/2/ubah", json={"aktif": False}, headers=s).json()["ok"]
    assert c.get("/api/saya", headers=a1).status_code == 401
    assert masuk("admin1@x.id") is None
    assert next(a for a in c.get("/api/super", headers=s).json()["akun"] if a["id"] == 2)["aktif"] is False
    assert c.post("/api/super/akun/2/hapus", json={"konfirmasi": "salah"}, headers=s).status_code == 400   # nama harus diketik persis
    assert c.post("/api/super/akun/1/hapus", json={"konfirmasi": "Pusat"}, headers=s).status_code == 400    # akun sendiri
    assert c.post("/api/super/akun/2/hapus", json={"konfirmasi": "SMP 1"}, headers=s).json()["ok"]
    assert [a["nama"] for a in t.daftar_akun()] == ["Pusat", "SMP 2"]
    assert masuk("admin1@x.id") is None


def test_ganti_sandi_sendiri(dunia):
    t, c, masuk = dunia
    a1 = masuk("admin1@x.id")
    lain = masuk("admin1@x.id")
    assert c.post("/api/saya/sandi", json={"lama": "salah-salah", "baru": SANDI + "2"}, headers=a1).status_code == 400
    assert c.post("/api/saya/sandi", json={"lama": SANDI, "baru": "pendek"}, headers=a1).status_code == 400
    assert c.post("/api/saya/sandi", json={"lama": SANDI, "baru": SANDI + "2"}, headers=a1).json()["ok"]
    assert c.get("/api/saya", headers=a1).status_code == 200               # sesi yang dipakai tetap hidup
    assert c.get("/api/saya", headers=lain).status_code == 401             # perangkat lain harus masuk ulang
    assert masuk("admin1@x.id", SANDI) is None and masuk("admin1@x.id", SANDI + "2") is not None


def test_log_aktivitas_mencatat_siapa_melakukan_apa_dan_dari_mana(dunia):
    t, c, masuk = dunia
    s, a1 = masuk("super@x.id"), masuk("admin1@x.id")
    assert masuk("admin1@x.id", "sandi-salah-sekali") is None
    c.post("/api/sekolah/alarm", json={"otomatis": True}, headers=a1)
    tambah_guru(c, a1)
    c.post("/api/keluar", headers=a1)
    log = c.get("/api/super/log?limit=100", headers=s).json()
    aksi = [b["aksi"] for b in log["baris"]]
    for ada in ("masuk", "masuk_gagal", "sekolah_alarm", "pengguna_tambah", "keluar"):
        assert ada in aksi, ada
    masuk_baris = next(b for b in log["baris"] if b["aksi"] == "masuk" and b["email"] == "admin1@x.id")
    assert (masuk_baris["perangkat"], masuk_baris["browser"], masuk_baris["sistem"]) == ("HP", "Safari", "iOS")
    assert masuk_baris["sekolah"] == "SMP 1"
    # saringan
    assert {b["aksi"] for b in c.get("/api/super/log?aksi=masuk_gagal", headers=s).json()["baris"]} == {"masuk_gagal"}
    assert all("admin1" in b["email"] for b in c.get("/api/super/log?q=admin1", headers=s).json()["baris"])
    assert c.get("/api/super/log", headers=masuk("admin1@x.id")).status_code == 403                 # hanya superadmin
    csv = c.get("/api/super/log.csv", headers=s)
    assert csv.status_code == 200 and csv.text.splitlines()[0].startswith("waktu,email,akun,aksi")
    assert "sandi-salah" not in csv.text and SANDI not in c.get("/api/super/log", headers=s).text   # sandi tidak pernah dicatat


def test_ekspor_csv_menetralkan_sel_yang_dibaca_spreadsheet_sebagai_rumus(dunia):
    t, c, masuk = dunia
    s = masuk("super@x.id")
    t.aktivitas.catat("akun_ubah", None, 2, "x@y.id", "=HYPERLINK(\"http://jahat\")")
    isi = c.get("/api/super/log.csv", headers=s).text
    assert "'=HYPERLINK" in isi and ",=HYPERLINK" not in isi


def test_analitik_superadmin(dunia):
    t, c, masuk = dunia
    s, a1 = masuk("super@x.id"), masuk("admin1@x.id")
    tambah_guru(c, a1)
    d = c.get("/api/super/analitik?rentang=7h", headers=s).json()
    assert d["ok"] and d["rentang"]["hari"] == 7 and len(d["tren"]) == 7
    assert d["kini"]["login"] >= 2 and d["kini"]["pengguna_aktif"] >= 2
    assert d["total"]["guru"] == 1 and d["total"]["superadmin"] == 1 and d["total"]["akun"] == 3
    assert any(x["nama"] == "HP" for x in d["perangkat"]) and len(d["heat"]) == 7 and len(d["jam"]) == 24
    assert {u["email"] for u in d["sedang_aktif"]} >= {"super@x.id", "admin1@x.id"}
    assert c.get("/api/super/analitik?rentang=ngawur", headers=s).json()["rentang"]["kunci"] == "7h"      # rentang tak dikenal: bawaan
    assert c.get("/api/super/analitik", headers=a1).status_code == 403


def test_analitik_menghitung_kejadian_dan_akurasi(dunia):
    t, c, masuk = dunia
    s = masuk("super@x.id")
    dev = t.perangkat_browser(2)
    now = t._now()
    for i, (jenis, tanda) in enumerate([("jatuh", "benar"), ("kekerasan", "benar"), ("kekerasan", "keliru"), ("kerumunan", "")]):
        t.simpan_kejadian(dev, {"id": f"k{i}", "waktu": now - 60 * i, "jenis": jenis, "tanda": tanda})
    d = c.get("/api/super/analitik?rentang=hari_ini", headers=s).json()
    assert d["kini"]["kejadian"] == 4 and d["kini"]["benar"] == 2 and d["kini"]["keliru"] == 1 and d["kini"]["belum_diperiksa"] == 1
    assert d["kini"]["akurasi"] == 66.7
    assert {j["jenis"]: j["n"] for j in d["per_jenis"]} == {"kekerasan": 2, "jatuh": 1, "kerumunan": 1}
    assert d["top_akun"][0]["nama"] == "SMP 1" and d["top_akun"][0]["kejadian"] == 4

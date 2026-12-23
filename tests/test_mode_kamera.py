"""Rekaman mode kamera (penuh/hemat dan alasannya), hitungan durasinya di analitik, statistik pemicu, dan penerima WhatsApp akun aktif."""
import pytest
from fastapi.testclient import TestClient

from cloud.app import create_app
from cloud.pemicu_sensor import KOSONG_HEMAT_S, TENANG_HEMAT_S, PemicuSensor, StatusSensor
from cloud.sesi_kamera import SesiKamera
from cloud.store import Toko

SANDI = "sandi-panjang-123"
K = "sensor:1:0"


def tenang(status, sid, t):
    status.catat(sid, K, {"tingkat": "tenang", "skor": 0.1, "paket": 20, "rssi": -50}, t)


def test_alasan_mode_kamera():
    st = StatusSensor()
    p = PemicuSensor(st, 1, [K], hemat=True)
    assert p.mode(0.0, 2, False) == (False, "ada_orang")                    # ada objek di sekitar: laju penuh
    assert p.mode(1.0, 0, True) == (False, "alarm")
    tenang(st, 1, 1.0)
    assert p.mode(2.0, 0, False) == (False, "menunggu_sepi")               # sepi tetapi belum cukup lama
    for t in range(3, int(TENANG_HEMAT_S + KOSONG_HEMAT_S) + 5):
        tenang(st, 1, float(t))
        hasil = p.mode(float(t), 0, False)
    assert hasil == (True, "sepi")
    st.catat(1, K, {"tingkat": "ada_gerak", "skor": 9.0, "paket": 20, "rssi": -50}, 80.0)
    assert p.mode(80.5, 0, False) == (False, "gerak_sensor")
    tenang(st, 1, 99.0)                                                      # gerak sudah reda (lebih dari 10 dtk lalu)
    assert PemicuSensor(st, 1, [K], hemat=False).mode(100.0, 0, False) == (False, "hemat_mati")
    assert PemicuSensor(StatusSensor(), 1, [K], hemat=True).mode(5.0, 0, False)[1] == "sensor_tak_pasti"     # sensor hilang: laju penuh


class TokoPalsu:
    def __init__(self):
        self.baris = []

    def catat_mode(self, sid, kamera, nama, mode, alasan):
        self.baris.append((mode, alasan))


def sesi_kosong(toko):
    s = object.__new__(SesiKamera)
    s.toko, s.perangkat, s.kamera = toko, {"sekolah_id": 1}, ("browser", "Kamera browser")
    return s


def test_perubahan_mode_dijarangkan_dan_denyut_menandai_sesi_hidup():
    toko = TokoPalsu()
    s = sesi_kosong(toko)
    s._catat_mode(0.0, False, "ada_orang")
    s._catat_mode(1.0, True, "sepi")                       # berubah, tetapi baru 1 dtk: ditahan
    assert toko.baris == [("penuh", "ada_orang")]
    s._catat_mode(6.0, True, "sepi")                       # sudah 6 dtk: dicatat
    s._catat_mode(7.0, True, "sepi")                       # tidak berubah: tidak dicatat
    assert toko.baris[-1] == ("hemat", "sepi") and len(toko.baris) == 2
    s._catat_mode(400.0, True, "sepi")                     # denyut tiap 5 menit
    assert len(toko.baris) == 3
    s._catat_mode(401.0, False, "", paksa_mati=True)       # sesi selesai
    assert toko.baris[-1] == ("mati", "sesi_selesai")


@pytest.fixture()
def dunia(tmp_path):
    jam = [1_000_000.0]
    t = Toko(tmp_path / "c.db", clock=lambda: jam[0])
    t.daftar_sekolah("Pusat", "super@x.id", SANDI)
    t.jadikan_superadmin("super@x.id")
    t.daftar_sekolah("SMP 1", "admin1@x.id", SANDI)
    return t, jam


def test_durasi_mode_per_alasan_dan_denyut_putus(dunia):
    t, jam = dunia
    awal = jam[0] - 3600

    def catat(detik, mode, alasan):
        jam[0] = awal + detik
        t.catat_mode(2, "browser", "Kamera A", mode, alasan)
    catat(0, "penuh", "ada_orang")
    catat(300, "penuh", "ada_orang")             # denyut
    catat(600, "hemat", "sepi")                  # 10 menit penuh
    catat(900, "hemat", "sepi")                  # denyut
    catat(1200, "hemat", "sepi")
    catat(1500, "penuh", "gerak_sensor")         # 15 menit hemat sejak 600
    catat(1800, "mati", "sesi_selesai")          # 5 menit penuh
    jam[0] = awal + 3600
    m = t.aktivitas.mode_kamera(awal - 10, jam[0] + 10)
    assert m["ada_data"] and m["penuh_s"] == 600 + 300 and m["hemat_s"] == 900
    alasan = {(x["mode"], x["alasan"]): x["s"] for x in m["per_alasan"]}
    assert alasan == {("penuh", "ada_orang"): 600, ("hemat", "sepi"): 900, ("penuh", "gerak_sensor"): 300}
    assert m["per_kamera"][0]["kamera"] == "Kamera A" and m["per_kamera"][0]["akun"] == "SMP 1"
    assert sum(h["penuh_s"] + h["hemat_s"] for h in m["per_hari"]) == 1800
    # sesi hilang tanpa "mati": selang tanpa denyut >6 menit tidak dihitung
    jam[0] = awal + 4000
    t.catat_mode(2, "kamera-b", "B", "penuh", "ada_orang")
    jam[0] = awal + 9000
    m2 = t.aktivitas.mode_kamera(awal + 3900, awal + 9100)
    assert m2["penuh_s"] == 360


def test_analitik_memuat_mode_dan_pemicu(dunia):
    t, jam = dunia
    c = TestClient(create_app(t, kode_daftar="k"))
    s = {"authorization": "Bearer " + c.post("/api/masuk", json={"email": "super@x.id", "sandi": SANDI}).json()["token"]}
    t.catat_mode(2, "browser", "Kamera A", "penuh", "ada_orang")
    jam[0] += 120
    for pemicu, ai in (("sensor", "kekerasan"), ("sensor", "bukan"), ("sensor", "bukan"), ("calon", "kekerasan")):
        t.catat_penilaian_ai(2, "browser", jam[0], pemicu, "bukan", 0.2, ai, 0.9)
    d = c.get("/api/super/analitik?rentang=hari_ini", headers=s).json()
    assert d["mode"]["penuh_s"] >= 120 and d["mode"]["per_alasan"][0]["alasan"] == "ada_orang"
    sensor = next(x for x in d["pemicu"] if x["pemicu"] == "sensor")
    assert (sensor["n"], sensor["terbukti"], sensor["bukan"]) == (3, 1, 2)


def test_nomor_whatsapp_per_akun_dan_akun_nonaktif_tidak_menerima(dunia):
    t, jam = dunia
    t.daftar_sekolah("SMP 2", "admin2@x.id", SANDI)
    t.atur_wa(2, ["081111111111"])
    t.atur_wa(3, ["082222222222"])
    assert t.penerima_wa(2) == ["6281111111111"] and t.penerima_wa(3) == ["6282222222222"]       # tiap akun nomornya sendiri
    g = t.buat_grup("Gabungan")["id"]
    t.atur_grup_akun(2, g)
    t.atur_grup_akun(3, g)
    assert t.penerima_wa(2) == ["6281111111111", "6282222222222"]                                   # satu grup: semua nomor anggota
    t.kelola.ubah_akun(3, aktif=False)
    assert t.penerima_wa(2) == ["6281111111111"]                                                    # akun nonaktif tidak ikut


def test_ukuran_pose_dari_env():
    from cloud.pemroses import ukuran_pose
    assert ukuran_pose({}) == 416 and ukuran_pose({"SAHABAT_CLOUD_IMGSZ": "320"}) == 320
    assert ukuran_pose({"SAHABAT_CLOUD_IMGSZ": "999"}) == 416 and ukuran_pose({"SAHABAT_CLOUD_IMGSZ": "x"}) == 416


def test_ukuran_pose_membaca_lingkungan_sungguhan(monkeypatch):
    from cloud.pemroses import ukuran_pose
    monkeypatch.setenv("SAHABAT_CLOUD_IMGSZ", "320")
    assert ukuran_pose() == 320
    monkeypatch.delenv("SAHABAT_CLOUD_IMGSZ")
    assert ukuran_pose() == 416

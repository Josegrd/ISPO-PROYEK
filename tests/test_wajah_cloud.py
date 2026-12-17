"""Pengenalan wajah di layanan cloud: data wajah lewat panel superadmin, klik orang di kamera, nama di Riwayat dan WhatsApp."""
import pytest
from fastapi.testclient import TestClient

from cloud.app import create_app
from cloud.hub import Hub
from cloud.notifikasi import Pemberi
from cloud.pemroses import Kapasitas, pasang_kamera
from cloud.riwayat_web import pasang_riwayat
from cloud.sesi_kamera import SesiKamera, buat_riwayat
from cloud.store import Toko
from cloud.wajah import LayananWajah, MesinOpenCV
from sahabat.config import Config
from sahabat.engine import Engine

from .test_ai_penentu import PENGATURAN, PoseKosong, jpeg as jpeg_kosong
from .test_grup import ORIGIN, SANDI, UNDANGAN, engine_tiruan, masuk
from .test_wajah import BIRU, HIJAU, MERAH, MesinTiruan, foto, jpeg, kerangka


@pytest.fixture
def lingkungan(tmp_path):
    toko = Toko(tmp_path / "cloud.db")
    wajah = LayananWajah(toko, tmp_path / "wajah", MesinTiruan())
    app = create_app(toko, kode_daftar=UNDANGAN, wajah=wajah)
    pasang_kamera(app, toko, tmp_path, buat_engine=engine_tiruan, kapasitas=Kapasitas(6, 3))
    pasang_riwayat(app, toko, app.state.registri)
    with TestClient(app) as c:
        for email, nama in (("super@b.id", "Pusat"), ("a@b.id", "SMP A"), ("b@b.id", "SMP B")):
            c.post("/api/daftar", json={"sekolah": nama, "email": email, "sandi": SANDI, "undangan": UNDANGAN})
        toko.jadikan_superadmin("super@b.id")
        c.cookies.clear()
        yield c, toko, app, wajah
    toko.tutup()


def daftarkan(c, sup, akun, nama, kelas, warna, n=1):
    o = c.post("/api/super/wajah", json={"akun": akun, "nama": nama, "kelas": kelas}, headers=sup).json()["orang"]
    for _ in range(n):
        r = c.post(f"/api/super/wajah/{o['id']}/foto", content=jpeg(foto((warna, 160, 100, 100))),
                   headers={**sup, "Content-Type": "image/jpeg"})
        assert r.json()["ok"], r.json()
    return o


def test_only_the_superadmin_manages_face_data_and_bad_photos_are_refused_with_a_reason(lingkungan):
    c, toko, _, _ = lingkungan
    sup, _ = masuk(c, "super@b.id")
    biasa, _ = masuk(c, "a@b.id")
    assert c.get("/api/super/wajah?akun=2", headers=biasa).status_code == 403
    assert c.post("/api/super/wajah", json={"akun": 2, "nama": "X"}, headers=biasa).status_code == 403
    o = daftarkan(c, sup, 2, "Budi", "7A", MERAH, n=3)
    d = c.get("/api/super/wajah?akun=2", headers=sup).json()
    assert d["tersedia"] is True and [(x["nama"], x["kelas"], x["foto"]) for x in d["orang"]] == [("Budi", "7A", 3)]
    assert c.get(f"/api/super/wajah/{o['id']}/foto/1", headers=sup).headers["content-type"] == "image/jpeg"
    assert c.get(f"/api/super/wajah/{o['id']}/foto/1", headers=biasa).status_code == 403
    lain = c.post("/api/super/wajah", json={"akun": 2, "nama": "Sari", "kelas": "7B"}, headers=sup).json()["orang"]
    r = c.post(f"/api/super/wajah/{lain['id']}/foto", content=jpeg(foto()), headers={**sup, "Content-Type": "image/jpeg"})
    assert r.status_code == 400 and "tidak ditemukan" in r.json()["error"]
    besar = b"\xff" * (4 * 1024 * 1024 + 10)
    assert c.post(f"/api/super/wajah/{lain['id']}/foto", content=besar, headers={**sup, "Content-Type": "image/jpeg"}).status_code == 413
    assert c.post("/api/super/wajah", json={"akun": "2", "nama": "Y"}, headers=sup).status_code == 400
    assert c.post(f"/api/super/wajah/{o['id']}/hapus", json={}, headers=sup).json()["ok"]
    assert c.post(f"/api/super/wajah/{o['id']}/hapus", json={}, headers=sup).status_code == 404


def test_without_model_files_the_panel_says_so(tmp_path):
    toko = Toko(tmp_path / "c.db")
    app = create_app(toko, kode_daftar=UNDANGAN, wajah=LayananWajah(toko, tmp_path / "w", MesinOpenCV(tmp_path / "kosong")))
    with TestClient(app) as c:
        c.post("/api/daftar", json={"sekolah": "S", "email": "super@b.id", "sandi": SANDI, "undangan": UNDANGAN})
        toko.jadikan_superadmin("super@b.id")
        sup, _ = masuk(c, "super@b.id")
        assert c.get("/api/super/wajah?akun=1", headers=sup).json()["tersedia"] is False
        o = c.post("/api/super/wajah", json={"akun": 1, "nama": "Budi"}, headers=sup).json()["orang"]
        r = c.post(f"/api/super/wajah/{o['id']}/foto", content=b"x", headers={**sup, "Content-Type": "image/jpeg"})
        assert "belum terpasang" in r.json()["error"]
    toko.tutup()


def test_a_teacher_clicks_a_person_on_their_camera_and_sees_the_name(lingkungan):
    c, toko, app, _ = lingkungan
    sup, _ = masuk(c, "super@b.id")
    daftarkan(c, sup, 2, "Budi", "7A", MERAH)
    daftarkan(c, sup, 2, "Sari", "7B", HIJAU)
    guru, token = masuk(c, "a@b.id")
    _, token_b = masuk(c, "b@b.id")
    with c.websocket_connect("/ws/kamera", headers=ORIGIN) as kam:
        kam.send_json({"token": token})
        kunci = kam.receive_json()["kunci"]
        sesi = app.state.kamera_suara(2, "")
        kp, conf = kerangka(270, 80)
        sesi.bingkai_terakhir = (jpeg(foto((MERAH, 40, 60, 60), (HIJAU, 40, 250, 60))), [400, 400],
                                 [{"id": 5, "kp": kp, "conf": conf}])
        d = c.post(f"/api/kamera/kenali?kunci={kunci}", json={"id": 5}, headers=guru).json()
        assert (d["nama"], d["kelas"], d["label"]) == ("Sari", "7B", "Sari (7B)")
        assert c.post(f"/api/kamera/kenali?kunci={kunci}", json={"id": 5}, headers=guru).status_code == 429     # terlalu cepat
        orang_lain = {"Authorization": "Bearer " + token_b}
        assert c.post(f"/api/kamera/kenali?kunci={kunci}", json={"id": 5}, headers=orang_lain).status_code == 404  # akun lain
        assert c.post(f"/api/kamera/kenali?kunci={kunci}", json={"id": 5}).status_code == 401


def test_names_seen_at_an_alarm_reach_the_screen_riwayat_and_whatsapp(tmp_path):
    toko = Toko(tmp_path / "s.db")
    toko.daftar_sekolah("SMP 29", "a@b.id", SANDI)
    wajah = LayananWajah(toko, tmp_path / "wajah", MesinTiruan())
    o = wajah.tambah_orang(1, "Budi", "7A")
    wajah.tambah_foto(o["id"], jpeg(foto((MERAH, 160, 100, 100))))
    wajah.tambah_foto(wajah.tambah_orang(1, "Sari", "7B")["id"], jpeg(foto((HIJAU, 160, 100, 100))))
    riwayat = buat_riwayat(tmp_path / "klip", PENGATURAN)

    class AiTiruan:
        menahan = False

        def __init__(self):
            self.alarm = [{"jenis": "kekerasan", "kejadian": "kekerasan", "keyakinan": 0.9, "alasan": "memukul", "model": "x"}]

        def amati(self, *a):
            pass

        def ambil_alarm(self):
            out, self.alarm = self.alarm, []
            return out

        def siap_menerima(self):
            return False

        def ajukan(self, *a):
            return False

        def selesai(self):
            return []

    jam = [100.0]
    mesin = Engine(Config(), None, PoseKosong(), riwayat=riwayat)
    mesin.ai = AiTiruan()
    sesi = SesiKamera(mesin, riwayat, toko, toko.perangkat_browser(1), clock=lambda: jam[0])
    sesi.kenali_wajah = lambda frames: wajah.kenali_kejadian([1], frames)
    gambar = jpeg(foto((MERAH, 40, 30, 30), (BIRU, 40, 200, 200)))
    sesi.proses(gambar)
    jam[0] += 0.5
    st = sesi.proses(gambar)
    assert st["bar"] == "kekerasan" and st["dikenali"] == ["Budi (7A)"]
    assert riwayat.list()[0]["dikenali"] == ["Budi (7A)"]
    pesan = []
    hub = Hub(pada_alarm=lambda sid, jenis, nama, t, *orang: pesan.append(Pemberi.pesan(jenis, nama, t, "", *orang)))
    hub.kamera_muncul(1, "k", "Kelas 7A", "browser")
    hub.status(1, "k", st)
    assert "Terlihat: Budi (7A)" in pesan[0] and "INDIKASI KEKERASAN" in pesan[0]
    riwayat.close()
    toko.tutup()


def test_the_whatsapp_message_without_names_is_unchanged_and_names_are_capped():
    tanpa = Pemberi.pesan("jatuh", "Kelas 7A", 0.0)
    assert "Terlihat" not in tanpa
    banyak = Pemberi.pesan("jatuh", "Kelas 7A", 0.0, "", [f"Siswa {i}" for i in range(9)])
    assert banyak.count("Siswa") == 5

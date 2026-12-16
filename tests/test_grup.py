"""Superadmin, grup akun, dan pemantauan gabungan: anggota satu grup saling melihat kamera dan Riwayat; di luar grup tetap terpisah."""
import pytest
from fastapi.testclient import TestClient

from cloud.admin import jalankan
from cloud.app import create_app
from cloud.lingkup import awali, urai
from cloud.notifikasi import Pemberi
from cloud.pemroses import Kapasitas, pasang_kamera
from cloud.riwayat_web import pasang_riwayat
from cloud.store import CloudError, Toko
from sahabat.config import Config
from sahabat.engine import Engine
from tests.test_riwayat_web import buat_klip

UNDANGAN = "undangan-rahasia-sekolah"
SANDI = "sandi-panjang-1"
ORIGIN = {"origin": "http://testserver"}


class PoseKosong:
    def detect(self, frame):
        return []


def engine_tiruan(riwayat, kamera=("", "")):
    return Engine(Config(), None, PoseKosong(), riwayat=riwayat, kamera=kamera)


@pytest.fixture
def lingkungan(tmp_path):
    toko = Toko(tmp_path / "cloud.db")
    app = create_app(toko, kode_daftar=UNDANGAN)
    pasang_kamera(app, toko, tmp_path, buat_engine=engine_tiruan, kapasitas=Kapasitas(6, 3))
    pasang_riwayat(app, toko, app.state.registri)
    with TestClient(app) as c:
        for email, nama in (("super@b.id", "Pusat"), ("a@b.id", "SMP A"), ("b@b.id", "SMP B"), ("c@b.id", "SMP C")):
            c.post("/api/daftar", json={"sekolah": nama, "email": email, "sandi": SANDI, "undangan": UNDANGAN})
        toko.jadikan_superadmin("super@b.id")
        c.cookies.clear()
        yield c, toko, tmp_path
    toko.tutup()


def masuk(c, email):
    token = c.post("/api/masuk", json={"email": email, "sandi": SANDI}).json()["token"]
    c.cookies.clear()
    return {"Authorization": "Bearer " + token}, token


def test_lingkup_helpers_never_reach_outside_the_group():
    assert awali(1, 1, "browser:x") == "browser:x" and awali(1, 7, "cctv3-0") == "S7_cctv3-0"
    assert urai([1, 7], "cctv3-0") == (1, "cctv3-0") and urai([1, 7], "S7_cctv3-0") == (7, "cctv3-0")
    assert urai([1, 7], "S9_cctv3-0") is None and urai([1], "S7_x") is None
    assert urai([1, 7], "S1_x") is None and urai([1, 7], "") is None and urai([1, 7], None) is None


def test_only_superadmin_reaches_the_super_api(lingkungan):
    c, _, _ = lingkungan
    biasa, _ = masuk(c, "a@b.id")
    assert c.get("/api/super", headers=biasa).status_code == 403
    assert c.post("/api/super/grup", json={"nama": "X"}, headers=biasa).status_code == 403
    assert c.get("/api/super").status_code == 401
    sup, _ = masuk(c, "super@b.id")
    d = c.get("/api/super", headers=sup).json()
    assert d["ok"] and [a["nama"] for a in d["akun"]] == ["Pusat", "SMP A", "SMP B", "SMP C"]
    assert d["akun"][0]["super"] is True and d["akun"][1]["super"] is False
    assert c.get("/api/saya", headers=sup).json()["super"] is True


def test_superadmin_creates_accounts_groups_and_resets_passwords(lingkungan):
    c, toko, _ = lingkungan
    sup, _ = masuk(c, "super@b.id")
    g = c.post("/api/super/grup", json={"nama": "Uji ISPO"}, headers=sup).json()["grup"][0]
    assert c.post("/api/super/grup", json={"nama": "Uji ISPO"}, headers=sup).status_code == 400       # nama unik
    d = c.post("/api/super/akun", json={"nama": "SMP D", "email": "d@b.id", "sandi": SANDI, "grup_id": g["id"]}, headers=sup).json()
    akun_d = next(a for a in d["akun"] if a["nama"] == "SMP D")
    assert akun_d["grup_id"] == g["id"] and akun_d["email"] == "d@b.id"
    _, token_lama = masuk(c, "d@b.id")
    assert c.post(f"/api/super/akun/{akun_d['id']}/sandi", json={"sandi": "pendek"}, headers=sup).status_code == 400
    assert c.post(f"/api/super/akun/{akun_d['id']}/sandi", json={"sandi": "sandi-baru-panjang"}, headers=sup).json()["ok"]
    assert toko.pengguna_dari_token(token_lama) is None                        # sesi lama ikut berakhir
    assert toko.masuk("d@b.id", "sandi-baru-panjang") is not None
    assert c.post("/api/super/akun/999/grup", json={"grup_id": g["id"]}, headers=sup).status_code == 400
    assert c.post("/api/super/akun/2/grup", json={"grup_id": 999}, headers=sup).status_code == 400
    assert c.post(f"/api/super/grup/{g['id']}/hapus", headers=sup).json()["grup"] == []
    assert toko.lingkup(akun_d["id"]) == [akun_d["id"]]                         # grup dihapus: kembali berdiri sendiri


def test_group_members_see_each_others_history_and_outsiders_do_not(lingkungan):
    c, toko, tmp = lingkungan
    a, b, cc = 2, 3, 4
    rec_b = buat_klip(tmp / "klip" / str(b), kamera="cctv9-0", nama="Lorong")
    buat_klip(tmp / "klip" / str(cc), kamera="cctv8-0", nama="Kantin")
    g = toko.buat_grup("Uji")
    toko.atur_grup_akun(a, g["id"])
    toko.atur_grup_akun(b, g["id"])
    ha, _ = masuk(c, "a@b.id")
    d = c.get("/api/riwayat", headers=ha).json()
    assert [x["id"] for x in d["kejadian"]] == [f"S{b}_{rec_b.id}"]          # milik B tampil di A, milik C tidak
    assert d["kejadian"][0]["kamera_nama"] == "SMP B · Lorong"
    info = c.get(f"/api/riwayat/S{b}_{rec_b.id}/info", headers=ha).json()
    assert info["ok"] and info["kejadian"]["id"] == f"S{b}_{rec_b.id}"
    assert c.get(f"/api/riwayat/S{b}_{rec_b.id}/frame/0", headers=ha).status_code == 200
    r = c.post(f"/api/riwayat/S{b}_{rec_b.id}/tindak", json={"tanda": "benar"}, headers={**ha, **ORIGIN})
    assert r.json()["kejadian"]["tanda"] == "benar"                             # satu sistem: anggota grup boleh menandai
    hb, _ = masuk(c, "b@b.id")
    assert c.get("/api/riwayat", headers=hb).json()["kejadian"][0]["tanda"] == "benar"
    hc, _ = masuk(c, "c@b.id")
    assert c.get(f"/api/riwayat/S{b}_{rec_b.id}/info", headers=hc).status_code == 404   # C di luar grup
    assert c.get(f"/api/riwayat/S{b}_{rec_b.id}/frame/0", headers=hc).status_code == 404
    assert c.get(f"/api/riwayat/S{a}_{rec_b.id}/info", headers=ha).status_code == 404  # awalan untuk diri sendiri ditolak
    assert c.get("/api/riwayat/pola", headers=ha).json()["ok"]


def test_monitor_merges_group_cameras_and_reconnects_when_the_group_changes(lingkungan):
    c, toko, _ = lingkungan
    g = toko.buat_grup("Uji")
    toko.atur_grup_akun(2, g["id"])
    toko.atur_grup_akun(3, g["id"])
    _, token_a = masuk(c, "a@b.id")
    _, token_b = masuk(c, "b@b.id")
    _, token_c = masuk(c, "c@b.id")
    with c.websocket_connect("/ws/kamera", headers=ORIGIN) as kam_b:
        kam_b.send_json({"token": token_b})
        kunci_b = kam_b.receive_json()["kunci"]
        with c.websocket_connect("/ws/pantau", headers=ORIGIN) as pa:
            pa.send_json({"token": token_a})
            d = pa.receive_json()
            assert d["tipe"] == "daftar" and d["grup"] == [{"id": 3, "nama": "SMP B"}]
            assert [(k["kunci"], k["nama"]) for k in d["kamera"]] == [(f"S3_{kunci_b}", "SMP B · Kamera browser")]
            pa.send_json({"aksi": "ack", "kunci": f"S3_{kunci_b}"})
            jawab = pa.receive_json()
            assert jawab["tipe"] == "ack" and jawab["ok"] is True
            pa.send_json({"aksi": "ack", "kunci": "S4_apa-saja"})              # akun di luar grup: tidak ditemukan
            assert pa.receive_json()["ok"] is False
        with c.websocket_connect("/ws/pantau", headers=ORIGIN) as pc:
            pc.send_json({"token": token_c})
            assert pc.receive_json()["kamera"] == []                             # C tidak melihat kamera B
        with c.websocket_connect("/ws/siaran", headers=ORIGIN) as sc:
            sc.send_json({"token": token_c, "kunci": f"S3_{kunci_b}"})
            assert sc.receive_json()["ok"] is False
        with c.websocket_connect("/ws/siaran", headers=ORIGIN) as sa:
            sa.send_json({"token": token_a, "kunci": f"S3_{kunci_b}"})
            assert sa.receive_json()["ok"] is True


def test_camera_settings_of_another_member_are_read_only(lingkungan):
    c, toko, _ = lingkungan
    g = toko.buat_grup("Uji")
    toko.atur_grup_akun(2, g["id"])
    toko.atur_grup_akun(3, g["id"])
    ha, _ = masuk(c, "a@b.id")
    _, token_b = masuk(c, "b@b.id")
    with c.websocket_connect("/ws/kamera", headers=ORIGIN) as kam_b:
        kam_b.send_json({"token": token_b})
        kunci = "S3_" + kam_b.receive_json()["kunci"]
        assert c.get("/api/kamera/pengaturan", params={"kunci": kunci}, headers=ha).json()["ok"]
        r = c.post("/api/kamera/pengaturan", json={"kunci": kunci, "posisi": "tinggi"}, headers=ha)
        assert r.status_code == 403


def test_whatsapp_goes_to_every_member_of_the_group_and_names_the_account(tmp_path):
    toko = Toko(tmp_path / "c.db")
    a = toko.daftar_sekolah("SMP A", "a@b.id", SANDI)["sekolah_id"]
    b = toko.daftar_sekolah("SMP B", "b@b.id", SANDI)["sekolah_id"]
    toko.atur_wa(a, ["081111111111"])
    toko.atur_wa(b, ["082222222222"])
    terkirim = []
    pemberi = Pemberi(toko, "token", kirim=lambda t, nomor, pesan: terkirim.append((nomor, pesan)) or (True, ""))
    assert pemberi.beritahu(a, "kekerasan", "Kelas 7A", 1_800_000_000)
    pemberi.tunggu_selesai()
    assert terkirim[-1][0] == ["6281111111111"] and "Kamera: Kelas 7A" in terkirim[-1][1]
    g = toko.buat_grup("Uji")
    toko.atur_grup_akun(a, g["id"])
    toko.atur_grup_akun(b, g["id"])
    assert pemberi.beritahu(a, "jatuh", "Kelas 7A", 1_800_000_000)
    pemberi.tunggu_selesai()
    assert terkirim[-1][0] == ["6281111111111", "6282222222222"] and "SMP A · Kelas 7A" in terkirim[-1][1]
    toko.tutup()


def test_admin_command_line(tmp_path):
    toko = Toko(tmp_path / "c.db")
    keluar = []
    assert jalankan(["superadmin", "x@b.id"], toko, cetak=keluar.append) == 1
    sandi = iter(["sandi-panjang-1", "sandi-panjang-1"])
    assert jalankan(["buat-superadmin", "x@b.id", "Pusat", "SAHABAT"], toko, minta_sandi=lambda _: next(sandi), cetak=keluar.append) == 0
    token = toko.masuk("x@b.id", "sandi-panjang-1")
    assert toko.pengguna_dari_token(token)["super"] is True and toko.daftar_akun()[0]["nama"] == "Pusat SAHABAT"
    assert jalankan(["bukan-superadmin", "x@b.id"], toko, cetak=keluar.append) == 0
    assert toko.pengguna_dari_token(token)["super"] is False
    beda = iter(["sandi-panjang-1", "sandi-lain-panjang"])
    assert jalankan(["buat-superadmin", "y@b.id", "Y"], toko, minta_sandi=lambda _: next(beda), cetak=keluar.append) == 1
    assert jalankan([], toko, cetak=keluar.append) == 2
    with pytest.raises(CloudError):
        toko.atur_grup_akun(1, "1")
    toko.tutup()


def test_extra_cameras_of_one_device_get_their_own_name_and_settings(lingkungan):
    c, toko, _ = lingkungan
    ha, token = masuk(c, "a@b.id")
    with c.websocket_connect("/ws/kamera", headers=ORIGIN) as utama, c.websocket_connect("/ws/kamera", headers=ORIGIN) as usb, \
            c.websocket_connect("/ws/kamera", headers=ORIGIN) as aneh:
        utama.send_json({"token": token})
        k_utama = utama.receive_json()["kunci"]
        usb.send_json({"token": token, "id": "kabc123", "nama": "Kamera USB Logitech"})
        k_usb = usb.receive_json()["kunci"]
        aneh.send_json({"token": token, "id": "../etc", "nama": "x\n"})              # id tidak sah: diperlakukan sebagai kamera utama biasa
        k_aneh = aneh.receive_json()["kunci"]
        with c.websocket_connect("/ws/pantau", headers=ORIGIN) as pa:
            pa.send_json({"token": token})
            nama = {k["kunci"]: k["nama"] for k in pa.receive_json()["kamera"]}
        assert nama == {k_utama: "Kamera browser", k_usb: "Kamera USB Logitech", k_aneh: "Kamera browser"}
        r = c.post("/api/kamera/pengaturan", json={"kunci": k_usb, "posisi": "tinggi"}, headers=ha)
        assert r.json()["posisi"] == "tinggi"
        assert toko.atur_kamera(2, "web-kabc123")["posisi"] == "tinggi" and toko.atur_kamera(2, "browser")["posisi"] == "dada"

"""Perintah dari halaman web ke penghubung: pindai, tes, tambah, hapus kamera. Modul perintah, rute server, dan jalur lengkapnya."""
import threading

import pytest
from fastapi.testclient import TestClient

from penghubung.perintah import jalankan_perintah
from tests.test_penghubung import buat_lingkungan, daftar_dan_pasang

SANDI_KAMERA = "rahasia-kamera-123"


class Penyimpan:
    def __init__(self):
        self.data = {"server": "https://x", "token": "t", "kamera": [], "sensor": []}

    def muat(self):
        return self.data

    def simpan(self, d):
        self.data = d


def uji_ok(stream):
    return {"ok": True, "pesan": "Tersambung: 640×360, 10 fps", "cuplikan": "QUJD"}


def jalan(d, p=None, **kw):
    p = p or Penyimpan()
    kw.setdefault("uji", uji_ok)
    return jalankan_perintah(d, muat=p.muat, simpan=p.simpan, **kw), p


# ------------------------------------------------------------------------ modul perintah
def test_cari_mengembalikan_kamera_yang_ditemukan():
    r, _ = jalan({"aksi": "cari"}, cari=lambda t: [{"host": "192.168.100.2", "nama": "EZVIZ", "xaddr": "http://192.168.100.2/onvif/device_service"}],
                 pindai=lambda: [])
    assert r["ok"] and r["ditemukan"][0]["host"] == "192.168.100.2"


def test_cari_menyaring_penjawab_yang_bukan_alamat_ip():
    r, _ = jalan({"aksi": "cari"}, cari=lambda t: [{"host": "djuara", "nama": "", "xaddr": "http://Djuara:5357/x"},
                                                    {"host": "192.168.100.4", "nama": "K", "xaddr": "http://192.168.100.4/onvif/device_service"}],
                 pindai=lambda: [])
    assert [x["host"] for x in r["ditemukan"]] == ["192.168.100.4"]


def test_cari_menambah_server_rtsp_tanpa_onvif_dan_tidak_menggandakan():
    r, _ = jalan({"aksi": "cari"}, cari=lambda t: [{"host": "192.168.100.2", "nama": "EZVIZ", "xaddr": "http://192.168.100.2/onvif/device_service"}],
                 pindai=lambda: ["192.168.100.2", "192.168.100.9"])
    assert [(x["host"], x.get("rtsp", False), bool(x["xaddr"])) for x in r["ditemukan"]] == [("192.168.100.2", False, True), ("192.168.100.9", True, False)]


def test_pindai_rtsp_hanya_jaringan_pribadi_dan_hanya_yang_berbicara_rtsp():
    from penghubung.perintah import pindai_rtsp
    dipindai = []

    def tersambung(hosts, port, tunggu=1.0):
        dipindai.append((len(hosts), port))
        return ["192.168.100.2", "192.168.100.9"] if port == 554 else ["192.168.100.9", "192.168.100.77"]
    bicara = lambda h, p: h != "192.168.100.9"                         # .9 membuka port tetapi bukan server RTSP
    assert pindai_rtsp("192.168.100.37", tersambung, bicara) == ["192.168.100.2", "192.168.100.77"]
    assert dipindai[0] == (253, 554)                                     # /24 tanpa alamat komputer ini
    for luar in ("8.8.8.8", "127.0.0.1", "169.254.1.5", "bukan-ip", None):
        dipindai.clear()
        assert pindai_rtsp(luar, tersambung, bicara) == [] or luar is None
        assert not dipindai or luar is None


def test_tambah_merek_menyimpan_alamat_dengan_login_tetapi_jawaban_tidak_memuat_sandi():
    r, p = jalan({"aksi": "tambah", "cara": "merek", "merek": "ezviz", "host": "192.168.100.2", "pengguna": "admin",
                  "sandi": SANDI_KAMERA, "nama": "Kelas 7A"})
    assert r["ok"] and r["tersimpan"] and r["muat_ulang"] and r["id"] == [0]
    assert SANDI_KAMERA in p.data["kamera"][0]["url"]                       # tersimpan di komputer penghubung, seperti perintah tambah di terminal
    assert SANDI_KAMERA not in repr(r)


def test_tambah_banyak_channel_membuat_satu_kamera_per_channel():
    r, p = jalan({"aksi": "tambah", "cara": "merek", "merek": "hikvision", "host": "10.0.0.5", "channel": "1-3", "pengguna": "a",
                  "sandi": "b", "nama": "NVR"})
    assert r["id"] == [0, 1, 2] and [k["nama"] for k in p.data["kamera"]] == ["NVR 1", "NVR 2", "NVR 3"]


def test_uji_gagal_tidak_menyimpan_dan_pesan_galat_menyamarkan_sandi():
    gagal = lambda s: {"ok": False, "pesan": f"gagal rtsp://admin:{SANDI_KAMERA}@192.168.100.2/x", "cuplikan": ""}
    r, p = jalan({"aksi": "tambah", "cara": "alamat", "alamat": "rtsp://192.168.100.2/x", "pengguna": "admin", "sandi": SANDI_KAMERA,
                  "nama": "K"}, uji=gagal)
    assert r["ok"] is False and r["tersimpan"] is False and p.data["kamera"] == []
    assert SANDI_KAMERA not in repr(r)


def test_aksi_uji_tidak_menyimpan():
    r, p = jalan({"aksi": "uji", "cara": "alamat", "alamat": "rtsp://192.168.100.2/x"})
    assert r["ok"] and r["cuplikan"] == "QUJD" and p.data["kamera"] == []


def test_onvif_memakai_fungsi_onvif_dan_menyisipkan_login():
    dilihat = {}

    def stream(xaddr, pengguna, sandi, substream, channel):
        dilihat.update(xaddr=xaddr, substream=substream, channel=channel)
        return "rtsp://192.168.100.2:554/stream"
    r, p = jalan({"aksi": "tambah", "cara": "onvif", "xaddr": "http://192.168.100.2/onvif/device_service", "pengguna": "admin",
                  "sandi": "s", "channel": 2, "nama": "Lorong"}, stream_onvif=stream)
    assert r["ok"] and dilihat["channel"] == 2 and dilihat["substream"] is True
    assert p.data["kamera"][0]["url"].startswith("rtsp://admin:s@192.168.100.2")


def test_hapus_dan_daftar_tidak_menampilkan_sandi():
    _, p = jalan({"aksi": "tambah", "cara": "alamat", "alamat": "rtsp://192.168.100.2/x", "pengguna": "admin", "sandi": SANDI_KAMERA, "nama": "K"})
    r, _ = jalan({"aksi": "daftar"}, p)
    assert r["kamera"][0]["nama"] == "K" and SANDI_KAMERA not in repr(r)
    r, _ = jalan({"aksi": "hapus", "id": 0}, p)
    assert r["ok"] and p.data["kamera"] == []
    assert jalan({"aksi": "hapus", "id": 0}, p)[0]["ok"] is False


@pytest.mark.parametrize("d", [
    {"aksi": "tambah", "cara": "merek", "merek": "tidak-ada", "host": "1.2.3.4", "nama": "K"},
    {"aksi": "tambah", "cara": "merek", "merek": "ezviz", "host": "1.2.3.4/../x@evil", "nama": "K"},
    {"aksi": "tambah", "cara": "merek", "merek": "ezviz", "host": "1.2.3.4", "port": 70000, "nama": "K"},
    {"aksi": "tambah", "cara": "alamat", "alamat": "tanpa-skema", "nama": "K"},
    {"aksi": "tambah", "cara": "alamat", "alamat": "rtsp://1.2.3.4/x", "nama": ""},
    {"aksi": "tambah", "cara": "onvif", "xaddr": "ftp://x", "nama": "K"},
    {"aksi": "tambah", "cara": "alamat", "alamat": "rtsp://1.2.3.4/\nx", "nama": "K"},
    {"aksi": "bukan-aksi"},
    {"aksi": "hapus", "id": "0"},
])
def test_isian_tidak_sah_ditolak_tanpa_menyimpan(d):
    r, p = jalan(d)
    assert r["ok"] is False and p.data["kamera"] == []


def test_batas_delapan_kamera():
    p = Penyimpan()
    for i in range(8):
        assert jalan({"aksi": "tambah", "cara": "alamat", "alamat": f"rtsp://1.2.3.{i}/x", "nama": f"K{i}"}, p)[0]["ok"]
    assert jalan({"aksi": "tambah", "cara": "alamat", "alamat": "rtsp://1.2.3.9/x", "nama": "K9"}, p)[0]["ok"] is False


# ------------------------------------------------------------------------ rute server
@pytest.fixture
def lingkungan(tmp_path):
    toko, app, _ = buat_lingkungan(tmp_path)
    with TestClient(app) as c:
        guru, dev = daftar_dan_pasang(c)
        yield c, {"Authorization": "Bearer " + guru}, dev
    toko.tutup()


def id_perangkat(c, h):
    return c.get("/api/perangkat", headers=h).json()["perangkat"][0]["id"]


def test_perintah_butuh_masuk_dan_penghubung_harus_tersambung(lingkungan):
    c, h, _ = lingkungan
    pid = id_perangkat(c, h)
    assert c.post(f"/api/penghubung/{pid}/perintah", json={"aksi": "cari"}).status_code == 401
    assert c.post(f"/api/penghubung/{pid}/perintah", json={"aksi": "cari"}, headers=h).status_code == 409
    assert c.post("/api/penghubung/999/perintah", json={"aksi": "cari"}, headers=h).status_code == 404
    assert c.get("/api/penghubung", headers=h).json()["daring"] == []


@pytest.mark.parametrize("isi", [{}, {"aksi": "rm -rf"}, {"aksi": "cari", "x": "y" * 5000}])
def test_perintah_tidak_valid_ditolak(lingkungan, isi):
    c, h, dev = lingkungan
    pid = id_perangkat(c, h)
    with c.websocket_connect("/ws/penghubung") as ws:
        ws.send_json({"token": dev, "kamera": []})
        ws.receive_json()
        assert c.post(f"/api/penghubung/{pid}/perintah", json=isi, headers=h).status_code == 400


def test_perintah_diteruskan_ke_penghubung_dan_jawabannya_kembali(lingkungan):
    c, h, dev = lingkungan
    pid = id_perangkat(c, h)
    with c.websocket_connect("/ws/penghubung") as ws:
        ws.send_json({"token": dev, "kamera": []})
        assert ws.receive_json()["ok"] is True
        assert c.get("/api/penghubung", headers=h).json()["daring"] == [pid]
        hasil = {}
        t = threading.Thread(target=lambda: hasil.update(r=c.post(f"/api/penghubung/{pid}/perintah", json={"aksi": "cari"}, headers=h)))
        t.start()
        masuk = ws.receive_json()
        assert masuk["aksi"] == "cari" and isinstance(masuk["perintah"], int)
        ws.send_json({"jawab": masuk["perintah"], "ok": True, "ditemukan": [{"host": "192.168.100.2", "nama": "", "xaddr": "http://x"}]})
        t.join(10)
        assert hasil["r"].status_code == 200 and hasil["r"].json()["ditemukan"][0]["host"] == "192.168.100.2"


def test_jawaban_dengan_nomor_salah_diabaikan_dan_penghubung_putus_menjawab_galat(lingkungan):
    c, h, dev = lingkungan
    pid = id_perangkat(c, h)
    hasil = {}
    with c.websocket_connect("/ws/penghubung") as ws:
        ws.send_json({"token": dev, "kamera": []})
        ws.receive_json()
        t = threading.Thread(target=lambda: hasil.update(r=c.post(f"/api/penghubung/{pid}/perintah", json={"aksi": "daftar"}, headers=h)))
        t.start()
        masuk = ws.receive_json()
        ws.send_json({"jawab": masuk["perintah"] + 99, "ok": True, "kamera": ["palsu"]})
    t.join(10)
    assert hasil["r"].json()["ok"] is False

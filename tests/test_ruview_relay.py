"""Relay paket papan ke server RuView di cloud: batas, isolasi sekolah, jalur penghubung ke server, dan tombol dasbor hanya untuk admin."""
import pytest

from cloud.ruview import MAKS_BYTE, MAKS_PER_DETIK, RelayRuView
from tests.test_penghubung import lingkungan, hello  # noqa: F401  (fixture)


def relay(sekolah=(1,), **kw):
    keluar = []
    return RelayRuView("ruview:5005", set(sekolah), url="https://ruview.contoh.id", kirim=keluar.append, **kw), keluar


# ------------------------------------------------------------------------ relay
def test_env_menyalakan_relay_hanya_bila_tujuan_dan_sekolah_ada():
    assert RelayRuView.dari_env({}) is None
    assert RelayRuView.dari_env({"SAHABAT_RUVIEW_UDP": "ruview:5005"}) is None
    assert RelayRuView.dari_env({"SAHABAT_RUVIEW_SEKOLAH": "1"}) is None
    r = RelayRuView.dari_env({"SAHABAT_RUVIEW_UDP": "ruview:5005", "SAHABAT_RUVIEW_SEKOLAH": "1, 3,x", "SAHABAT_RUVIEW_URL": "https://r.id"})
    assert r.sekolah == {1, 3} and r.url == "https://r.id"
    r.tutup()
    for salah in ("tanpa-port", "ruview:abc", "ruview:0", ":5005", "ruview:70000"):
        with pytest.raises(ValueError):
            RelayRuView(salah, {1})


def test_hanya_sekolah_terdaftar_dan_paket_berukuran_wajar_diteruskan():
    r, keluar = relay()
    assert r.teruskan(1, 7, b"abc") and keluar == [b"abc"]
    assert not r.teruskan(2, 7, b"abc")                                      # sekolah lain tidak boleh memakai dasbor ini
    assert not r.teruskan(1, 7, b"") and not r.teruskan(1, 7, b"x" * (MAKS_BYTE + 1))
    assert r.teruskan(1, 7, b"x" * MAKS_BYTE)
    assert r.diteruskan == 2 and r.ditolak == 3


def test_laju_dibatasi_per_penghubung_dan_pulih_tiap_detik():
    jam = [10.0]
    r, keluar = relay(clock=lambda: jam[0])
    assert all(r.teruskan(1, 7, b"x") for _ in range(MAKS_PER_DETIK))
    assert not r.teruskan(1, 7, b"x")                                       # penghubung yang membanjiri ditahan
    assert r.teruskan(1, 8, b"x")                                           # penghubung lain tidak terpengaruh
    jam[0] += 1.01
    assert r.teruskan(1, 7, b"x")


def test_kirim_udp_sungguhan_tidak_melempar_bila_tujuan_mati():
    r = RelayRuView("127.0.0.1:9", {1})
    assert r.teruskan(1, 1, b"halo")                                         # UDP ke port tertutup: paket hilang diam-diam
    r.tutup()


# ------------------------------------------------------------------------ jalur penghubung -> server
def hello_sensor(dev, sensor=({"id": 0, "nama": "Papan 1"},)):
    return {"token": dev, "kamera": [], "sensor": list(sensor)}


def test_server_memberi_tahu_penghubung_dan_meneruskan_paket_sensor_yang_terdaftar(lingkungan):  # noqa: F811
    c, _, dev, _, app = lingkungan
    r, keluar = relay()
    app.state.ruview = r
    with c.websocket_connect("/ws/penghubung") as ws:
        ws.send_json(hello_sensor(dev))
        assert ws.receive_json()["ruview"] is True
        ws.send_bytes(bytes([0x80 | 0]) + b"paket-papan")
        ws.send_bytes(bytes([0x80 | 2]) + b"sensor-tak-terdaftar")
        ws.send_bytes(bytes([0x80 | 0]))                                      # tanpa isi
        ws.send_json({"sensor": [{"id": 0, "nama": "Papan 1", "tingkat": "tenang", "skor": 1.0, "paket": 30, "rssi": -50}]})
    assert keluar == [b"paket-papan"]


def test_sekolah_yang_tidak_didaftarkan_tidak_diberi_relay(lingkungan):  # noqa: F811
    c, _, dev, _, app = lingkungan
    r, keluar = relay(sekolah=(99,))
    app.state.ruview = r
    with c.websocket_connect("/ws/penghubung") as ws:
        ws.send_json(hello_sensor(dev))
        assert "ruview" not in ws.receive_json()
        ws.send_bytes(bytes([0x80]) + b"paket")
        ws.send_json({"sensor": []})
    assert keluar == []


def test_tanpa_relay_di_server_penghubung_tetap_normal(lingkungan):  # noqa: F811
    c, _, dev, _, _ = lingkungan
    with c.websocket_connect("/ws/penghubung") as ws:
        ws.send_json(hello_sensor(dev))
        assert "ruview" not in ws.receive_json()
        ws.send_bytes(bytes([0x80]) + b"abaikan")                            # tidak membuat sambungan putus
        ws.send_json({"sensor": []})


def test_penghubung_tanpa_sensor_tidak_diberi_relay(lingkungan):  # noqa: F811
    c, _, dev, _, app = lingkungan
    app.state.ruview = relay()[0]
    with c.websocket_connect("/ws/penghubung") as ws:
        ws.send_json(hello(dev, (0, "Kelas")))
        assert "ruview" not in ws.receive_json()


# ------------------------------------------------------------------------ tombol dasbor
def test_tautan_dasbor_hanya_untuk_admin_sekolah_yang_relay_nya_menyala(lingkungan):  # noqa: F811
    c, guru, _, _, app = lingkungan
    h = {"Authorization": "Bearer " + guru}
    assert c.get("/api/sekolah", headers=h).json()["ruview_url"] == ""        # relay mati
    app.state.ruview = relay()[0]
    assert c.get("/api/sekolah", headers=h).json()["ruview_url"] == "https://ruview.contoh.id"
    app.state.ruview = relay(sekolah=(99,))[0]
    assert c.get("/api/sekolah", headers=h).json()["ruview_url"] == ""        # sekolah lain

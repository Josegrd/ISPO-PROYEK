"""Sensor WiFi di aplikasi lokal: konfigurasi dibaca dari penghubung, chip di status layar, tidak pernah memengaruhi alarm."""
import numpy as np
from fastapi.testclient import TestClient

from penghubung.csi import Sensor
from sahabat.sensor_lokal import SensorLokal
from sahabat.server import create_app
from tests.test_server import StubEngine


class SensorTiruan:
    def __init__(self, nama, tingkat="tenang", gagal_tutup=False):
        self.nama, self._t, self.ditutup, self._g = nama, tingkat, False, gagal_tutup

    def status(self):
        return {"tingkat": self._t, "skor": 5.2, "paket": 37, "rssi": -47}

    def tutup(self):
        self.ditutup = True
        if self._g:
            raise OSError("x")


def konfig(*cfg):
    return lambda: {"server": "", "token": "", "kamera": [], "sensor": list(cfg)}


def test_membaca_sensor_dari_konfigurasi_penghubung_dan_meringkasnya():
    s = SensorLokal.dari_konfigurasi(konfig({"id": 0, "nama": "Papan 1", "port": "udp:5005@1.2.3.4"}), lambda c: SensorTiruan(c["nama"]), log=lambda t: None)
    assert s.snapshot() == [{"id": 0, "nama": "Papan 1", "tingkat": "tenang", "skor": 5.2, "paket": 37, "rssi": -47, "rv": None}]


def test_tanpa_sensor_atau_semua_gagal_hasilnya_none_dan_pesan_tidak_membocorkan_apa_pun():
    pesan = []
    assert SensorLokal.dari_konfigurasi(konfig(), lambda c: SensorTiruan("x"), log=pesan.append) is None

    def gagal(c):
        raise OSError("port sibuk")
    assert SensorLokal.dari_konfigurasi(konfig({"id": 0, "nama": "A", "port": "p"}), gagal, log=pesan.append) is None
    assert any("dilewati" in p for p in pesan)


def test_satu_sensor_gagal_tidak_menjatuhkan_yang_lain():
    def buat(c):
        if c["nama"] == "Rusak":
            raise OSError("x")
        return SensorTiruan(c["nama"])
    s = SensorLokal.dari_konfigurasi(konfig({"id": 0, "nama": "Rusak", "port": "p"}, {"id": 1, "nama": "Baik", "port": "p"}), buat, log=lambda t: None)
    assert [x["nama"] for x in s.snapshot()] == ["Baik"]


def test_konfigurasi_rusak_tidak_menjatuhkan_aplikasi():
    def rusak():
        raise ValueError("json")
    assert SensorLokal.dari_konfigurasi(rusak, lambda c: SensorTiruan("x"), log=lambda t: None) is None


def test_tutup_menutup_semua_walau_satu_galat():
    a, b = SensorTiruan("a", gagal_tutup=True), SensorTiruan("b")
    SensorLokal({0: a, 1: b}).tutup()
    assert a.ditutup and b.ditutup


def test_status_layar_memuat_sensor_tanpa_mengubah_bar():
    stub = StubEngine()
    sensor = SensorLokal({0: SensorTiruan("Papan 1", "ada_gerak")})
    with TestClient(create_app(stub, sensor=sensor)) as c, c.websocket_connect("/ws") as ws:
        m = ws.receive_json()
    assert m["sensor"][0]["tingkat"] == "ada_gerak" and m["bar"] == "aman"


def test_tanpa_sensor_status_layar_tidak_memuat_kunci_sensor():
    with TestClient(create_app(StubEngine())) as c, c.websocket_connect("/ws") as ws:
        assert "sensor" not in ws.receive_json()


def test_sensor_nyata_dari_paket_udp_tampil_di_layar_lokal():
    """Ujung ke ujung dengan sensor sungguhan (bukan tiruan): baris CSI sintetis -> Sensor -> ringkasan layar."""
    sn = Sensor("Papan UDP")
    rng = np.random.default_rng(1)
    for i in range(40):
        isi = ",".join(str(int(v)) for v in rng.integers(-20, 20, 128))
        sn.masuk_baris(f"CSI_DATA,{i},aa:bb:cc:dd:ee:ff,-50,11,1,6,0,1,1,0,0,0,0,-90,0,6,0,0,0,0,0,0,0,128,0,\"[{isi}]\"", t=i * 0.05)
    s = SensorLokal({0: sn})
    r = s.snapshot()[0]
    assert r["nama"] == "Papan UDP" and r["tingkat"] in ("belum_kalibrasi", "tenang", "ada_gerak", "tanpa_data")

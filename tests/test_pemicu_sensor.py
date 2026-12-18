"""Pemicu ESP32 -> kamera: kaitan sensor ke kamera, gerak sensor memicu pindai AI, mode hemat saat sepi, dan ringkasan CSI di data latih."""
import gzip
import json
import time

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from cloud.app import create_app
from cloud.pemicu_sensor import (GERAK_TAHAN_S, HEMAT_ANTAR_S, KOSONG_HEMAT_S, PUTUS_SINGKAT_S, SEGAR_S, TENANG_HEMAT_S,
                                 PemicuSensor, StatusSensor)
from cloud.pemroses import Kapasitas, pasang_kamera
from cloud.sesi_kamera import SesiKamera
from cloud.store import Toko
from sahabat.config import Config
from sahabat.engine import Engine
from sahabat.riwayat import Riwayat
from tests.test_ai_penentu import Palsu, isi_cincin, orang, penentu, sekolah, tunggu  # noqa: F401  (fixture sekolah dipakai)
from tests.test_penghubung import daftar_dan_pasang, engine_tiruan

TENANG = {"tingkat": "tenang", "skor": 0.4, "paket": 28, "rssi": -50}
GERAK = {"tingkat": "ada_gerak", "skor": 7.5, "paket": 29, "rssi": -51}


# ------------------------------------------------------------------------------------------ status sensor
def test_keadaan_gerak_tenang_atau_tak_pasti_untuk_satu_kamera():
    st = StatusSensor()
    a, b = "sensor:3:0", "sensor:3:1"
    assert st.keadaan(1, [], 0.0) == "tak_pasti"                              # tanpa kaitan
    assert st.keadaan(1, [a], 0.0) == "tak_pasti"                             # sensor belum pernah melapor
    st.catat(1, a, TENANG, t=10.0)
    assert st.keadaan(1, [a], 10.5) == "tenang"
    assert st.keadaan(2, [a], 10.5) == "tak_pasti"                            # sekolah lain tidak melihat sensor ini
    assert st.keadaan(1, [a], 10.0 + SEGAR_S + 0.1) == "tak_pasti"            # laporan basi
    st.catat(1, b, {**TENANG, "tingkat": "belum_kalibrasi"}, t=11.0)
    assert st.keadaan(1, [a, b], 11.0) == "tak_pasti"                         # satu sensor belum dikalibrasi: tidak boleh hemat
    st.catat(1, b, GERAK, t=12.0)
    st.catat(1, b, TENANG, t=13.0)
    assert st.keadaan(1, [a, b], 13.0) == "gerak"                             # gerak masih dianggap ada beberapa saat
    st.catat(1, a, TENANG, t=12.0 + GERAK_TAHAN_S + 0.5)
    st.catat(1, b, TENANG, t=12.0 + GERAK_TAHAN_S + 0.5)
    assert st.keadaan(1, [a, b], 12.0 + GERAK_TAHAN_S + 0.5) == "tenang"
    st.catat(1, a, GERAK, t=30.0)
    st.hilang(1, a)
    assert st.keadaan(1, [a], 30.0) == "tak_pasti"                            # papan dicabut: tidak ada gerak hantu


def test_ringkasan_csi_hanya_jendela_yang_diminta_dan_waktunya_relatif():
    st = StatusSensor()
    for i in range(20):
        st.catat(1, "sensor:3:0", GERAK if 8 <= i <= 10 else TENANG, t=100.0 + i)
    ps = PemicuSensor(st, 1, ["sensor:3:0"], hemat=False)
    r = ps.ringkas(109.0, 105.0, 111.0)
    assert [x["dt"] for x in r] == [-4.0, -3.0, -2.0, -1.0, 0.0, 1.0, 2.0]
    assert [x["tingkat"] for x in r][3:6] == ["ada_gerak"] * 3 and r[0] == {"sensor": "sensor:3:0", "dt": -4.0, **TENANG}


def test_hemat_hanya_bila_dinyalakan_sensor_tenang_dan_tidak_ada_orang_cukup_lama():
    st = StatusSensor()
    k = ["sensor:3:0"]
    mati = PemicuSensor(st, 1, k, hemat=False)
    ps = PemicuSensor(st, 1, k, hemat=True)
    t = 0.0
    while t < 40.0:
        st.catat(1, k[0], TENANG, t=t)
        assert not mati.boleh_hemat(t, 0, False)
        if t < min(TENANG_HEMAT_S, KOSONG_HEMAT_S):
            assert not ps.boleh_hemat(t, 0, False)                          # belum cukup lama sepi
        t += 1.0
    assert ps.boleh_hemat(t - 1.0, 0, False)
    assert not ps.boleh_hemat(t, 1, False)                                    # ada orang terlihat: laju penuh seketika
    assert not ps.boleh_hemat(t + 1.0, 0, False)                              # dan hitung ulang 30 dtk tanpa orang
    t2 = t + KOSONG_HEMAT_S + 1.0
    st.catat(1, k[0], TENANG, t=t2)
    assert ps.boleh_hemat(t2, 0, False)
    assert not ps.boleh_hemat(t2, 0, True)                                    # alarm aktif
    st.catat(1, k[0], GERAK, t=t2 + 0.5)
    assert not ps.boleh_hemat(t2 + 0.5, 0, False)                             # gerak sensor: laju penuh
    st.catat(1, k[0], {**TENANG, "tingkat": "tanpa_data"}, t=t2 + 60.0)
    assert not ps.boleh_hemat(t2 + 60.0, 0, False)                            # sensor bermasalah: jangan hemat


TANPA_DATA = {**TENANG, "tingkat": "tanpa_data", "paket": 0}


def _jalankan(ps, st, k, pola, t=0.0):
    """pola: daftar (laporan, detik); tiap detik satu laporan lalu satu penilaian tanpa orang. Mengembalikan [(t, hemat)]."""
    hasil = []
    for lapor, n in pola:
        for _ in range(n):
            st.catat(1, k[0], lapor, t=t)
            hasil.append((t, ps.boleh_hemat(t, 0, False)))
            t += 1.0
    return hasil


def test_putus_data_singkat_hanya_menjeda_hitungan_tenang_bukan_mengulangnya():
    """Uji nyata papan: data hilang 3-5 dtk kira-kira tiap 25 dtk. Selama putus laju penuh; sesudahnya hitungan tenang berlanjut."""
    st, k = StatusSensor(), ["sensor:3:0"]
    ps = PemicuSensor(st, 1, k, hemat=True)
    h = dict(_jalankan(ps, st, k, [(TENANG, 20), (TANPA_DATA, 5), (TENANG, 20)]))
    assert not any(h[t] for t in range(20, 25))                               # selama putus: tidak hemat
    assert not h[34.0] and h[35.0]                                            # 20 dtk sebelum + 10 dtk sesudah = 30 dtk tenang
    st2 = StatusSensor()
    ps2 = PemicuSensor(st2, 1, k, hemat=True)
    lama = int(PUTUS_SINGKAT_S) + 2
    h2 = dict(_jalankan(ps2, st2, k, [(TENANG, 20), (TANPA_DATA, lama), (TENANG, 40)]))
    mulai = 20 + lama
    assert not h2[mulai + TENANG_HEMAT_S - 1] and h2[mulai + TENANG_HEMAT_S]  # putus lama: mulai lagi dari nol
    st3 = StatusSensor()
    ps3 = PemicuSensor(st3, 1, k, hemat=True)
    h3 = dict(_jalankan(ps3, st3, k, [(TENANG, 20), (TANPA_DATA, 3), (GERAK, 1), (TENANG, 45)]))
    assert not h3[24 + GERAK_TAHAN_S + TENANG_HEMAT_S - 1] and h3[24 + GERAK_TAHAN_S + TENANG_HEMAT_S]  # gerak tetap mengulang


# ------------------------------------------------------------------------------------------ sesi kamera
class Jam:
    t = 0.0

    def __call__(self):
        return self.t


class PoseKosong:
    def detect(self, frame):
        return []


def _jpeg():
    return cv2.imencode(".jpg", np.zeros((90, 160, 3), np.uint8))[1].tobytes()


def test_sesi_kamera_menilai_pelan_saat_hemat_dan_penuh_lagi_saat_ada_gerak(tmp_path):
    jam = Jam()
    toko = Toko(tmp_path / "cloud.db")
    toko.daftar_sekolah("SMP", "a@b.id", "sandi-panjang-1")
    riwayat = Riwayat(tmp_path / "riwayat", keep_clips=False)
    s = SesiKamera(Engine(Config(), None, PoseKosong(), riwayat=riwayat), riwayat, toko, toko.perangkat_browser(1), clock=jam)
    st = StatusSensor(clock=jam)
    s.pemicu_sensor = PemicuSensor(st, 1, ["sensor:3:0"], hemat=True)

    def detik(dari, sampai, data):
        dinilai = 0
        jam.t = dari
        while jam.t < sampai - 1e-9:
            if abs(jam.t - round(jam.t)) < 1e-6:
                st.catat(1, "sensor:3:0", data, t=jam.t)
            r = s.proses(_jpeg())
            dinilai += not r.get("dilewati")
            jam.t = round(jam.t + 0.1, 3)
        return dinilai, r

    n, _ = detik(0.0, 31.0, TENANG)
    assert n >= 300                                                           # belum 30 dtk sepi: penuh (10 per dtk di tes ini)
    n, r = detik(31.0, 41.0, TENANG)
    assert n <= 10 / HEMAT_ANTAR_S + 1 and r.get("hemat") is True             # hemat: ±2 per dtk
    n, r = detik(41.0, 43.0, GERAK)
    assert n >= 19 and not r.get("hemat")                                     # gerak: kembali penuh seketika
    riwayat.close()
    toko.tutup()


# ------------------------------------------------------------------------------------------ pindai AI
class SensorTetap:
    def __init__(self, gerak):
        self._gerak = gerak

    def gerak(self, t):
        return self._gerak

    def ringkas(self, t, t0, t1):
        return [{"sensor": "sensor:3:0", "dt": -1.0, **GERAK}]


@pytest.mark.parametrize("gerak_sensor,jumlah,diam,harap", [
    (True, 1, True, ["sensor"]),            # satu orang diam: pindai biasa tidak jalan, gerak sensor memicu
    (False, 1, True, []),                   # tanpa gerak sensor: sama seperti dulu
    (True, 0, True, []),                    # tanpa orang terdeteksi tidak ada yang dikirim: kepala tidak bisa dipikselkan
])
def test_gerak_sensor_memicu_pindai_ai_dan_ringkasan_csi_ikut_disimpan(sekolah, gerak_sensor, jumlah, diam, harap):
    toko, riwayat, tmp_path = sekolah
    palsu = Palsu({"u-sumo": {"kejadian": "bukan", "keyakinan": 0.95, "alasan": "berjalan"}, "u-oa": {"kejadian": "bukan"}})
    v = penentu(toko, riwayat, palsu, tmp_path)
    v.sensor = lambda: SensorTetap(gerak_sensor)
    t0 = time.monotonic() - 4.0
    isi_cincin(riwayat, t0, 30, gerak=not diam, jumlah=jumlah)
    for k in range(10):
        v.amati(t0 + 1.0 + k * 0.1, "", False)
    if not harap:
        time.sleep(0.5)
        assert palsu.panggilan == []
    else:
        assert tunggu(lambda: toko.ringkasan_ai(0)["jumlah"])
        assert toko.ringkasan_ai(0)["per_pemicu"] == {"sensor": 1}
        berkas = list((tmp_path / "latih" / "1").glob("*.jsonl.gz"))
        data = json.loads(gzip.open(berkas[0], "rt", encoding="utf-8").read().splitlines()[0])
        assert data["pemicu"] == "sensor" and data["csi"] == [{"sensor": "sensor:3:0", "dt": -1.0, **GERAK}]
    v.tutup()


def test_pindai_karena_sensor_tetap_berjeda_seperti_pindai_biasa(sekolah):
    toko, riwayat, tmp_path = sekolah
    palsu = Palsu({"u-sumo": {"kejadian": "bukan", "keyakinan": 0.95}, "u-oa": {"kejadian": "bukan"}})
    v = penentu(toko, riwayat, palsu, tmp_path)
    v.sensor = lambda: SensorTetap(True)
    t0 = time.monotonic() - 4.0
    isi_cincin(riwayat, t0, 30, gerak=False, jumlah=1)
    for k in range(25):                                                       # 2,5 dtk dengan gerak sensor terus-menerus
        v.amati(t0 + 1.0 + k * 0.1, "", False)
    assert tunggu(lambda: toko.ringkasan_ai(0)["jumlah"])
    time.sleep(0.3)
    assert toko.ringkasan_ai(0)["jumlah"] == 1 and len(palsu.panggilan) == 1  # sekali, bukan tiap frame
    v.tutup()


# ------------------------------------------------------------------------------------------ toko + API
def test_toko_menyimpan_kaitan_sensor_dan_hemat_tanpa_mengubah_isian_lain(tmp_path):
    t = Toko(tmp_path / "x.db")
    t._db.execute("INSERT INTO sekolah (id, nama, dibuat) VALUES (1, 'A', 0)")
    assert t.atur_kamera(1, "browser") == {"zona": None, "posisi": "dada", "sensor": [], "hemat": False}
    t.simpan_atur_kamera(1, "browser", posisi="tinggi")
    t.simpan_atur_kamera(1, "browser", sensor=["sensor:3:0"], hemat=True)
    assert t.atur_kamera(1, "browser") == {"zona": None, "posisi": "tinggi", "sensor": ["sensor:3:0"], "hemat": True}
    t._db.close()


def test_basis_data_lama_tanpa_kolom_sensor_tetap_terbaca(tmp_path):
    import sqlite3
    db = sqlite3.connect(tmp_path / "lama.db")
    db.executescript("CREATE TABLE kamera_atur (sekolah_id INTEGER NOT NULL, kunci TEXT NOT NULL, zona TEXT, "
                     "posisi TEXT NOT NULL DEFAULT 'dada', PRIMARY KEY (sekolah_id, kunci));"
                     "INSERT INTO kamera_atur VALUES (1, 'browser', NULL, 'tinggi');")
    db.commit()
    db.close()
    t = Toko(tmp_path / "lama.db")
    assert t.atur_kamera(1, "browser") == {"zona": None, "posisi": "tinggi", "sensor": [], "hemat": False}
    t.tutup()


@pytest.fixture
def lingkungan(tmp_path):
    toko = Toko(tmp_path / "cloud.db")
    app = create_app(toko, kode_daftar="undangan-rahasia-sekolah")
    pasang_kamera(app, toko, tmp_path, buat_engine=engine_tiruan, kapasitas=Kapasitas(4, 4))
    with TestClient(app) as c:
        guru, dev = daftar_dan_pasang(c)
        h = {"Authorization": "Bearer " + guru}
        pid = c.get("/api/perangkat", headers=h).json()["perangkat"][0]["id"]
        yield c, h, dev, pid, app
    toko.tutup()


def test_admin_mengaitkan_sensor_ke_kamera_dan_kaitannya_langsung_dipakai(lingkungan):
    c, h, dev, pid, app = lingkungan
    kamera, sensor = f"cctv:{pid}:0", f"sensor:{pid}:0"
    with c.websocket_connect("/ws/penghubung") as s:
        s.send_json({"token": dev, "kamera": [{"id": 0, "nama": "Kelas 7A"}], "sensor": [{"id": 0, "nama": "Papan 1"}]})
        assert s.receive_json()["ok"] is True
        s.send_text(json.dumps({"sensor": [{"id": 0, **GERAK}]}))
        assert tunggu(lambda: app.state.status_sensor.keadaan(1, [sensor], time.monotonic()) == "gerak", 5)
        r = c.get("/api/kamera/pengaturan", params={"kunci": kamera}, headers=h).json()
        assert r["sensor"] == [] and r["hemat"] is False
        assert r["pilihan_sensor"] == [{"kunci": sensor, "nama": "Papan 1", "tingkat": "ada_gerak", "aktif": True}]
        for salah in ([sensor] * 5, ["sensor:abc"], "sensor:1:0", [1]):
            assert c.post("/api/kamera/pengaturan", json={"kunci": kamera, "sensor": salah}, headers=h).status_code == 400
        assert c.post("/api/kamera/pengaturan", json={"kunci": kamera, "hemat": "ya"}, headers=h).status_code == 400
        r = c.post("/api/kamera/pengaturan", json={"kunci": kamera, "sensor": [sensor], "hemat": True}, headers=h).json()
        assert r["ok"] and r["sensor"] == [sensor] and r["hemat"] is True
        sesi = app.state.sesi_aktif[(1, f"cctv{pid}-0")]
        assert sesi.pemicu_sensor is not None and sesi.pemicu_sensor.gerak(time.monotonic())
    r = c.get("/api/kamera/pengaturan", params={"kunci": kamera}, headers=h)
    assert r.status_code == 404                                               # kamera mati; kaitan tetap tersimpan untuk sesi berikutnya
    assert app.state.status_sensor.keadaan(1, [sensor], time.monotonic()) == "tak_pasti"     # penghubung putus: sensor dilupakan

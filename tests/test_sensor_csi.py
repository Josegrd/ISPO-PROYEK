"""Sensor WiFi (ESP32 + esp-csi): parser baris serial, turbulensi, kalibrasi, histeresis, uji jalan-lawan-diam, dan jalur ke halaman guru.
Tanpa papan sungguhan: baris CSI sintetis mengikuti bentuk yang tercantum di dokumentasi esp-csi (25 kolom, data larik dalam kutip)."""
import asyncio
import json
import time

import numpy as np
import pytest
import websockets

from cloud.pemroses import _daftar_sensor_sah, _ringkas_sensor_sah
from penghubung import csi, inti
from penghubung.csi import Penilai, Sensor, auc, buat_dasar, nilai_uji, p_permutasi, parse_csi, turbulensi

from .test_audio_cctv import SumberGambar, guru_dan_relay, server

RNG = np.random.default_rng(3)


class Jam:
    t = 0.0

    def __call__(self):
        return self.t


def sensor_baru(*a, **kw):
    """Sensor dengan jam tiruan yang ikut maju bersama paket (status() memakai jam yang sama dengan paketnya)."""
    jam = Jam()
    s = Sensor(*a, clock=jam, **kw)
    s.jam = jam
    return s


def baris(isi, seq=0, rssi=-40, panjang=None):
    """Baris CSI_DATA dengan 25 kolom seperti header csi_recv_router."""
    isi = [int(x) for x in isi]
    kol = ["CSI_DATA", str(seq), "94:d9:b3:80:8c:81", str(rssi), "11", "1", "6", "1", "0", "1", "0", "1", "0", "0", "-93", "0", "13", "2",
           "2751923", "0", "67", "0", str(len(isi) if panjang is None else panjang), "1", '"' + json.dumps(isi).replace(" ", "") + '"']
    return ",".join(kol)


def isi_paket(goyang, n=64):
    """128 angka (64 subcarrier): amplitudo dasar + goyangan acak sebesar `goyang` (pecahan)."""
    dasar = 20 + 5 * np.sin(np.arange(n) / 5)
    amp = dasar * (1 + goyang * RNG.standard_normal(n))
    sudut = RNG.uniform(0, 2 * np.pi, n)
    out = np.empty(2 * n)
    out[0::2], out[1::2] = amp * np.sin(sudut), amp * np.cos(sudut)
    return np.round(out).astype(int)


def umpan(sensor, detik, goyang, mulai=0.0, laju=30):
    """`detik` detik paket pada `laju` paket/detik dengan goyangan tertentu."""
    for i in range(int(detik * laju)):
        if hasattr(sensor, "jam"):
            sensor.jam.t = mulai + i / laju
        sensor.masuk_baris(baris(isi_paket(goyang), seq=i), t=mulai + i / laju)
    return mulai + detik


# ------------------------------------------------------------------------------------------ parser
def test_a_documented_csi_line_becomes_amplitudes_whatever_the_pair_order():
    a = np.array([3, 4, 0, 5, -6, 8, 0, 0, 5, 12, 8, 15])
    p = parse_csi(baris(a, rssi=-30), 1.0)
    assert p.rssi == -30 and np.allclose(p.amp, [5, 5, 10, 0, 13, 17])
    q = parse_csi(baris(a.reshape(-1, 2)[:, ::-1].ravel()), 1.0)          # pasangan dibalik: amplitudo sama
    assert np.allclose(p.amp, q.amp)


@pytest.mark.parametrize("buruk", [
    "", "INFO: wifi connected", "CSI_DATA,1,2,3",                              # bukan CSI atau kolom kurang
    baris([1, 2, 3, 4, 5, 6, 7, 8], panjang=10),                                # len tidak cocok dengan isi
    baris([1] * 9, panjang=9),                                                  # ganjil
    baris([1, 2, 3], panjang=3),                                                # terlalu pendek
    baris(list(range(8))).replace(",-40,", ",abc,"),                              # RSSI bukan angka
    "CSI_DATA," + ",".join(["x"] * 22) + ',8,1,"[1,2,3,a,5,6,7,8]"',
])
def test_garbled_or_partial_lines_are_dropped_not_crashed(buruk):
    assert parse_csi(buruk, 0.0) is None


def test_huge_or_nonfinite_payloads_are_refused():
    assert parse_csi(baris([1] * 2000, panjang=2000), 0.0) is None
    assert parse_csi(baris([1e39, 1, 1, 1, 1, 1, 1, 1]), 0.0) is None


# ------------------------------------------------------------------------------------------ turbulensi
def test_a_steady_channel_is_calm_and_a_wobbling_one_is_turbulent():
    def jendela(goyang):
        s = Sensor("k")
        umpan(s, 1.0, goyang)
        return [parse_csi(baris(isi_paket(goyang)), 0) for _ in range(30)]
    tenang, gerak = turbulensi(jendela(0.01)), turbulensi(jendela(0.15))
    assert tenang < 0.05 < gerak and gerak > 3 * tenang


def test_overall_gain_changes_do_not_look_like_motion():
    dasar = [parse_csi(baris(isi_paket(0.01)), 0) for _ in range(30)]
    naik = [csi.Paket(p.t, p.rssi, p.amp * (1 + 0.5 * i / 30)) for i, p in enumerate(dasar)]            # penguatan merayap naik 50%
    assert turbulensi(naik) < 2 * turbulensi(dasar) + 0.01


def test_too_few_packets_give_no_value():
    assert turbulensi([parse_csi(baris(isi_paket(0.05)), 0) for _ in range(csi.MIN_PAKET - 1)]) is None


# ------------------------------------------------------------------------------------------ kalibrasi dan status
def sensor_terkalibrasi():
    s = sensor_baru("Kelas 7A")
    t = umpan(s, 20, 0.01)                                                      # 20 detik ruangan tenang
    assert s.status()["tingkat"] == "belum_kalibrasi"
    dasar = s.kalibrasi()
    assert dasar is not None and dasar["n"] >= csi.MIN_KALIBRASI
    return s, t


def test_it_needs_a_calibration_before_it_says_anything_about_motion():
    s = sensor_baru("k")
    umpan(s, 6, 0.2)
    assert s.status()["tingkat"] == "belum_kalibrasi"
    assert s.kalibrasi() is None                                                # data tenang terlalu sedikit


def test_motion_raises_the_status_and_calm_brings_it_back_with_hysteresis():
    s, t = sensor_terkalibrasi()
    assert s.status()["tingkat"] == "tenang"
    t = umpan(s, 6, 0.2, mulai=t)
    assert s.status()["tingkat"] == "ada_gerak" and s.status()["skor"] > csi.Z_MASUK
    t = umpan(s, 1.2, 0.01, mulai=t)
    assert s.status()["tingkat"] == "ada_gerak"                                 # satu detik tenang belum cukup (histeresis)
    t = umpan(s, 6, 0.01, mulai=t)
    assert s.status()["tingkat"] == "tenang"


def test_a_single_noisy_second_does_not_raise_an_alarm_like_flicker():
    s, t = sensor_terkalibrasi()
    t = umpan(s, 1.0, 0.25, mulai=t)
    t = umpan(s, 5, 0.01, mulai=t)
    assert s.status()["tingkat"] == "tenang"


def test_when_packets_stop_the_status_says_so():
    s, t = sensor_terkalibrasi()
    s.jam.t = t + 10
    assert s.status()["tingkat"] == "tanpa_data" and s.status()["paket"] == 0


def test_unrecognised_lines_are_counted_and_never_stop_the_sensor():
    s = Sensor("k")
    for i in range(20):
        s.masuk_baris("I (1234) wifi: connected", t=i * 0.1)
    s.masuk_baris(baris(isi_paket(0.01)), t=3.0)
    assert s.baris_tak_dikenal == 20 and s.paket_total == 1


def test_the_baseline_can_be_saved_and_reused_after_a_restart():
    s, _ = sensor_terkalibrasi()
    baru = Sensor("Kelas 7A", dasar=json.loads(json.dumps(s.penilai.dasar)))
    assert baru.penilai.status == "tenang" and Penilai(buat_dasar(s.ambil_turbulensi())).dasar["median"] > 0


# ------------------------------------------------------------------------------------------ pembaca serial dan rekaman
class SerialTiruan:
    def __init__(self, daftar):
        self.daftar, self.ditutup = [(d + "\n").encode() for d in daftar], False

    def readline(self):
        if self.daftar:
            time.sleep(0.001)
            return self.daftar.pop(0)
        time.sleep(0.05)
        return b""

    def close(self):
        self.ditutup = True


def test_the_serial_thread_reads_lines_and_releases_the_port():
    lines = [baris(isi_paket(0.01), seq=i) for i in range(200)]
    port = SerialTiruan(lines)
    s = Sensor("k", "/dev/uji", buka=lambda p, b: port)
    s.mulai()
    mulai = time.monotonic()
    while s.paket_total < 200 and time.monotonic() - mulai < 5:
        time.sleep(0.02)
    s.tutup()
    assert s.paket_total == 200 and port.ditutup


def test_an_unplugged_or_missing_port_is_reported_and_retried_without_crashing():
    percobaan = []

    def buka(p, b):
        percobaan.append(1)
        raise OSError("tidak ada perangkat")
    s = Sensor("k", "/dev/hilang", buka=buka)
    s.mulai()
    mulai = time.monotonic()
    while not s.galat and time.monotonic() - mulai < 3:
        time.sleep(0.02)
    s.tutup()
    assert "OSError" in s.galat and percobaan


def test_a_missing_pyserial_gives_an_install_hint():
    def buka(p, b):
        raise ImportError("serial")
    s = Sensor("k", "p", buka=buka)
    s.mulai()
    mulai = time.monotonic()
    while not s.galat and time.monotonic() - mulai < 3:
        time.sleep(0.02)
    s.tutup()
    assert "pip install pyserial" in s.galat


def test_the_recording_file_gets_one_row_per_second_with_the_label(tmp_path):
    s = sensor_baru("k", rekam=tmp_path / "rekam.csv")
    s.label = "diam"
    umpan(s, 5, 0.01)
    baris_csv = (tmp_path / "rekam.csv").read_text().splitlines()
    assert baris_csv[0].startswith("waktu,turbulensi") and len(baris_csv) >= 4 and baris_csv[1].endswith(",diam")
    assert "CSI_DATA" not in "".join(baris_csv)                                  # data CSI mentah tidak direkam, hanya ringkasan


# ------------------------------------------------------------------------------------------ uji jalan-lawan-diam
def test_the_walk_vs_still_test_accepts_a_real_separation_and_rejects_noise():
    rng = np.random.default_rng(1)
    bagus = [{"diam": list(rng.normal(0.02, 0.002, 30)), "jalan": list(rng.normal(0.08, 0.01, 30))} for _ in range(2)]
    ok = nilai_uji(bagus)
    assert ok["layak"] is True and all(h["auc"] > 0.95 and h["p"] < 0.01 for h in ok["putaran"])
    acak = [{"diam": list(rng.normal(0.05, 0.01, 30)), "jalan": list(rng.normal(0.05, 0.01, 30))} for _ in range(2)]
    assert nilai_uji(acak)["layak"] is False                                      # tidak ada pemisahan: tidak layak


def test_the_test_rejects_a_reversed_or_inconsistent_direction_like_the_ruview_result():
    rng = np.random.default_rng(2)
    terbalik = [{"diam": list(rng.normal(0.02, 0.002, 30)), "jalan": list(rng.normal(0.08, 0.01, 30))},
                {"diam": list(rng.normal(0.08, 0.01, 30)), "jalan": list(rng.normal(0.02, 0.002, 30))}]
    assert nilai_uji(terbalik)["layak"] is False


def test_too_little_data_is_never_a_pass():
    assert nilai_uji([{"diam": [0.01] * 5, "jalan": [0.9] * 5}])["layak"] is False and nilai_uji([])["layak"] is False
    assert auc([], [1.0]) != auc([], [1.0]) and p_permutasi([1, 2], [3, 4]) != p_permutasi([1, 2], [3, 4])      # NaN


# ------------------------------------------------------------------------------------------ validasi di server
def test_the_server_only_accepts_sane_sensor_lists_and_summaries():
    assert _daftar_sensor_sah(None) == {} and _daftar_sensor_sah([{"id": 0, "nama": "Kelas"}]) == {0: "Kelas"}
    for buruk in ("x", [{"id": 0, "nama": ""}], [{"id": 9, "nama": "a"}], [{"id": 0, "nama": "a"}, {"id": 0, "nama": "b"}],
                  [{"id": True, "nama": "a"}], [{"id": 0, "nama": "a\x00"}], [{"id": i, "nama": "a"} for i in range(5)], [5]):
        assert _daftar_sensor_sah(buruk) is None
    sah = {0: "Kelas"}
    ok = _ringkas_sensor_sah({"id": 0, "tingkat": "ada_gerak", "skor": 5.2, "paket": 31, "rssi": -50}, sah)
    assert ok == (0, {"tingkat": "ada_gerak", "skor": 5.2, "paket": 31, "rssi": -50, "rv": None})
    for buruk in ({"id": 1, "tingkat": "tenang", "skor": 0, "paket": 1, "rssi": -1}, {"id": 0, "tingkat": "menyala", "skor": 0, "paket": 1, "rssi": -1},
                  {"id": 0, "tingkat": "tenang", "skor": "x", "paket": 1, "rssi": -1}, {"id": 0, "tingkat": "tenang", "skor": float("nan"), "paket": 1, "rssi": -1},
                  {"id": 0, "tingkat": "tenang", "skor": True, "paket": 1, "rssi": -1}, "bukan dict"):
        assert _ringkas_sensor_sah(buruk, sah) is None
    besar = _ringkas_sensor_sah({"id": 0, "tingkat": "tenang", "skor": 9e9, "paket": 9e9, "rssi": 50}, sah)[1]
    assert besar["skor"] == 99.0 and besar["paket"] == 10000 and besar["rssi"] == 0                     # nilai ekstrem dijepit


# ------------------------------------------------------------------------------------------ ujung ke ujung
class SensorTiruan:
    """Pengganti Sensor nyata untuk relay: status tetap, tanpa serial."""

    def __init__(self, cfg, tingkat="ada_gerak"):
        self.nama, self.tingkat, self.ditutup = cfg["nama"], tingkat, False

    def status(self):
        return {"tingkat": self.tingkat, "skor": 6.5, "paket": 31, "rssi": -48}

    def tutup(self):
        self.ditutup = True


async def lihat_sensor(base, token_guru, hasil, selesai):
    async with websockets.connect(base.replace("http://", "ws://") + "/ws/pantau", origin=base) as ws:
        await ws.send(json.dumps({"token": token_guru}))
        while not selesai.is_set():
            try:
                hasil.append(json.loads(await asyncio.wait_for(ws.recv(), 0.3)))
            except asyncio.TimeoutError:
                pass


def test_a_sensor_only_relay_reaches_the_teachers_page_and_disappears_when_it_stops(tmp_path):
    with server(tmp_path) as (base, app, _):
        guru, token = guru_dan_relay(base)
        konfig = {"server": base, "token": token, "kamera": [], "sensor": [{"id": 0, "nama": "Kelas 7A", "port": "/dev/uji"}]}
        pesan, log, dibuat = [], [], []

        def buka_sensor(cfg):
            dibuat.append(SensorTiruan(cfg))
            return dibuat[-1]

        async def jalan():
            henti, selesai = asyncio.Event(), asyncio.Event()
            lihat = asyncio.create_task(lihat_sensor(base, guru, pesan, selesai))
            relay = asyncio.create_task(inti.jalankan(konfig, henti=henti, log=log.append, buka_sensor=buka_sensor))
            mulai = time.monotonic()
            while not any(p.get("tipe") == "sensor" for p in pesan) and time.monotonic() - mulai < 10:
                await asyncio.sleep(0.1)
            henti.set()
            await asyncio.wait_for(relay, 10)
            mulai = time.monotonic()
            while not any(p.get("tipe") == "sensor_hilang" for p in pesan) and time.monotonic() - mulai < 5:
                await asyncio.sleep(0.1)
            selesai.set()
            await asyncio.wait_for(lihat, 10)

        asyncio.run(jalan())
        s = next(p for p in pesan if p.get("tipe") == "sensor")
        assert s["nama"] == "Kelas 7A" and s["tingkat"] == "ada_gerak" and s["skor"] == 6.5 and s["kunci"].startswith("sensor:")
        assert any(p.get("tipe") == "sensor_hilang" and p["kunci"] == s["kunci"] for p in pesan)         # tidak ada sensor hantu
        assert dibuat[0].ditutup and any("Sensor WiFi: Kelas 7A" in b for b in log)
        assert app.state.hub.snapshot_sensor(1) == []


def test_cameras_and_a_sensor_can_share_one_relay_and_the_sensor_never_blocks_the_video(tmp_path):
    with server(tmp_path) as (base, app, _):
        guru, token = guru_dan_relay(base)
        konfig = {"server": base, "token": token, "kamera": [{"id": 0, "nama": "Kelas 7A", "url": "x"}],
                  "sensor": [{"id": 0, "nama": "Sensor A", "port": "/dev/uji"}]}

        async def jalan():
            henti = asyncio.Event()
            relay = asyncio.create_task(inti.jalankan(konfig, buka_sumber=SumberGambar, henti=henti, log=lambda *_: None,
                                                      buka_sensor=lambda cfg: SensorTiruan(cfg, "tenang")))
            mulai = time.monotonic()
            while time.monotonic() - mulai < 10:
                kam, sen = app.state.hub.snapshot(1), app.state.hub.snapshot_sensor(1)
                if kam and kam[0]["status"] and sen:
                    break
                await asyncio.sleep(0.1)
            hasil = (app.state.hub.snapshot(1), app.state.hub.snapshot_sensor(1))
            henti.set()
            await asyncio.wait_for(relay, 10)
            return hasil

        kam, sen = asyncio.run(jalan())
        assert kam[0]["nama"] == "Kelas 7A" and kam[0]["status"]["bar"] in ("aman", "tidak_dinilai")
        assert sen[0]["nama"] == "Sensor A" and sen[0]["tingkat"] == "tenang"


def test_a_school_never_sees_another_schools_sensor(tmp_path):
    with server(tmp_path) as (base, app, _):
        guru_a, token_a = guru_dan_relay(base, "a@b.id", "Sekolah A")
        guru_b, _ = guru_dan_relay(base, "b@b.id", "Sekolah B")
        konfig = {"server": base, "token": token_a, "kamera": [], "sensor": [{"id": 0, "nama": "Rahasia A", "port": "p"}]}
        lihat_b = []

        async def jalan():
            henti, selesai = asyncio.Event(), asyncio.Event()
            b = asyncio.create_task(lihat_sensor(base, guru_b, lihat_b, selesai))
            relay = asyncio.create_task(inti.jalankan(konfig, henti=henti, log=lambda *_: None, buka_sensor=lambda cfg: SensorTiruan(cfg)))
            mulai = time.monotonic()
            while not app.state.hub.snapshot_sensor(1) and time.monotonic() - mulai < 10:
                await asyncio.sleep(0.1)
            await asyncio.sleep(1.5)
            henti.set()
            await asyncio.wait_for(relay, 10)
            selesai.set()
            await asyncio.wait_for(b, 10)

        asyncio.run(jalan())
        assert lihat_b and "Rahasia A" not in repr(lihat_b)


def test_the_config_keeps_up_to_four_sensors_and_validates_their_fields(tmp_path, monkeypatch):
    monkeypatch.setenv("SAHABAT_PENGHUBUNG_DIR", str(tmp_path))
    data = inti.muat()
    assert data["sensor"] == []
    for i in range(4):
        assert inti.tambah_sensor(data, f"S{i}", f"/dev/cu.usb{i}", 921600) == i
    with pytest.raises(inti.PenghubungError):
        inti.tambah_sensor(data, "S5", "/dev/x", 921600)
    assert inti.hapus_sensor(data, 1) and inti.tambah_sensor(data, "Baru", "/dev/y", 115200) == 1
    for buruk in (("", "/dev/x", 921600), ("A", "", 921600), ("A", "/dev/x", 5), ("A", "/dev/x", True), ("A", "/dev/x\n", 115200)):
        with pytest.raises(inti.PenghubungError):
            inti.tambah_sensor(inti.muat(), *buruk)
    inti.simpan(data)
    assert len(inti.muat()["sensor"]) == 4


# ------------------------------------------------------------------------------------------ CLI
from types import SimpleNamespace

from penghubung import __main__ as cli


def argumen(aksi, **kw):
    dasar = dict(aksi=aksi, nomor=None, nama=None, port=None, baud=921600, detik=12, rekam=None)
    return SimpleNamespace(**{**dasar, **kw})


class SensorCli:
    """Sensor tiruan untuk CLI: turbulensi mengikuti fase yang sedang diminta (label)."""

    def __init__(self, cfg, rata_diam=0.02, rata_jalan=0.08, galat=""):
        self.nama, self.label, self.galat, self.ditutup = cfg["nama"], "", galat, False
        self._nilai, self._rd, self._rj, self._rng = [], rata_diam, rata_jalan, np.random.default_rng(5)
        self.dasar_dipakai = None

    def kosongkan_turbulensi(self):
        self._nilai = []

    def ambil_turbulensi(self):
        rata = self._rj if self.label == "jalan" else self._rd
        return list(self._rng.normal(rata, rata * 0.1, 30)) if rata else []

    def kalibrasi(self):
        from penghubung.csi import buat_dasar
        return buat_dasar(self.ambil_turbulensi())

    def status(self):
        return {"tingkat": "tenang", "skor": 0.5, "paket": 30, "rssi": -50}

    def tutup(self):
        self.ditutup = True


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("SAHABAT_PENGHUBUNG_DIR", str(tmp_path / "konfig"))


def test_add_list_and_remove_a_sensor_from_the_command_line(folder):
    keluar = []
    assert cli.perintah_sensor(argumen("tambah", nama="Kelas 7A", port="/dev/cu.usbserial-1"), tampil=keluar.append) == 0
    assert inti.muat()["sensor"] == [{"id": 0, "nama": "Kelas 7A", "port": "/dev/cu.usbserial-1", "baud": 921600}]
    cli.perintah_sensor(argumen("daftar"), tampil=keluar.append)
    assert any("BELUM dikalibrasi" in b for b in keluar)
    assert cli.perintah_sensor(argumen("hapus", nomor=0), tampil=keluar.append) == 0 and inti.muat()["sensor"] == []
    assert cli.perintah_sensor(argumen("hapus", nomor=3), tampil=keluar.append) == 1
    with pytest.raises(inti.PenghubungError):
        cli.perintah_sensor(argumen("tambah"), tampil=keluar.append)                      # tanpa --nama dan --port


def test_calibration_saves_the_baseline_for_that_sensor(folder):
    data = inti.muat()
    inti.tambah_sensor(data, "Kelas 7A", "/dev/x", 921600)
    inti.simpan(data)
    keluar = []
    kode = cli.perintah_sensor(argumen("kalibrasi"), tampil=keluar.append, buat=lambda cfg: SensorCli(cfg), tidur=lambda s: None)
    assert kode == 0 and inti.muat()["sensor"][0]["dasar"]["median"] > 0
    cli.perintah_sensor(argumen("daftar"), tampil=keluar.append)
    assert any("dikalibrasi" in b and "BELUM" not in b for b in keluar)


def test_calibration_with_no_data_points_at_the_port_and_baud(folder):
    data = inti.muat()
    inti.tambah_sensor(data, "Kelas 7A", "/dev/x", 921600)
    inti.simpan(data)
    keluar = []
    kode = cli.perintah_sensor(argumen("kalibrasi"), tampil=keluar.append,
                               buat=lambda cfg: SensorCli(cfg, rata_diam=0), tidur=lambda s: None)
    assert kode == 1 and any("baud" in b for b in keluar) and "dasar" not in inti.muat()["sensor"][0]


def test_the_guided_test_passes_a_real_separation_and_fails_when_there_is_none(folder):
    data = inti.muat()
    inti.tambah_sensor(data, "Kelas 7A", "/dev/x", 921600)
    inti.simpan(data)
    keluar = []
    assert cli.perintah_sensor(argumen("uji"), tampil=keluar.append, buat=lambda cfg: SensorCli(cfg), tidur=lambda s: None) == 0
    assert any("layak dicoba lebih lanjut" in b for b in keluar) and sum("FASE" in b for b in keluar) == 4
    keluar.clear()
    assert cli.perintah_sensor(argumen("uji"), tampil=keluar.append, buat=lambda cfg: SensorCli(cfg, 0.05, 0.05), tidur=lambda s: None) == 2
    assert any("BELUM layak" in b for b in keluar)


def test_the_sensor_is_always_released_even_when_a_step_fails(folder):
    data = inti.muat()
    inti.tambah_sensor(data, "k", "/dev/x", 921600)
    inti.simpan(data)
    dibuat = []

    def buat(cfg):
        dibuat.append(SensorCli(cfg, rata_diam=0))
        return dibuat[-1]
    cli.perintah_sensor(argumen("kalibrasi"), tampil=lambda *_: None, buat=buat, tidur=lambda s: None)
    assert dibuat[0].ditutup


# ------------------------------------------------------------------------------------------ UDP (firmware RuView, ADR-018) dan rekaman mentah
import socket
import struct


def bingkai_adr018(n_sub=192, rssi=-46, magic=0xC5110001, isi=None, antena=1):
    """Bingkai seperti yang diamati dari papan sungguhan: 20 byte header lalu pasangan I/Q int8."""
    head = struct.pack("<IBBHIIbb", magic, 1, antena, n_sub, 2437, 906, rssi, -95) + b"\x00\x14"
    isi = np.round(RNG.normal(10, 3, n_sub * antena * 2)).astype(np.int8).tobytes() if isi is None else isi
    return head + isi


def test_a_real_board_frame_is_decoded_with_header_fields_and_amplitudes():
    p = parse_adr018_(bingkai_adr018(rssi=-46), 1.0)
    assert p.rssi == -46 and len(p.amp) == 192 and p.t == 1.0
    sampel = bytes([0, 0, 8, 9, 6, 13]) + bytes(2 * 189 * 1)
    q = parse_adr018_(bingkai_adr018(isi=sampel[:6] + bytes(378)), 0.0)
    assert np.allclose(q.amp[:3], [0, np.hypot(8, 9), np.hypot(6, 13)])                # sampel dari tangkapan papan


def parse_adr018_(data, t):
    from penghubung.csi import parse_adr018
    return parse_adr018(data, t)


@pytest.mark.parametrize("buruk", [b"", b"\x01\x00\x11\xc5", bingkai_adr018(magic=0xC5110006), bingkai_adr018()[:-1],
                                   bingkai_adr018(n_sub=2, isi=bytes(4)), bingkai_adr018() + b"\x00", bingkai_adr018(antena=0)])
def test_other_packet_kinds_and_truncated_frames_are_ignored(buruk):
    assert parse_adr018_(buruk, 0.0) is None


def test_udp_sources_are_validated(folder):
    from penghubung.csi import parse_udp
    assert parse_udp("udp:5005@192.168.100.40") == ("0.0.0.0", 5005, "192.168.100.40") and parse_udp("udp:5005")[2] is None
    for buruk in ("udp:80", "udp:abc", "udp:5005@bukan-ip", "serial", "udp:99999"):
        with pytest.raises(ValueError):
            parse_udp(buruk)
    data = inti.muat()
    assert inti.tambah_sensor(data, "Papan", "udp:5005@192.168.100.40", 921600) == 0
    with pytest.raises(inti.PenghubungError):
        inti.tambah_sensor(data, "Buruk", "udp:80", 921600)


def _port_bebas():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_the_udp_thread_receives_frames_counts_other_kinds_and_ignores_other_senders():
    port = _port_bebas()
    s = Sensor("papan", f"udp:{port}@127.0.0.1")
    s.mulai()
    time.sleep(0.3)
    kirim = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    for _ in range(40):
        kirim.sendto(bingkai_adr018(), ("127.0.0.1", port))
    for _ in range(5):
        kirim.sendto(bingkai_adr018(magic=0xC5110006), ("127.0.0.1", port))
    mulai = time.monotonic()
    while (s.paket_total < 40 or s.paket_lain < 5) and time.monotonic() - mulai < 5:
        time.sleep(0.02)
    s.tutup()
    assert s.paket_total == 40 and s.paket_lain == 5 and s.paket_asing == 0 and s.galat == ""


def test_frames_from_a_different_address_are_not_used():
    port = _port_bebas()
    s = Sensor("papan", f"udp:{port}@10.9.9.9")                                         # bukan alamat pengirim (127.0.0.1)
    s.mulai()
    time.sleep(0.3)
    kirim = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    for _ in range(10):
        kirim.sendto(bingkai_adr018(), ("127.0.0.1", port))
    mulai = time.monotonic()
    while s.paket_asing < 10 and time.monotonic() - mulai < 5:
        time.sleep(0.02)
    s.tutup()
    assert s.paket_total == 0 and s.paket_asing == 10


def test_a_port_already_in_use_is_reported_not_fatal():
    ditempati = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    ditempati.bind(("0.0.0.0", 0))
    port = ditempati.getsockname()[1]
    s = Sensor("papan", f"udp:{port}")
    s.mulai()
    mulai = time.monotonic()
    while not s.galat and time.monotonic() - mulai < 3:
        time.sleep(0.02)
    s.tutup()
    ditempati.close()
    assert s.galat == "" or "UDP" in s.galat                                            # SO_REUSEADDR dapat berbagi; bila gagal, pesannya jelas


def test_raw_amplitudes_are_saved_with_labels_and_nothing_else(tmp_path):
    s = sensor_baru("k")
    s.nyalakan_mentah()
    s.label = "diam"
    umpan(s, 1.0, 0.01)
    s.label = "jalan"
    umpan(s, 1.0, 0.2, mulai=1.0)
    n = s.simpan_mentah(tmp_path / "m.npz")
    arsip = np.load(tmp_path / "m.npz")
    assert n == 60 and set(arsip.files) == {"waktu", "label", "amp"} and arsip["amp"].shape == (60, 64)
    assert list(arsip["label"][:2]) == ["diam", "diam"] and list(arsip["label"][-2:]) == ["jalan", "jalan"]
    assert sensor_baru("kosong").simpan_mentah(tmp_path / "x.npz") == 0 and not (tmp_path / "x.npz").exists()


# ------------------------------------------------------------------------------------------ data kosong harus gagal dengan jelas
class SensorSepi(SensorCli):
    """Tidak ada paket yang masuk, seperti papan yang mati atau salah alamat."""
    paket_total, paket_lain, paket_asing, baris_tak_dikenal = 0, 3, 7, 0

    def __init__(self, cfg):
        super().__init__(cfg, galat="UDP 5005 tidak bisa dipakai")

    def ambil_turbulensi(self):
        return []


def test_the_test_stops_early_with_a_diagnosis_when_no_packets_arrive(folder):
    data = inti.muat()
    inti.tambah_sensor(data, "k", "udp:5005@192.168.100.40", 921600)
    inti.simpan(data)
    keluar = []
    for aksi in ("uji", "kalibrasi"):
        keluar.clear()
        assert cli.perintah_sensor(argumen(aksi), tampil=keluar.append, buat=lambda cfg: SensorSepi(cfg), tidur=lambda s: None) == 1
        teks = "\n".join(keluar)
        assert "TIDAK ADA DATA" in teks and "target_ip" in teks and "dari alamat lain (diabaikan): 7" in teks and "UDP 5005" in teks
        assert "FASE" not in teks and "KESIMPULAN" not in teks                       # tidak menjalankan fase atau menyimpulkan dari data kosong


def test_an_empty_phase_never_produces_a_verdict(folder):
    data = inti.muat()
    inti.tambah_sensor(data, "k", "/dev/x", 921600)
    inti.simpan(data)

    class Sebagian(SensorCli):
        def ambil_turbulensi(self):
            return [] if self.label == "jalan" else super().ambil_turbulensi()
    keluar = []
    assert cli.perintah_sensor(argumen("uji"), tampil=keluar.append, buat=lambda cfg: Sebagian(cfg), tidur=lambda s: None) == 1
    assert any("GAGAL: tidak ada data pada fase" in b for b in keluar) and not any("KESIMPULAN" in b for b in keluar)


# ------------------------------------------------------------------------ deteksi bawaan RuView (paket vitals)
def paket_vitals(flags=0b101, napas=1850, detak=630000, rssi=-52, orang=1, energi=6.85, skor=6.85, magic=0xC5110002, panjang=32):
    import struct
    d = struct.pack("<IBBHIbB2xffII", magic, 1, flags, napas, detak, rssi, orang, energi, skor, 123456, 0)
    return d[:panjang] if panjang <= 32 else d + b"\0" * (panjang - 32)


def test_parse_vitals_membaca_tata_letak_firmware():
    from penghubung.csi import parse_vitals
    v = parse_vitals(paket_vitals())
    assert v == {"node": 1, "hadir": True, "jatuh": False, "gerak": True, "orang": 1, "napas": 18.5, "detak": 63.0, "rssi": -52,
                 "energi": 6.85, "skor_hadir": 6.85}
    assert parse_vitals(paket_vitals(flags=0b010))["jatuh"] is True and parse_vitals(paket_vitals(flags=0))["hadir"] is False


def test_parse_vitals_menolak_paket_lain_atau_tak_masuk_akal():
    from penghubung.csi import parse_vitals
    assert parse_vitals(paket_vitals(magic=0xC5110001)) is None
    assert parse_vitals(paket_vitals(panjang=31)) is None and parse_vitals(paket_vitals(panjang=33)) is None
    assert parse_vitals(paket_vitals(orang=200)) is None
    assert parse_vitals(paket_vitals(energi=float("nan"))) is None and parse_vitals(b"") is None


def test_sensor_menyimpan_vitals_terbaru_dan_menganggapnya_basi_setelah_lima_detik():
    jam = [100.0]
    s = Sensor("Papan", "udp:5005@1.2.3.4", clock=lambda: jam[0])
    assert s.status()["rv"] is None
    s.terima_datagram(paket_vitals())
    assert s.status()["rv"]["hadir"] is True and s.paket_lain == 0
    jam[0] += 4.9
    assert s.status()["rv"] is not None
    jam[0] += 0.2
    assert s.status()["rv"] is None                                          # papan berhenti mengirim: deteksinya tidak boleh tampak masih hidup


def test_jenis_paket_lain_tetap_dihitung_dan_tidak_memengaruhi_rv():
    s = Sensor("Papan", "udp:5005@1.2.3.4")
    s.terima_datagram(paket_vitals(magic=0xC5110006, panjang=60) if False else b"\x06\x00\x11\xc5" + b"\0" * 56)
    assert s.paket_lain == 1 and s.status()["rv"] is None


def test_server_memvalidasi_rv_dan_tetap_menerima_ringkasan_bila_rv_buruk():
    from cloud.pemroses import _ringkas_sensor_sah
    dasar = {"id": 0, "tingkat": "tenang", "skor": 1.0, "paket": 30, "rssi": -50}
    bagus = {"hadir": True, "jatuh": False, "gerak": True, "orang": 2, "napas": 18.5, "detak": 63.0, "energi": 6.8, "skor_hadir": 6.8, "rssi": -52}
    assert _ringkas_sensor_sah({**dasar, "rv": bagus}, {0: "K"})[1]["rv"] == bagus
    for buruk in ("x", {**bagus, "hadir": 1}, {**bagus, "orang": float("nan")}, {**bagus, "napas": "18"}, {"hadir": True}):
        sah = _ringkas_sensor_sah({**dasar, "rv": buruk}, {0: "K"})
        assert sah is not None and sah[1]["rv"] is None
    kelewatan = _ringkas_sensor_sah({**dasar, "rv": {**bagus, "napas": 9999, "orang": 99, "detak": -5}}, {0: "K"})[1]["rv"]
    assert kelewatan["napas"] == 100.0 and kelewatan["orang"] == 20 and kelewatan["detak"] == 0.0


def test_riwayat_rv_terkumpul_untuk_uji_dan_dapat_dikosongkan():
    s = Sensor("Papan", "udp:5005@1.2.3.4")
    for e in (1.0, 5.5, 9.0):
        s.terima_datagram(paket_vitals(energi=e))
    assert [v["energi"] for v in s.ambil_rv()] == [1.0, 5.5, 9.0]
    s.kosongkan_rv()
    assert s.ambil_rv() == []


def test_pendengar_menerima_salinan_tiap_datagram_dan_yang_rusak_tidak_mengganggu():
    s = Sensor("Papan", "udp:5005@1.2.3.4")
    diterima = []

    def rusak(_):
        raise RuntimeError("tujuan mati")
    s.tambah_pendengar(rusak)
    s.tambah_pendengar(diterima.append)
    paket = paket_vitals()
    s.terima_datagram(paket)
    s.terima_datagram(b"\x01\x02")                                           # jenis tak dikenal pun diteruskan apa adanya
    assert diterima == [paket, b"\x01\x02"] and s.status()["rv"] is not None
    s.hapus_pendengar(diterima.append)
    s.terima_datagram(paket)
    assert len(diterima) == 2


def test_peneruskan_udp_mengirim_datagram_yang_sama_dan_menolak_tujuan_salah():
    import socket
    from penghubung.inti import PenghubungError, peneruskan_udp
    penerima = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    penerima.bind(("127.0.0.1", 0))
    penerima.settimeout(2.0)
    peneruskan_udp(f"127.0.0.1:{penerima.getsockname()[1]}")(b"halo-papan")
    assert penerima.recvfrom(64)[0] == b"halo-papan"
    penerima.close()
    for salah in ("tanpa-port", "127.0.0.1:abc", "127.0.0.1:0", ":5006", "127.0.0.1:70000"):
        with pytest.raises(PenghubungError):
            peneruskan_udp(salah)


# ------------------------------------------------------------------------ papan didaftarkan lewat node ID, pembaca UDP bersama, penemuan papan
def vitals_node(node, energi=5.0):
    import struct
    return struct.pack("<IBBHIbB2xffII", 0xC5110002, node, 0b101, 1800, 600000, -50, 1, energi, energi, 1, 0)


def bebas_udp():
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def tunggu(kondisi, batas=3.0):
    mulai = time.monotonic()
    while time.monotonic() - mulai < batas:
        if kondisi():
            return True
        time.sleep(0.02)
    return kondisi()


def test_spesifikasi_node_dan_node_dalam_datagram():
    from penghubung.csi import node_datagram, node_udp, parse_udp
    assert node_udp("udp:5005#3") == 3 and node_udp("udp:5005") is None and parse_udp("udp:5005#3") == ("0.0.0.0", 5005, None)
    for buruk in ("udp:5005#x", "udp:5005#256", "udp:5005#"):
        with pytest.raises(ValueError):
            node_udp(buruk)
    assert node_datagram(vitals_node(7)) == 7 and node_datagram(b"\x06\x00\x11\xc5\x09") is None and node_datagram(b"ab") is None


def test_dua_papan_di_satu_port_masing_masing_hanya_menerima_node_nya_dan_penemuan_mencatat_keduanya():
    import socket
    from penghubung.csi import PENEMUAN
    port = bebas_udp()
    PENEMUAN.kosongkan()
    a, b = Sensor("A", f"udp:{port}#1"), Sensor("B", f"udp:{port}#2")
    a.mulai(); b.mulai()
    try:
        time.sleep(0.4)                                                                                         # pembaca membuka soketnya
        kirim = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        for _ in range(3):
            kirim.sendto(vitals_node(1, 4.0), ("127.0.0.1", port))
            kirim.sendto(vitals_node(2, 9.0), ("127.0.0.1", port))
        assert tunggu(lambda: a.status()["rv"] is not None and b.status()["rv"] is not None)
        assert a.status()["rv"]["energi"] == 4.0 and b.status()["rv"]["energi"] == 9.0                       # tidak tertukar
        assert a.paket_asing >= 1 and b.paket_asing >= 1                                                       # paket papan lain dihitung asing
        assert {(p["node"], p["vitals"]) for p in PENEMUAN.daftar(0.0, time.monotonic())} == {(1, True), (2, True)}
    finally:
        a.tutup(); b.tutup()
    assert port not in __import__("penghubung.csi", fromlist=["x"]).PenerimaUdp._semua                         # pembaca ditutup bila tak ada sensor


def test_papan_dengan_alamat_ip_lain_ditolak_walau_node_cocok():
    import socket
    port = bebas_udp()
    s = Sensor("A", f"udp:{port}@10.9.9.9")
    s.mulai()
    try:
        time.sleep(0.4)
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(vitals_node(1), ("127.0.0.1", port))
        assert tunggu(lambda: s.paket_asing >= 1) and s.status()["rv"] is None
    finally:
        s.tutup()


def test_pancingan_hanya_mengincar_papan_ruview_di_jaringan_lokal_dan_melupakannya_bila_diam():
    from penghubung.csi import PANCING_BASI_S, PANCING_MAKS, Pancingan
    p = Pancingan(hz=50, kirim=lambda ip: None)
    p.lihat("192.168.1.84", bingkai_adr018(), 0.0)
    p.lihat("8.8.8.8", bingkai_adr018(), 0.0)                                        # alamat internet: tidak pernah dipancing
    p.lihat("127.0.0.1", bingkai_adr018(), 0.0)
    p.lihat("192.168.1.90", b"bukan paket papan", 0.0)
    assert p.tujuan(1.0) == ["192.168.1.84"]
    assert p.tujuan(PANCING_BASI_S + 0.5) == []                                       # papan diam/dicabut: berhenti dipancing
    for i in range(PANCING_MAKS + 5):
        p.lihat(f"10.0.0.{i + 1}", bingkai_adr018(), 100.0)
    assert len(p.tujuan(100.0)) == PANCING_MAKS


def test_pancingan_mengirim_satu_paket_ke_tiap_papan_per_ketukan_dan_galat_kirim_tidak_menghentikannya():
    from penghubung.csi import Pancingan
    terkirim = []
    def kirim(ip):
        terkirim.append(ip)
        if ip == "10.0.0.1":
            raise ConnectionResetError("papan menolak")
    p = Pancingan(hz=50, kirim=kirim)
    p.lihat("10.0.0.1", bingkai_adr018(), 0.0)
    p.lihat("10.0.0.2", bingkai_adr018(), 0.0)
    assert p.tembak(1.0) == 1 and sorted(terkirim) == ["10.0.0.1", "10.0.0.2"]


def test_pancingan_berjalan_di_thread_sendiri_dan_bisa_dimatikan():
    from penghubung.csi import Pancingan
    terkirim = []
    p = Pancingan(hz=100, kirim=terkirim.append)
    p.lihat("10.0.0.7", bingkai_adr018(), time.monotonic())
    p.mulai()
    time.sleep(0.3)
    p.henti()
    n = len(terkirim)
    time.sleep(0.1)
    assert 5 <= n and len(terkirim) == n                                              # berhenti sungguhan
    mati = Pancingan(hz=0, kirim=terkirim.append)
    mati.mulai()
    assert not mati.berjalan()


def test_penerima_udp_mencatat_papan_untuk_dipancing():
    port = _port_bebas()
    s = Sensor("papan", f"udp:{port}")
    s.mulai()
    time.sleep(0.3)
    kirim = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    kirim.sendto(bingkai_adr018(), ("127.0.0.1", port))
    mulai = time.monotonic()
    while s.paket_total < 1 and time.monotonic() - mulai < 5:
        time.sleep(0.02)
    penerima = csi.PenerimaUdp._semua.get(port)
    lihat = penerima.pancingan if penerima else None
    s.tutup()
    assert lihat is not None and lihat.dilihat >= 1                                   # 127.0.0.1 sendiri tidak dipancing, tapi datagramnya sampai ke pancingan

"""Program penghubung CCTV: konfigurasi, alamat Hikvision, pairing dan pengiriman ujung ke ujung (server cloud asli di thread)."""
import asyncio
import contextlib
import os
import stat
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest
import uvicorn

from cloud.app import create_app
from cloud.pemroses import Kapasitas, pasang_kamera
from cloud.store import Toko
from penghubung import __main__ as cli
from penghubung import inti
from penghubung.inti import Berhenti, PenghubungError
from sahabat.config import Config
from sahabat.engine import Engine

UNDANGAN = "undangan-rahasia-sekolah"
SANDI = "sandi-panjang-1"


def args(**kw):
    dasar = dict(nama="Kelas 7A", url=None, onvif=None, merek=None, host=None, port=None, pengguna="sahabat", channel="1",
                 utama=False, sandi_env="SANDI_UJI", lewati_uji=False)
    return SimpleNamespace(**{**dasar, **kw})


@pytest.fixture(autouse=True)
def folder_konfig(tmp_path, monkeypatch):
    monkeypatch.setenv("SAHABAT_PENGHUBUNG_DIR", str(tmp_path / "konfig"))
    monkeypatch.setenv("SANDI_UJI", "rahasia123")
    return tmp_path / "konfig"


# ------------------------------------------------------------------------------------------ konfigurasi
def test_config_roundtrip_is_private_and_missing_file_is_empty(folder_konfig):
    assert inti.muat() == {"server": "", "token": "", "kamera": [], "sensor": []}
    data = {"server": "https://ispo.osaosi.id", "token": "t", "kamera": [], "sensor": []}
    inti.tambah_kamera(data, "Kelas 7A", "rtsp://sahabat:rahasia123@10.0.0.9:554/x")
    inti.simpan(data)
    assert inti.muat() == data
    if os.name != "nt":
        assert stat.S_IMODE((folder_konfig / "konfig.json").stat().st_mode) == 0o600          # memuat sandi kamera dan token
        assert stat.S_IMODE(folder_konfig.stat().st_mode) == 0o700


def test_corrupt_config_is_a_clear_error_not_a_crash(folder_konfig):
    folder_konfig.mkdir()
    (folder_konfig / "konfig.json").write_text("{rusak")
    with pytest.raises(PenghubungError, match="rusak"):
        inti.muat()
    (folder_konfig / "konfig.json").write_text('{"kamera": "bukan daftar"}')
    with pytest.raises(PenghubungError):
        inti.muat()


@pytest.mark.parametrize("url", ["https://ispo.osaosi.id", "https://ispo.osaosi.id/", "http://localhost:8800", "http://127.0.0.1:8800"])
def test_acceptable_server_addresses(url):
    assert inti.server_sah(url).startswith("http")


@pytest.mark.parametrize("url", ["http://ispo.osaosi.id", "ftp://x", "ispo.osaosi.id", "", "https://u:p@ispo.osaosi.id",
                                  "https://ispo.osaosi.id/api", "https://ispo.osaosi.id?x=1"])
def test_unacceptable_server_addresses(url):
    with pytest.raises(PenghubungError):
        inti.server_sah(url)


def test_cameras_get_the_lowest_free_id_up_to_eight():
    data = {"server": "", "token": "", "kamera": []}
    assert [inti.tambah_kamera(data, f"K{i}", f"rtsp://h/{i}") for i in range(8)] == list(range(8))
    with pytest.raises(PenghubungError, match="paling banyak 8"):
        inti.tambah_kamera(data, "K9", "rtsp://h/9")
    assert inti.hapus_kamera(data, 3) and not inti.hapus_kamera(data, 3)
    assert inti.tambah_kamera(data, "Baru", "rtsp://h/baru") == 3                     # nomor yang kosong dipakai lagi


@pytest.mark.parametrize("nama,url", [("", "rtsp://h/x"), ("x" * 41, "rtsp://h/x"), ("a\nb", "rtsp://h/x"), (None, "rtsp://h/x"),
                                       ("Ok", ""), ("Ok", "rtsp://h/\nx")])
def test_bad_camera_name_or_address_is_refused(nama, url):
    with pytest.raises(PenghubungError):
        inti.tambah_kamera({"kamera": []}, nama, url)


@pytest.mark.parametrize("teks,hasil", [("1", [1]), ("1-4", [1, 2, 3, 4]), ("1,3,5", [1, 3, 5]), ("3,1-2,2", [1, 2, 3]), ("64", [64])])
def test_channel_ranges(teks, hasil):
    assert inti.rentang_channel(teks) == hasil


@pytest.mark.parametrize("teks", ["0", "65", "5-2", "a", "", "1-", "1,,2", "100"])
def test_bad_channel_ranges(teks):
    with pytest.raises(PenghubungError):
        inti.rentang_channel(teks)


# ------------------------------------------------------------------------------------------ alamat Hikvision lewat CLI
def uji_ok(stream):
    return {"ok": True, "pesan": "Tersambung: 640×360, 10 fps"}


def test_hikvision_nvr_channels_become_the_right_substream_addresses(folder_konfig):
    perintah = cli.perintah_tambah(args(merek="hikvision", host="192.168.1.64", channel="1-3"), tampil=lambda t: None, uji=uji_ok)
    assert perintah == 0
    kamera = inti.muat()["kamera"]
    assert [k["nama"] for k in kamera] == ["Kelas 7A 1", "Kelas 7A 2", "Kelas 7A 3"]
    assert [k["url"] for k in kamera] == [
        "rtsp://sahabat:rahasia123@192.168.1.64:554/Streaming/Channels/102",
        "rtsp://sahabat:rahasia123@192.168.1.64:554/Streaming/Channels/202",
        "rtsp://sahabat:rahasia123@192.168.1.64:554/Streaming/Channels/302"]


def test_main_stream_flag_and_single_camera_naming(folder_konfig):
    cli.perintah_tambah(args(merek="hikvision", host="10.0.0.5", channel="2", utama=True), tampil=lambda t: None, uji=uji_ok)
    k = inti.muat()["kamera"][0]
    assert k["nama"] == "Kelas 7A" and k["url"].endswith("/Streaming/Channels/201")        # nama tanpa nomor bila hanya satu channel


def test_a_password_with_special_characters_does_not_break_the_address(folder_konfig, monkeypatch):
    monkeypatch.setenv("SANDI_UJI", "p@ss:w#rd/1")
    cli.perintah_tambah(args(merek="hikvision", host="10.0.0.5"), tampil=lambda t: None, uji=uji_ok)
    url = inti.muat()["kamera"][0]["url"]
    assert "p@ss" not in url and "w#rd" not in url and url.startswith("rtsp://sahabat:") and "@10.0.0.5:554" in url
    from urllib.parse import unquote, urlsplit
    assert unquote(urlsplit(url).password) == "p@ss:w#rd/1"


def test_other_brands_and_a_full_address_are_supported(folder_konfig):
    cli.perintah_tambah(args(merek="dahua", host="10.0.0.6", nama="Dahua"), tampil=lambda t: None, uji=uji_ok)
    cli.perintah_tambah(args(url="rtsp://u:p@10.0.0.7:554/live", nama="Lain"), tampil=lambda t: None, uji=uji_ok)
    urls = [k["url"] for k in inti.muat()["kamera"]]
    assert "realmonitor?channel=1&subtype=1" in urls[0] and urls[1] == "rtsp://u:p@10.0.0.7:554/live"


def test_failed_connection_test_asks_before_saving_and_secrets_are_masked(folder_konfig):
    keluar = []

    def uji_gagal(stream):
        return {"ok": False, "pesan": "Kata sandi atau nama pengguna salah."}

    ditolak = cli.perintah_tambah(args(merek="hikvision", host="10.0.0.5"), tampil=keluar.append, uji=uji_gagal, tanya=lambda p: "n")
    assert ditolak == 1 and inti.muat()["kamera"] == []
    setuju = cli.perintah_tambah(args(merek="hikvision", host="10.0.0.5"), tampil=keluar.append, uji=uji_gagal, tanya=lambda p: "y")
    assert setuju == 0 and len(inti.muat()["kamera"]) == 1
    assert not any("rahasia123" in baris for baris in keluar)
    cli.perintah_daftar(None, tampil=keluar.append)
    assert not any("rahasia123" in baris for baris in keluar) and any("••••" in baris for baris in keluar)


def test_missing_host_password_or_choice_is_a_clear_error(folder_konfig, monkeypatch):
    with pytest.raises(PenghubungError, match="--host"):
        cli.perintah_tambah(args(merek="hikvision"), tampil=lambda t: None, uji=uji_ok)
    with pytest.raises(PenghubungError, match="Pilih salah satu"):
        cli.perintah_tambah(args(), tampil=lambda t: None, uji=uji_ok)
    monkeypatch.delenv("SANDI_UJI")
    with pytest.raises(PenghubungError, match="SANDI_UJI"):
        cli.perintah_tambah(args(merek="hikvision", host="10.0.0.5"), tampil=lambda t: None, uji=uji_ok)


def test_main_never_prints_the_password_even_on_unexpected_errors(folder_konfig, capsys, monkeypatch):
    def meledak(a):
        raise RuntimeError("gagal rtsp://admin:rahasia123@10.0.0.5/x")

    monkeypatch.setitem(cli.PERINTAH, "daftar", meledak)
    assert cli.main(["daftar"]) == 1
    keluar = capsys.readouterr().out
    assert "rahasia123" not in keluar and "RuntimeError" in keluar


# ------------------------------------------------------------------------------------------ server asli di thread
class PoseKosong:
    def detect(self, frame):
        return []


def engine_tiruan(riwayat, kamera=("", "")):
    return Engine(Config(), None, PoseKosong(), riwayat=riwayat, kamera=kamera)


@contextlib.contextmanager
def server_asli(tmp_path, maks=4):
    toko = Toko(tmp_path / "cloud.db")
    app = create_app(toko, kode_daftar=UNDANGAN)
    pasang_kamera(app, toko, tmp_path, buat_engine=engine_tiruan, kapasitas=Kapasitas(maks, maks))
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    mulai = time.monotonic()
    while not server.started and time.monotonic() - mulai < 10:
        time.sleep(0.02)
    assert server.started, "server uji tidak mau menyala"
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}", app
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        toko.tutup()


def panggil(base, path, data, token=None):
    import json
    import urllib.request
    req = urllib.request.Request(base + path, data=json.dumps(data).encode(), method="POST",
                                 headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + token} if token else {})})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def daftar_guru(base, email="a@b.id"):
    panggil(base, "/api/daftar", {"sekolah": "SMP 29", "email": email, "sandi": SANDI, "undangan": UNDANGAN})
    return panggil(base, "/api/masuk", {"email": email, "sandi": SANDI})["token"]


def test_pairing_end_to_end_gives_the_relay_its_token(tmp_path, folder_konfig):
    with server_asli(tmp_path) as (base, _):
        guru = daftar_guru(base)
        keluar, hasil = [], {}

        def relay():
            hasil["kode"] = cli.perintah_pasang(SimpleNamespace(server=base, nama="Lab"), tampil=keluar.append,
                                                sleep=lambda s: time.sleep(0.1))

        t = threading.Thread(target=relay)
        t.start()
        mulai = time.monotonic()
        while not any("KODE PAIRING" in b for b in keluar) and time.monotonic() - mulai < 10:
            time.sleep(0.05)
        kode = next(b for b in keluar if "KODE PAIRING" in b).split("KODE PAIRING:")[1].split()[0]
        assert panggil(base, "/api/pairing/klaim", {"kode": kode}, guru)["perangkat"] == "Lab"        # guru memasukkan kode di web
        t.join(timeout=15)
        assert hasil["kode"] == 0 and inti.muat()["token"] and inti.muat()["server"] == base


def test_wrong_pairing_code_gives_a_clear_error(tmp_path):
    with server_asli(tmp_path) as (base, _):
        with pytest.raises(PenghubungError):
            inti.pairing_tunggu(base, "ABCDEFGH", "rahasia-salah", jeda_s=0.01, batas_s=2, sleep=lambda s: None)


class SumberTiruan:
    def __init__(self, url):
        self.url, self.ditutup = url, False

    def baca(self):
        return np.zeros((360, 640, 3), np.uint8)

    def tutup(self):
        self.ditutup = True


def pasang_relay(base, guru, nama="Penghubung"):
    m = panggil(base, "/api/pairing/mulai", {"nama": nama})
    panggil(base, "/api/pairing/klaim", {"kode": m["kode"]}, guru)
    return panggil(base, "/api/pairing/cek", {"kode": m["kode"], "rahasia": m["rahasia"]})["token"]


def test_relay_streams_two_cameras_and_releases_everything_when_it_stops(tmp_path):
    with server_asli(tmp_path) as (base, app):
        guru = daftar_guru(base)
        token = pasang_relay(base, guru)
        konfig = {"server": base, "token": token, "kamera": [{"id": 0, "nama": "Kelas 7A", "url": "x"}, {"id": 1, "nama": "Lorong", "url": "y"}]}
        log, sumber = [], {}

        def buka(url):
            sumber[url] = SumberTiruan(url)
            return sumber[url]

        async def jalan():
            henti = asyncio.Event()
            tugas = asyncio.create_task(inti.jalankan(konfig, buka_sumber=buka, henti=henti, log=log.append))
            mulai = time.monotonic()
            while time.monotonic() - mulai < 8:                 # tunggu kedua kamera muncul di hub dan melapor status
                kam = app.state.hub.snapshot(1)
                if len(kam) == 2 and all(k["status"] for k in kam):
                    break
                await asyncio.sleep(0.1)
            terlihat = app.state.hub.snapshot(1)
            henti.set()
            await asyncio.wait_for(tugas, 10)
            return terlihat

        terlihat = asyncio.run(jalan())
        assert sorted(k["nama"] for k in terlihat) == ["Kelas 7A", "Lorong"] and all(k["jenis"] == "cctv" for k in terlihat)
        assert all(k["status"]["bar"] in ("aman", "tidak_dinilai") for k in terlihat)
        assert any("Tersambung" in b for b in log) and all(s.ditutup for s in sumber.values())
        mulai = time.monotonic()
        while app.state.hub.snapshot(1) and time.monotonic() - mulai < 5:
            time.sleep(0.05)
        assert app.state.hub.snapshot(1) == []                                              # tidak ada kamera hantu di server


def test_a_revoked_relay_stops_with_a_clear_message_instead_of_retrying_forever(tmp_path):
    with server_asli(tmp_path) as (base, _):
        guru = daftar_guru(base)
        token = pasang_relay(base, guru)
        panggil(base, "/api/perangkat/1/cabut", {}, guru)
        konfig = {"server": base, "token": token, "kamera": [{"id": 0, "nama": "A", "url": "x"}]}
        with pytest.raises(Berhenti, match="tidak dikenal|dicabut"):
            asyncio.run(asyncio.wait_for(inti.jalankan(konfig, buka_sumber=SumberTiruan, log=lambda t: None), 15))


def test_unreachable_server_is_retried_and_stops_cleanly_on_request():
    konfig = {"server": "http://127.0.0.1:9", "token": "t", "kamera": [{"id": 0, "nama": "A", "url": "x"}]}
    log, sumber = [], {}

    async def jalan():
        henti = asyncio.Event()
        asyncio.get_running_loop().call_later(1.0, henti.set)
        await inti.jalankan(konfig, buka_sumber=lambda u: sumber.setdefault(u, SumberTiruan(u)), henti=henti, log=log.append, backoff=(0.2,))

    asyncio.run(asyncio.wait_for(jalan(), 10))
    assert any("Sambungan gagal" in b for b in log) and all(s.ditutup for s in sumber.values())


def test_relay_refuses_to_start_without_pairing_or_cameras():
    with pytest.raises(PenghubungError, match="dipasangkan"):
        asyncio.run(inti.jalankan({"server": "https://x.id", "token": "", "kamera": [{"id": 0, "nama": "A", "url": "x"}]}))
    with pytest.raises(PenghubungError, match="Belum ada kamera"):
        asyncio.run(inti.jalankan({"server": "https://x.id", "token": "t", "kamera": []}))


def test_frames_are_shrunk_to_640_wide_jpeg():
    import cv2
    jpeg = inti.kodekan(np.zeros((1080, 1920, 3), np.uint8))
    gambar = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    assert gambar.shape[:2] == (360, 640) and len(jpeg) < 100_000


def test_laju_kirim_dan_mutu_dari_lingkungan_dibatasi():
    from penghubung.inti import _fps_dari_env, _mutu_dari_env
    assert _fps_dari_env({}) == 15.0
    assert _fps_dari_env({"SAHABAT_PENGHUBUNG_FPS": "8"}) == 8.0
    assert _fps_dari_env({"SAHABAT_PENGHUBUNG_FPS": "100"}) == 15.0
    assert _fps_dari_env({"SAHABAT_PENGHUBUNG_FPS": "0"}) == 2.0
    assert _fps_dari_env({"SAHABAT_PENGHUBUNG_FPS": "cepat"}) == 15.0
    assert _mutu_dari_env({}) == 60
    assert _mutu_dari_env({"SAHABAT_PENGHUBUNG_MUTU": "95"}) == 90 and _mutu_dari_env({"SAHABAT_PENGHUBUNG_MUTU": "1"}) == 40
    assert _mutu_dari_env({"SAHABAT_PENGHUBUNG_MUTU": "x"}) == 60


def test_baca_baru_hanya_mengembalikan_frame_yang_belum_dikirim(monkeypatch):
    import sys, types
    from penghubung.inti import SumberKamera

    class VS:
        def __init__(self, url): self.got, self.error = None, ""
        def start(self): pass
        def read(self): return self.got
        def stop(self): pass
    modul = types.ModuleType("sahabat.source"); modul.VideoSource = VS
    monkeypatch.setitem(sys.modules, "sahabat.source", modul)
    s = SumberKamera("rtsp://x")
    assert s.baca_baru(None) is None                                       # kamera belum mengirim apa pun
    s._sumber.got = (1.0, "frame1")
    assert s.baca_baru(None) == (1.0, "frame1")
    assert s.baca_baru(1.0) is None                                        # frame yang sama tidak dikirim dua kali
    s._sumber.got = (1.066, "frame2")
    assert s.baca_baru(1.0) == (1.066, "frame2")

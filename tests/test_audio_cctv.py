"""Suara kamera CCTV: penghubung membaca audio kamera -> server -> peringatan kata kasar (tersensor) ke halaman guru sekolah itu saja.
Server asli di thread; audio kamera dan pengenal ucapan diganti tiruan (tidak ada kamera atau Whisper nyata)."""
import asyncio
import contextlib
import json
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest
import uvicorn
import websockets

from cloud.app import create_app
from cloud.hub import Hub
from cloud.pemroses import Kapasitas, pasang_kamera
from cloud.riwayat_web import pasang_riwayat
from cloud.store import Toko
from cloud.suara import pasang_suara
from penghubung import __main__ as cli
from penghubung import inti
from sahabat.config import Config
from sahabat.engine import Engine
from sahabat.speech import Heard, HeardWord

from .test_utterance import hiss, tone

UNDANGAN = "undangan-rahasia-sekolah"
SANDI = "sandi-panjang-1"
UCAPAN = np.concatenate([hiss(0.6), tone(0.8), hiss(0.9)]).astype(np.int16)
RAHASIA_URL = "rtsp://sahabat:sandirahasia9@10.0.0.9:554/Streaming/Channels/102"


class PoseKosong:
    def detect(self, frame):
        return []


def engine_tiruan(riwayat, kamera=("", "")):
    return Engine(Config(), None, PoseKosong(), riwayat=riwayat, kamera=kamera)


class PengenalTiruan:
    def transcribe(self, audio, prompt):
        return [Heard("dasar asu kamu", tuple(HeardWord(w, 0.5) for w in "dasar asu kamu".split()), 0.01, 1.1, -0.4)]


class SumberGambar:
    def __init__(self, url):
        self.ditutup = False

    def baca(self):
        return np.zeros((360, 640, 3), np.uint8)

    def tutup(self):
        self.ditutup = True


class MikTiruan:
    """Seperti KameraMic: read() memberi blok 0,1 dtk; ucapan lalu hening, berulang. Lebih cepat dari waktu nyata supaya tes singkat."""

    def __init__(self, url, nama):
        self.url, self.nama, self.ditutup, self._i = url, nama, False, 0
        suara = np.concatenate([UCAPAN, np.zeros(16000, np.int16)])
        self._blok = [suara[i:i + 1600] for i in range(0, len(suara) - 1599, 1600)]

    def read(self):
        time.sleep(0.004)
        blok = self._blok[self._i % len(self._blok)]
        self._i += 1
        return blok

    def close(self):
        self.ditutup = True


@contextlib.contextmanager
def server(tmp_path, dengan_suara=True, kapasitas_cctv=None):
    kata = tmp_path / "kata.txt"
    kata.write_text("asu\nanjir\n", encoding="utf-8")
    toko = Toko(tmp_path / "cloud.db")
    app = create_app(toko, kode_daftar=UNDANGAN)
    pasang_kamera(app, toko, tmp_path, buat_engine=engine_tiruan, kapasitas=Kapasitas(4, 4))
    pasang_riwayat(app, toko, app.state.registri)
    if dengan_suara:
        pasang_suara(app, toko, buat_pengenal=PengenalTiruan, words_path=kata, kapasitas_cctv=kapasitas_cctv)
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    mulai = time.monotonic()
    while not srv.started and time.monotonic() - mulai < 10:
        time.sleep(0.02)
    assert srv.started
    port = srv.servers[0].sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}", app, toko
    finally:
        srv.should_exit = True
        thread.join(timeout=10)
        toko.tutup()


def panggil(base, path, data, token=None):
    import urllib.request
    req = urllib.request.Request(base + path, data=json.dumps(data).encode(), method="POST",
                                 headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + token} if token else {})})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def guru_dan_relay(base, email="a@b.id", sekolah="SMP 29"):
    panggil(base, "/api/daftar", {"sekolah": sekolah, "email": email, "sandi": SANDI, "undangan": UNDANGAN})
    guru = panggil(base, "/api/masuk", {"email": email, "sandi": SANDI})["token"]
    m = panggil(base, "/api/pairing/mulai", {"nama": "Penghubung"})
    panggil(base, "/api/pairing/klaim", {"kode": m["kode"]}, guru)
    return guru, panggil(base, "/api/pairing/cek", {"kode": m["kode"], "rahasia": m["rahasia"]})["token"]


async def pantau(base, guru, kumpul, akhir):
    alamat = base.replace("http://", "ws://") + "/ws/pantau"
    async with websockets.connect(alamat, origin=base) as ws:
        await ws.send(json.dumps({"token": guru}))
        while not akhir.is_set():
            try:
                kumpul.append(json.loads(await asyncio.wait_for(ws.recv(), 0.3)))
            except asyncio.TimeoutError:
                pass


# ------------------------------------------------------------------------------------------ ujung ke ujung
def test_swearing_in_cctv_audio_reaches_the_teachers_page_censored_with_the_camera_name(tmp_path):
    with server(tmp_path) as (base, app, _):
        guru, token = guru_dan_relay(base)
        konfig = {"server": base, "token": token, "kamera": [{"id": 0, "nama": "Kelas 7A", "url": RAHASIA_URL, "audio": True}]}
        pesan, log, mik = [], [], []

        def buka_audio(url, nama):
            mik.append(MikTiruan(url, nama))
            return mik[-1]

        async def jalan():
            henti, selesai = asyncio.Event(), asyncio.Event()
            lihat = asyncio.create_task(pantau(base, guru, pesan, selesai))
            relay = asyncio.create_task(inti.jalankan(konfig, buka_sumber=SumberGambar, henti=henti, log=log.append, buka_audio=buka_audio))
            mulai = time.monotonic()
            while not any(p.get("tipe") == "kata" for p in pesan) and time.monotonic() - mulai < 25:
                await asyncio.sleep(0.1)
            henti.set()
            await asyncio.wait_for(relay, 10)
            selesai.set()
            await asyncio.wait_for(lihat, 10)

        asyncio.run(jalan())
        kata = next(p for p in pesan if p.get("tipe") == "kata")
        assert kata["nama"] == "Kelas 7A" and kata["teks"] == "KATA KASAR TERDENGAR: a*u" and kata["kunci"].startswith("cctv:")
        assert "asu" not in repr(pesan)                                        # kata aslinya tidak pernah sampai ke halaman
        assert mik[0].url == RAHASIA_URL and mik[0].ditutup                    # audio dibaca dari alamat kamera, dan dilepas saat berhenti
        assert any("Audio kamera Kelas 7A aktif" in b for b in log)
        assert "sandirahasia9" not in repr(log) and "sandirahasia9" not in repr(pesan)


def test_a_server_without_audio_still_runs_the_video_and_tells_the_relay(tmp_path):
    with server(tmp_path, dengan_suara=False) as (base, app, _):
        guru, token = guru_dan_relay(base)
        konfig = {"server": base, "token": token, "kamera": [{"id": 0, "nama": "Kelas 7A", "url": "x", "audio": True}]}
        log, dibuka = [], []

        async def jalan():
            henti = asyncio.Event()
            relay = asyncio.create_task(inti.jalankan(konfig, buka_sumber=SumberGambar, henti=henti, log=log.append,
                                                      buka_audio=lambda u, n: dibuka.append(u)))
            mulai = time.monotonic()
            while time.monotonic() - mulai < 8:
                kam = app.state.hub.snapshot(1)
                if kam and kam[0]["status"]:
                    break
                await asyncio.sleep(0.1)
            henti.set()
            await asyncio.wait_for(relay, 10)

        asyncio.run(jalan())
        assert any("belum menyalakan fitur audio" in b for b in log) and dibuka == []


def test_a_camera_without_a_microphone_keeps_the_video_alive_and_retries_quietly(tmp_path):
    with server(tmp_path) as (base, app, _):
        guru, token = guru_dan_relay(base)
        konfig = {"server": base, "token": token, "kamera": [{"id": 0, "nama": "Gerbang", "url": RAHASIA_URL, "audio": True}]}
        log, percobaan = [], []

        def buka_audio(url, nama):
            percobaan.append(1)
            raise OSError("Kamera ini tidak punya jalur audio (mikrofonnya mati atau tidak ada).")

        async def jalan():
            henti = asyncio.Event()
            relay = asyncio.create_task(inti.jalankan(konfig, buka_sumber=SumberGambar, henti=henti, log=log.append, buka_audio=buka_audio))
            mulai = time.monotonic()
            while time.monotonic() - mulai < 10:
                kam = app.state.hub.snapshot(1)
                if kam and kam[0]["status"] and percobaan:
                    break
                await asyncio.sleep(0.1)
            status = app.state.hub.snapshot(1)
            henti.set()
            await asyncio.wait_for(relay, 10)
            return status

        status = asyncio.run(jalan())
        assert status and status[0]["status"]["bar"] in ("aman", "tidak_dinilai")                  # gambar tetap dinilai
        assert any("tidak punya jalur audio" in b for b in log) and "sandirahasia9" not in repr(log)


def test_audio_capacity_is_enforced_per_school(tmp_path):
    with server(tmp_path, kapasitas_cctv=Kapasitas(1, 1)) as (base, app, _):
        guru, token = guru_dan_relay(base)
        konfig = {"server": base, "token": token, "kamera": [
            {"id": 0, "nama": "A", "url": "a", "audio": True}, {"id": 1, "nama": "B", "url": "b", "audio": True}]}
        log, dibuka = [], []

        def buka_audio(url, nama):
            dibuka.append(url)
            return MikTiruan(url, nama)

        async def jalan():
            henti = asyncio.Event()
            relay = asyncio.create_task(inti.jalankan(konfig, buka_sumber=SumberGambar, henti=henti, log=log.append, buka_audio=buka_audio))
            mulai = time.monotonic()
            while not dibuka and time.monotonic() - mulai < 10:
                await asyncio.sleep(0.1)
            await asyncio.sleep(0.5)
            henti.set()
            await asyncio.wait_for(relay, 10)

        asyncio.run(jalan())
        assert dibuka == ["a"]                                                  # hanya satu kamera yang audionya diterima


# ------------------------------------------------------------------------------------------ hub dan pemeriksaan
def test_the_hub_sends_words_only_to_the_cameras_own_school():
    hub = Hub()
    hub.kamera_muncul(1, "cctv:1:0", "Kelas 7A", "cctv")
    hub.kamera_muncul(2, "cctv:2:0", "Kelas B", "cctv")
    a, b = hub.daftar_penonton(1), hub.daftar_penonton(2)
    hub.kata(1, "cctv:1:0", "Kelas 7A", "KATA KASAR TERDENGAR: a*u")
    hub.kata(1, "cctv:2:0", "Kelas B", "tidak boleh")                           # kunci sekolah lain lewat sekolah ini: diabaikan
    assert a.qsize() == 1 and b.qsize() == 0
    assert a.get_nowait()["tipe"] == "kata"


def test_audio_check_reports_missing_silent_and_working_microphones():
    class Mik:
        def __init__(self, nilai):
            self.nilai, self.ditutup = nilai, False

        def read(self):
            return np.full(1600, self.nilai, np.int16)

        def close(self):
            self.ditutup = True

    jam = iter(i * 0.5 for i in range(100))
    ok, pesan = inti.periksa_audio("u", buka=lambda u, n: Mik(5000), detik=2.0, now=lambda: next(jam))
    assert ok and "Audio OK" in pesan
    jam = iter(i * 0.5 for i in range(100))
    ok, pesan = inti.periksa_audio("u", buka=lambda u, n: Mik(0), detik=2.0, now=lambda: next(jam))
    assert ok and "HENING" in pesan

    def tanpa_audio(u, n):
        raise OSError("Kamera ini tidak punya jalur audio (mikrofonnya mati atau tidak ada).")
    ok, pesan = inti.periksa_audio("u", buka=tanpa_audio)
    assert not ok and "tidak punya jalur audio" in pesan


# ------------------------------------------------------------------------------------------ CLI
@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("SAHABAT_PENGHUBUNG_DIR", str(tmp_path / "konfig"))


def argumen(**kw):
    dasar = dict(nama="Kelas 7A", url=RAHASIA_URL, onvif=None, merek=None, host=None, port=None, pengguna="sahabat", channel="1",
                 utama=False, sandi_env=None, lewati_uji=False, audio=True)
    return SimpleNamespace(**{**dasar, **kw})


def test_adding_a_camera_with_audio_checks_it_saves_the_flag_and_masks_the_password(folder):
    keluar = []
    kode = cli.perintah_tambah(argumen(), tampil=keluar.append, uji=lambda s: {"ok": True, "pesan": "OK"},
                               periksa=lambda url: (True, "Audio OK (suara tertangkap, puncak 20%)."))
    assert kode == 0 and inti.muat()["kamera"][0]["audio"] is True
    assert any("audio: Audio OK" in b for b in keluar) and "sandirahasia9" not in repr(keluar)
    cli.perintah_daftar(argumen(), tampil=keluar.append)
    assert any("[audio]" in b for b in keluar) and "sandirahasia9" not in repr(keluar)


def test_a_failing_audio_check_warns_but_still_saves(folder):
    keluar = []
    cli.perintah_tambah(argumen(), tampil=keluar.append, uji=lambda s: {"ok": True, "pesan": "OK"},
                        periksa=lambda url: (False, "Kamera ini tidak punya jalur audio (mikrofonnya mati atau tidak ada)."))
    assert inti.muat()["kamera"][0]["audio"] is True and any("uji-audio" in b for b in keluar)


def test_without_the_audio_flag_nothing_changes(folder):
    cli.perintah_tambah(argumen(audio=False), tampil=lambda *_: None, uji=lambda s: {"ok": True, "pesan": "OK"})
    assert "audio" not in inti.muat()["kamera"][0]


def test_the_audio_test_command_lists_every_camera_and_fails_if_any_has_no_sound(folder):
    data = inti.muat()
    inti.tambah_kamera(data, "A", "rtsp://u:p@10.0.0.1/a")
    inti.tambah_kamera(data, "B", "rtsp://u:p@10.0.0.2/b")
    inti.simpan(data)
    keluar = []
    kode = cli.perintah_uji_audio(None, tampil=keluar.append, periksa=lambda url: (url.endswith("/a"), "pesan"))
    assert kode == 1 and any("0: A: OK" in b for b in keluar) and any("1: B: GAGAL" in b for b in keluar)


# ------------------------------------------------------------------------------------------ kata kasar di Riwayat (dengan klip yang bisa diputar ulang)
def _tunggu(kondisi, batas_s=8.0):
    mulai = time.monotonic()
    while not kondisi() and time.monotonic() - mulai < batas_s:
        time.sleep(0.05)
    return kondisi()


def test_cctv_swearing_becomes_a_history_entry_with_only_the_censored_word(tmp_path):
    with server(tmp_path) as (base, app, _):
        guru, token = guru_dan_relay(base)
        konfig = {"server": base, "token": token, "kamera": [{"id": 0, "nama": "Kelas 7A", "url": RAHASIA_URL, "audio": True}]}

        async def jalan():
            henti = asyncio.Event()
            relay = asyncio.create_task(inti.jalankan(konfig, buka_sumber=SumberGambar, henti=henti, log=lambda *_: None, buka_audio=MikTiruan))
            mulai = time.monotonic()
            while time.monotonic() - mulai < 25:
                r = app.state.registri.ambil(1)
                try:
                    if any(k["jenis"] == "kata_kasar" for k in r.list()):
                        break
                finally:
                    app.state.registri.lepas(1)
                await asyncio.sleep(0.1)
            henti.set()
            await asyncio.wait_for(relay, 10)

        asyncio.run(jalan())
        r = app.state.registri.ambil(1)
        try:
            item = next(k for k in r.list() if k["jenis"] == "kata_kasar")
        finally:
            app.state.registri.lepas(1)
        assert item["kamera"] == "cctv1-0" and item["kamera_nama"] == "Kelas 7A" and item["sumber"] == "suara"
        assert item["catatan"] == "Terdengar: a*u" and "asu" not in repr(item)


def test_browser_microphone_swearing_is_logged_too(tmp_path):
    from fastapi.testclient import TestClient
    from cloud.suara import pasang_suara
    from .test_suara_cloud import ORIGIN, siap, terima_sampai, umpan
    kata = tmp_path / "kata.txt"
    kata.write_text("asu\n", encoding="utf-8")
    toko = Toko(tmp_path / "mik.db")
    app = create_app(toko, kode_daftar=UNDANGAN)
    pasang_kamera(app, toko, tmp_path, buat_engine=engine_tiruan, kapasitas=Kapasitas(2, 2))
    pasang_suara(app, toko, buat_pengenal=PengenalTiruan, words_path=kata)
    with TestClient(app) as c:
        c.post("/api/daftar", json={"sekolah": "S", "email": "a@b.id", "sandi": SANDI, "undangan": UNDANGAN})
        tok = c.post("/api/masuk", json={"email": "a@b.id", "sandi": SANDI}).json()["token"]
        with c.websocket_connect("/ws/suara", headers=ORIGIN) as ws:
            ws.send_json({"token": tok})
            siap(ws, ws.receive_json())
            umpan(ws, UCAPAN)
            terima_sampai(ws, "kata")

        def ada():
            r = app.state.registri.ambil(1)
            try:
                return [k for k in r.list() if k["jenis"] == "kata_kasar"]
            finally:
                app.state.registri.lepas(1)
        assert _tunggu(lambda: ada() and ada()[0]["catatan"])                 # entri ditulis dulu, catatan menyusul sesaat kemudian
        assert ada()[0]["catatan"] == "Terdengar: a*u"
    toko.tutup()


def test_a_swear_entry_gets_a_playable_clip_when_the_school_stores_clips(tmp_path):
    from cloud.sesi_kamera import SesiKamera
    from sahabat.riwayat import Riwayat
    toko = Toko(tmp_path / "k.db")
    toko.daftar_sekolah("S", "a@b.id", SANDI)
    r = Riwayat(tmp_path / "klip" / "1", keep_clips=True, before_s=1.0, after_s=0.5, background=False, free_bytes=lambda _: 10 ** 12)
    jam = [0.0]
    sesi = SesiKamera(object(), r, toko, {"id": 1, "sekolah_id": 1, "nama": "P"}, clock=lambda: jam[0], kamera=("cctv1-0", "Kelas 7A"))
    import cv2
    ok, buf = cv2.imencode(".jpg", np.full((90, 160, 3), 80, np.uint8))
    for i in range(25):
        jam[0] = i * 0.1
        r.frame(jam[0], buf.tobytes(), kamera="cctv1-0", overlay={"orang": [], "ukuran": [160, 90]})
        if i == 12:
            sesi.catat_kata("a*u")
    r.close()
    item = r.list()[0]
    assert item["jenis"] == "kata_kasar" and item["klip"] is True
    info = r.clip_info(item["id"])
    assert info is not None and len(info["waktu"]) > 5 and r.clip_frame(item["id"], 0)[:2] == b"\xff\xd8"      # bisa diputar ulang
    toko.tutup()


def test_swear_entries_are_limited_to_one_per_camera_every_thirty_seconds(tmp_path):
    from cloud.pemroses import pasang_kamera as pasang
    toko = Toko(tmp_path / "b.db")
    app = create_app(toko, kode_daftar=UNDANGAN)
    pasang(app, toko, tmp_path, buat_engine=engine_tiruan, kapasitas=Kapasitas(2, 2))
    toko.daftar_sekolah("S", "a@b.id", SANDI)
    for _ in range(5):
        app.state.catat_kata(1, "cctv1-0", "Kelas 7A", "KATA KASAR TERDENGAR: a*u")
    r = app.state.registri.ambil(1)
    try:
        assert len([k for k in r.list() if k["jenis"] == "kata_kasar"]) == 1
    finally:
        app.state.registri.lepas(1)
    toko.tutup()

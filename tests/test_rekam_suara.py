"""Suara di sekitar kata kasar: hanya untuk sekolah yang menyalakannya, di memori sampai ada kata kasar, lalu WAV di samping klip."""
import asyncio
import json
import time
import urllib.error
import urllib.request
import wave

import numpy as np
import pytest
from fastapi.testclient import TestClient

from cloud.app import create_app
from cloud.pemroses import Kapasitas, pasang_kamera
from cloud.rekam_suara import RATE, SUARA_DIR, CincinSuara, baca_info, tulis_wav
from cloud.riwayat_web import pasang_riwayat
from cloud.store import Toko
from penghubung import inti
from sahabat.riwayat import Riwayat

from .test_audio_cctv import (RAHASIA_URL, MikTiruan, SumberGambar, engine_tiruan, guru_dan_relay, panggil, server)
from .test_riwayat_web import SANDI, UNDANGAN, buat_klip, masuk

BLOK = (np.arange(1600) % 100).astype("<i2").tobytes()          # 0,1 detik


class Jam:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


@pytest.fixture
def toko(tmp_path):
    t = Toko(tmp_path / "s.db")
    t.daftar_sekolah("SMP 29", "a@b.id", SANDI)
    yield t
    t.tutup()


def hidupkan(toko):
    toko.atur_sekolah(1, unggah_klip=True)                       # klip menyalakan suara otomatis
    assert toko.sekolah(1)["rekam_suara"] is True


# ------------------------------------------------------------------------------------------ penyangga memori
def test_nothing_is_buffered_for_a_school_that_has_not_switched_audio_recording_on(toko):
    c = CincinSuara(toko, clock=Jam())
    c.masuk(1, "k", BLOK)
    assert c.ambil(1, "k", 0, 1e9) == (b"", 0.0)


def test_buffering_follows_the_schools_switch_and_dropping_it_clears_what_was_buffered(toko):
    jam = Jam()
    c = CincinSuara(toko, clock=jam)
    hidupkan(toko)
    c.masuk(1, "k", BLOK)
    assert c.ambil(1, "k", 0, 1e9)[0] == BLOK
    toko.atur_suara(1, False)
    jam.t += 11                                                  # lewat masa simpan izin
    c.masuk(1, "k", BLOK)
    assert c.ambil(1, "k", 0, 1e9) == (b"", 0.0)                 # yang tertampung ikut dibuang


def test_only_the_requested_window_is_returned_and_old_audio_ages_out(toko):
    jam = Jam()
    c = CincinSuara(toko, detik=5.0, clock=jam)
    hidupkan(toko)
    for i in range(80):                                          # 8 detik suara
        jam.t = 100.0 + (i + 1) * 0.1
        c.masuk(1, "k", BLOK)
    pcm, mulai = c.ambil(1, "k", 105.0, 106.0)
    assert 0.9 <= len(pcm) / 2 / RATE <= 1.3 and 104.7 <= mulai <= 105.1
    assert c.ambil(1, "k", 100.0, 101.0)[0] == b""               # lebih dari 5 detik lalu: sudah dibuang
    assert c.ambil(1, "kamera-lain", 0, 1e9)[0] == b""           # per kamera
    assert c.ambil(2, "k", 0, 1e9)[0] == b""                     # per sekolah


# ------------------------------------------------------------------------------------------ berkas
def test_the_saved_wav_is_a_real_wav_with_the_event_offset_beside_it(tmp_path):
    tulis_wav(tmp_path / SUARA_DIR, "20261215-101010-1", BLOK * 10, 1.25)
    with wave.open(str(tmp_path / SUARA_DIR / "20261215-101010-1.wav")) as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()) == (1, 2, RATE, 16000)
    assert baca_info(tmp_path, "20261215-101010-1") == {"kejadian_s": 1.25}
    assert baca_info(tmp_path, "tidak-ada") is None
    assert (tmp_path / SUARA_DIR / "20261215-101010-1.wav").stat().st_mode & 0o777 == 0o600


def test_saving_around_an_event_writes_the_window_after_the_wait(toko, tmp_path):
    jam = Jam()
    c = CincinSuara(toko, clock=jam)
    hidupkan(toko)
    r = Riwayat(tmp_path / "klip" / "1", keep_clips=True, before_s=5.0, after_s=3.0, background=False, free_bytes=lambda _: 10 ** 12)
    for i in range(60):
        jam.t = 100.0 + (i + 1) * 0.1
        c.masuk(1, "k", BLOK)
    timer = c.simpan_di_sekitar(1, "k", r, "rec-1", t_event=104.0, tunggu_s=0.05)
    timer.join(5)
    info = baca_info(tmp_path / "klip" / "1", "rec-1")
    assert info is not None and 3.5 <= info["kejadian_s"] <= 4.1
    r.close()


def test_retention_removes_audio_together_with_its_record_and_clears_orphans(tmp_path):
    r = Riwayat(tmp_path / "klip" / "1", keep_clips=True, before_s=1.0, after_s=0.5, background=False, free_bytes=lambda _: 10 ** 12)
    rec = r.event(1.0, "kata_kasar", "none", [], "suara", kamera="k", kamera_nama="K")
    tulis_wav(tmp_path / "klip" / "1" / SUARA_DIR, rec.id, BLOK, 0.0)
    tulis_wav(tmp_path / "klip" / "1" / SUARA_DIR, "yatim-1", BLOK, 0.0)
    r.prune()
    assert baca_info(tmp_path / "klip" / "1", rec.id) is not None          # catatan masih ada: suara tetap
    assert baca_info(tmp_path / "klip" / "1", "yatim-1") is None            # tanpa catatan: dihapus
    assert not (tmp_path / "klip" / "1" / SUARA_DIR / "yatim-1.json").exists()
    r.close()


# ------------------------------------------------------------------------------------------ endpoint dan isolasi
@pytest.fixture
def lingkungan(tmp_path):
    t = Toko(tmp_path / "cloud.db")
    app = create_app(t, kode_daftar=UNDANGAN)
    pasang_kamera(app, t, tmp_path, buat_engine=engine_tiruan, kapasitas=Kapasitas(2, 2))
    pasang_riwayat(app, t, app.state.registri)
    with TestClient(app) as c:
        for email, nama in (("a@b.id", "SMP 29"), ("b@b.id", "SMP B")):
            c.post("/api/daftar", json={"sekolah": nama, "email": email, "sandi": SANDI, "undangan": UNDANGAN})
        c.cookies.clear()
        yield c, tmp_path
    t.tutup()


def test_the_page_gets_the_audio_and_its_offset_but_only_its_own_school_and_only_when_logged_in(lingkungan):
    c, tmp = lingkungan
    rec = buat_klip(tmp / "klip" / "1", jenis="kata_kasar")
    tulis_wav(tmp / "klip" / "1" / SUARA_DIR, rec.id, BLOK * 10, 1.5)
    head = masuk(c)
    info = c.get(f"/api/riwayat/{rec.id}/info", headers=head).json()
    assert info["suara"] == {"kejadian_s": 1.5} and info["kejadian"]["jenis"] == "kata_kasar"
    r = c.get(f"/api/riwayat/{rec.id}/suara", headers=head)
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav" and r.content[:4] == b"RIFF"
    c.cookies.clear()                                                                  # klien tes menyimpan cookie login
    assert c.get(f"/api/riwayat/{rec.id}/suara").status_code == 401
    b = masuk(c, "b@b.id")
    assert c.get(f"/api/riwayat/{rec.id}/suara", headers=b).status_code == 404         # sekolah lain tidak bisa mendengarnya


def test_a_clip_without_audio_says_so(lingkungan):
    c, tmp = lingkungan
    rec = buat_klip(tmp / "klip" / "1")
    head = masuk(c)
    assert c.get(f"/api/riwayat/{rec.id}/info", headers=head).json()["suara"] is None
    assert c.get(f"/api/riwayat/{rec.id}/suara", headers=head).status_code == 404


@pytest.mark.parametrize("rid", ["..", "a%2F..%2Fb", "x" * 80])
def test_odd_ids_never_reach_the_audio_folder(lingkungan, rid):
    c, _ = lingkungan
    head = masuk(c)
    assert c.get(f"/api/riwayat/{rid}/suara", headers=head).status_code in (404, 405)


# ------------------------------------------------------------------------------------------ ujung ke ujung (CCTV)
def _ambil(url, token):
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + token})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.headers.get("content-type"), r.read()
    except urllib.error.HTTPError as exc:
        return exc.code, None, b""


def test_cctv_swearing_is_saved_with_its_audio_when_the_school_allows_it(tmp_path):
    with server(tmp_path) as (base, app, _):
        guru, token = guru_dan_relay(base)
        panggil(base, "/api/sekolah/pengaturan", {"unggah_klip": True, "setuju_orang_tua": True}, guru)
        konfig = {"server": base, "token": token, "kamera": [{"id": 0, "nama": "Kelas 7A", "url": RAHASIA_URL, "audio": True}]}

        async def jalan():
            henti = asyncio.Event()
            relay = asyncio.create_task(inti.jalankan(konfig, buka_sumber=SumberGambar, henti=henti, log=lambda *_: None, buka_audio=MikTiruan))
            mulai = time.monotonic()
            while time.monotonic() - mulai < 40:
                if list((tmp_path / "klip" / "1" / SUARA_DIR).glob("*.wav")):
                    break
                await asyncio.sleep(0.2)
            henti.set()
            await asyncio.wait_for(relay, 10)

        asyncio.run(jalan())
        berkas = list((tmp_path / "klip" / "1" / SUARA_DIR).glob("*.wav"))
        assert berkas, "suara di sekitar kata kasar tidak tersimpan"
        rid = berkas[0].stem
        status, tipe, isi = _ambil(f"{base}/api/riwayat/{rid}/suara", guru)
        assert status == 200 and tipe == "audio/wav" and isi[:4] == b"RIFF" and len(isi) > 16000


def test_without_the_school_switching_it_on_no_audio_file_is_ever_written(tmp_path):
    with server(tmp_path) as (base, app, _):
        guru, token = guru_dan_relay(base)                       # klip dan suara tetap mati
        konfig = {"server": base, "token": token, "kamera": [{"id": 0, "nama": "Kelas 7A", "url": RAHASIA_URL, "audio": True}]}

        async def jalan():
            henti = asyncio.Event()
            relay = asyncio.create_task(inti.jalankan(konfig, buka_sumber=SumberGambar, henti=henti, log=lambda *_: None, buka_audio=MikTiruan))
            mulai = time.monotonic()
            while time.monotonic() - mulai < 25:                   # sampai catatan kata kasar muncul di Riwayat
                r = app.state.registri.ambil(1)
                try:
                    if any(k["jenis"] == "kata_kasar" for k in r.list()):
                        break
                finally:
                    app.state.registri.lepas(1)
                await asyncio.sleep(0.2)
            await asyncio.sleep(4.5)                               # lewat jeda penyimpanan suara
            henti.set()
            await asyncio.wait_for(relay, 10)

        asyncio.run(jalan())
        assert not (tmp_path / "klip" / "1" / SUARA_DIR).exists() or not list((tmp_path / "klip" / "1" / SUARA_DIR).glob("*"))

"""Kejadian terlewat: guru menyimpan ±30 detik terakhir kamera sebagai klip berlabel, langsung siap jadi data latih."""
import asyncio
import json
import time

import cv2
import numpy as np
import pytest
import websockets

from cloud.hub import Hub
from cloud.sesi_kamera import SEBELUM_TERLEWAT_S, SesiKamera, buat_riwayat
from cloud.store import Toko
from latih import dari_riwayat

from .test_audio_cctv import SumberGambar, guru_dan_relay, panggil, server
from penghubung import inti

SANDI = "sandi-panjang-1"
PENGATURAN = {"unggah_klip": True, "samarkan_klip": False, "retensi_hari": 30}
ORANG = [{"id": 1, "kp": [[60.0 + i, 40.0 + i] for i in range(17)], "conf": [0.9] * 17, "warna": "green", "label": "#1"}]


class Jam:
    t = 0.0

    def __call__(self):
        return self.t


def jpeg():
    ok, buf = cv2.imencode(".jpg", np.full((90, 160, 3), 80, np.uint8))
    return buf.tobytes()


@pytest.fixture
def lingkungan(tmp_path):
    toko = Toko(tmp_path / "t.db")
    toko.daftar_sekolah("SMP 29", "a@b.id", SANDI)
    yield toko, tmp_path
    toko.tutup()


def sesi_dengan(toko, riwayat, jam):
    return SesiKamera(object(), riwayat, toko, {"id": 1, "sekolah_id": 1, "nama": "P"}, clock=jam, kamera=("cctv1-0", "Kelas 7A"))


def isi_frame(riwayat, jam, detik, kamera="cctv1-0"):
    for _ in range(int(detik * 10)):
        jam.t += 0.1
        riwayat.frame(jam.t, jpeg(), kamera=kamera, overlay={"orang": ORANG, "ukuran": [160, 90]})


def test_without_stored_clips_the_button_explains_instead_of_saving_nothing(lingkungan):
    toko, tmp = lingkungan
    r = buat_riwayat(tmp / "klip", {**PENGATURAN, "unggah_klip": False})
    assert sesi_dengan(toko, r, Jam()).simpan_terlewat() == ("klip_mati", "")
    r.close()


def test_the_saved_clip_reaches_back_about_thirty_seconds_and_is_marked_as_a_real_event(lingkungan):
    toko, tmp = lingkungan
    r = buat_riwayat(tmp / "klip", PENGATURAN)
    jam = Jam()
    sesi = sesi_dengan(toko, r, jam)
    isi_frame(r, jam, 45)
    status, rid = sesi.simpan_terlewat()
    isi_frame(r, jam, 4)                                                     # frame sesudahnya menutup klip
    r.close()
    assert status == "ok"
    item = next(k for k in r.list() if k["id"] == rid)
    assert item["jenis"] == "terlewat" and item["tanda"] == "benar" and item["sumber"] == "guru" and item["klip"] is True
    assert "Terlewat" in item["catatan"]
    info = r.clip_info(rid)
    assert 31.0 <= info["waktu"][-1] - info["waktu"][0] <= 34.5              # ±30 dtk sebelum + 3 dtk sesudah


def test_pressing_again_right_away_does_not_create_duplicates(lingkungan):
    toko, tmp = lingkungan
    r = buat_riwayat(tmp / "klip", PENGATURAN)
    jam = Jam()
    sesi = sesi_dengan(toko, r, jam)
    isi_frame(r, jam, 12)
    assert sesi.simpan_terlewat()[0] == "ok"
    isi_frame(r, jam, 3)
    assert sesi.simpan_terlewat()[0] == "terlalu_sering"
    isi_frame(r, jam, 9)
    assert sesi.simpan_terlewat()[0] == "ok"
    r.close()


def test_a_missed_event_is_exported_as_a_positive_training_example(lingkungan):
    toko, tmp = lingkungan
    r = buat_riwayat(tmp / "klip" / "1", PENGATURAN)
    jam = Jam()
    sesi = sesi_dengan(toko, r, jam)
    isi_frame(r, jam, 20)
    sesi.simpan_terlewat()
    isi_frame(r, jam, 4)
    r.close()
    hasil = dari_riwayat.export(tmp / "klip" / "1", tmp / "keluar")
    assert (tmp / "keluar" / "manifest.json").is_file()
    manifest = json.loads((tmp / "keluar" / "manifest.json").read_text(encoding="utf-8"))
    assert len(list((tmp / "keluar").glob("*.npz"))) == 1 and "benar" in json.dumps(manifest)


# ------------------------------------------------------------------------------------------ Hub
def test_the_hub_only_reaches_cameras_of_the_callers_own_school():
    hub = Hub()
    hub.kamera_muncul(1, "k", "Kelas", "cctv")
    dipanggil = []

    async def simpan():
        dipanggil.append(1)
        return ("ok", "id-1")
    hub.daftar_terlewat(1, "k", simpan)

    async def jalan():
        assert await hub.terlewat(1, "k") == ("ok", "id-1")
        assert await hub.terlewat(2, "k") is None                              # sekolah lain tidak bisa memicu kamera ini
        assert await hub.terlewat(1, "tidak-ada") is None
        hub.kamera_hilang(1, "k")
        assert await hub.terlewat(1, "k") is None                              # kamera yang sudah pergi dilupakan
    asyncio.run(jalan())
    assert dipanggil == [1]


# ------------------------------------------------------------------------------------------ ujung ke ujung
def test_the_teachers_page_can_save_a_missed_event_through_the_real_server(tmp_path):
    with server(tmp_path) as (base, app, _):
        guru, token = guru_dan_relay(base)
        konfig = {"server": base, "token": token, "kamera": [{"id": 0, "nama": "Kelas 7A", "url": "x"}]}
        jawaban = []

        async def jalan():
            henti = asyncio.Event()
            relay = asyncio.create_task(inti.jalankan(konfig, buka_sumber=SumberGambar, henti=henti, log=lambda *_: None))
            async with websockets.connect(base.replace("http://", "ws://") + "/ws/pantau", origin=base) as ws:
                await ws.send(json.dumps({"token": guru}))
                kunci = None
                mulai = time.monotonic()
                while kunci is None and time.monotonic() - mulai < 10:
                    d = json.loads(await asyncio.wait_for(ws.recv(), 5))
                    if d.get("tipe") == "daftar" and d["kamera"]:
                        kunci = d["kamera"][0]["kunci"]
                    elif d.get("tipe") == "status":
                        kunci = d["kunci"]
                assert kunci
                await ws.send(json.dumps({"aksi": "terlewat", "kunci": kunci}))          # klip masih mati
                jawaban.append(await _tunggu_terlewat(ws))
                panggil(base, "/api/sekolah/pengaturan", {"unggah_klip": True, "setuju_orang_tua": True}, guru)
                henti.set()
                await asyncio.wait_for(relay, 10)
            return kunci

        asyncio.run(jalan())
        assert jawaban[0]["status"] == "klip_mati" and "Simpan klip" in jawaban[0]["pesan"]


async def _tunggu_terlewat(ws, batas_s=10):
    mulai = time.monotonic()
    while time.monotonic() - mulai < batas_s:
        d = json.loads(await asyncio.wait_for(ws.recv(), 5))
        if d.get("tipe") == "terlewat":
            return d
    raise AssertionError("tidak ada jawaban terlewat")


def test_with_clips_enabled_the_real_server_stores_the_clip_and_refuses_a_second_press(tmp_path):
    with server(tmp_path) as (base, app, _):
        guru, token = guru_dan_relay(base)
        panggil(base, "/api/sekolah/pengaturan", {"unggah_klip": True, "setuju_orang_tua": True}, guru)
        konfig = {"server": base, "token": token, "kamera": [{"id": 0, "nama": "Kelas 7A", "url": "x"}]}
        jawaban = []

        async def jalan():
            henti = asyncio.Event()
            relay = asyncio.create_task(inti.jalankan(konfig, buka_sumber=SumberGambar, henti=henti, log=lambda *_: None))
            async with websockets.connect(base.replace("http://", "ws://") + "/ws/pantau", origin=base) as ws:
                await ws.send(json.dumps({"token": guru}))
                kunci = None
                mulai = time.monotonic()
                while kunci is None and time.monotonic() - mulai < 10:
                    d = json.loads(await asyncio.wait_for(ws.recv(), 5))
                    kunci = d["kamera"][0]["kunci"] if d.get("tipe") == "daftar" and d["kamera"] else (d["kunci"] if d.get("tipe") == "status" else None)
                await asyncio.sleep(2.0)                                                  # beberapa detik frame tertampung
                for _ in range(2):
                    await ws.send(json.dumps({"aksi": "terlewat", "kunci": kunci}))
                    jawaban.append(await _tunggu_terlewat(ws))
                await ws.send(json.dumps({"aksi": "terlewat", "kunci": "cctv:99:99"}))
                jawaban.append(await _tunggu_terlewat(ws))
                await asyncio.sleep(3.6)                                                  # klip selesai dikumpulkan
                henti.set()
                await asyncio.wait_for(relay, 10)

        asyncio.run(jalan())
        assert [j["status"] for j in jawaban] == ["ok", "terlalu_sering", "tidak_ada"]
        r = app.state.registri.ambil(1)
        try:
            item = next(k for k in r.list() if k["jenis"] == "terlewat")
        finally:
            app.state.registri.lepas(1)
        assert item["kamera_nama"] == "Kelas 7A" and item["tanda"] == "benar"

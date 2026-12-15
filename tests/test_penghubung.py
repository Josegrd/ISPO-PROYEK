"""Penghubung CCTV dan halaman pantau: protokol, kapasitas, pengambilalihan, isolasi sekolah, dan Riwayat bersama."""
import time

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from cloud.app import create_app
from cloud.pemroses import (KODE_DAFTAR_SALAH, KODE_BELUM_MASUK, KODE_DIGANTI, KODE_DITOLAK, KODE_PENUH, Kapasitas,
                            RegistriRiwayat, pasang_kamera)
from cloud.sesi_kamera import SesiKamera
from cloud.store import Toko
from sahabat.config import Config
from sahabat.engine import Engine
from sahabat.riwayat import Riwayat

ORIGIN = {"origin": "http://testserver"}
UNDANGAN = "undangan-rahasia-sekolah"
SANDI = "sandi-panjang-1"


class PoseKosong:
    def detect(self, frame):
        return []


def engine_tiruan(riwayat, kamera=("", "")):
    return Engine(Config(), None, PoseKosong(), riwayat=riwayat, kamera=kamera)


def jpeg():
    ok, buf = cv2.imencode(".jpg", np.zeros((90, 160, 3), np.uint8))
    assert ok
    return buf.tobytes()


def frame(cid):
    return bytes([cid]) + jpeg()


def buat_lingkungan(tmp_path, maks_total=4, maks_sekolah=4):
    toko = Toko(tmp_path / "cloud.db")
    app = create_app(toko, kode_daftar=UNDANGAN)
    kapasitas = pasang_kamera(app, toko, tmp_path, buat_engine=engine_tiruan,
                              kapasitas=Kapasitas(maks_total=maks_total, maks_sekolah=maks_sekolah))
    return toko, app, kapasitas


def daftar_dan_pasang(c, email="a@b.id", sekolah="SMP 29"):
    """Daftar sekolah, masuk, lalu pairing penghubung. Mengembalikan (token guru, token penghubung)."""
    c.post("/api/daftar", json={"sekolah": sekolah, "email": email, "sandi": SANDI, "undangan": UNDANGAN})
    guru = c.post("/api/masuk", json={"email": email, "sandi": SANDI}).json()["token"]
    m = c.post("/api/pairing/mulai", json={"nama": "Penghubung"}).json()
    c.post("/api/pairing/klaim", json={"kode": m["kode"]}, headers={"Authorization": "Bearer " + guru})
    dev = c.post("/api/pairing/cek", json={"kode": m["kode"], "rahasia": m["rahasia"]}).json()["token"]
    return guru, dev


@pytest.fixture
def lingkungan(tmp_path):
    toko, app, kapasitas = buat_lingkungan(tmp_path)
    with TestClient(app) as c:
        guru, dev = daftar_dan_pasang(c)
        yield c, guru, dev, kapasitas, app
    toko.tutup()


def hello(dev, *kamera):
    return {"token": dev, "kamera": [{"id": i, "nama": n} for i, n in kamera]}


def kosong(kapasitas, batas_s=3.0):
    """Pembersihan di server berjalan sesaat setelah klien menutup sambungan: tunggu sampai kapasitas kembali."""
    mulai = time.monotonic()
    while kapasitas.aktif() and time.monotonic() - mulai < batas_s:
        time.sleep(0.02)
    return kapasitas.aktif() == 0


def tutup(ws):
    with pytest.raises(WebSocketDisconnect) as exc:
        ws.receive_json()
    return exc.value.code


# ------------------------------------------------------------------------ penghubung
def test_relay_registers_cameras_and_gets_a_status_per_frame(lingkungan):
    c, _, dev, kapasitas, _ = lingkungan
    with c.websocket_connect("/ws/penghubung") as ws:
        ws.send_json(hello(dev, (0, "Kelas 7A"), (1, "Lorong")))
        assert ws.receive_json() == {"ok": True, "diterima": [0, 1], "ditolak": [], "audio": []}
        assert kapasitas.aktif() == 2
        ws.send_bytes(frame(0))
        a = ws.receive_json()
        assert a["kamera"] == 0 and a["ok"] and a["bar"] in ("aman", "tidak_dinilai")
        ws.send_bytes(frame(1))
        assert ws.receive_json()["kamera"] == 1
    assert kosong(kapasitas)


def test_a_browser_origin_is_refused_because_the_relay_is_not_a_browser(lingkungan):
    c, _, dev, _, _ = lingkungan
    with pytest.raises(WebSocketDisconnect) as exc:
        with c.websocket_connect("/ws/penghubung", headers=ORIGIN):
            pass
    assert exc.value.code == KODE_DITOLAK


@pytest.mark.parametrize("pesan", [{"token": "ngawur", "kamera": [{"id": 0, "nama": "K"}]}, {"kamera": [{"id": 0, "nama": "K"}]}])
def test_unknown_or_missing_device_token_is_refused(lingkungan, pesan):
    c, _, _, _, _ = lingkungan
    with c.websocket_connect("/ws/penghubung") as ws:
        ws.send_json(pesan)
        assert ws.receive_json()["ok"] is False
        assert tutup(ws) == KODE_BELUM_MASUK


def test_a_teachers_session_token_is_not_a_device_token(lingkungan):
    c, guru, _, _, _ = lingkungan
    with c.websocket_connect("/ws/penghubung") as ws:
        ws.send_json(hello(guru, (0, "K")))
        assert ws.receive_json()["ok"] is False and tutup(ws) == KODE_BELUM_MASUK


@pytest.mark.parametrize("kamera", [None, "satu", [{"id": 0, "nama": "A"}] * 2, [{"id": True, "nama": "A"}],
                                     [{"id": 64, "nama": "A"}], [{"id": -1, "nama": "A"}], [{"id": 0, "nama": ""}],
                                     [{"id": 0, "nama": "x" * 41}], [{"id": 0, "nama": "a\nb"}], [5],
                                     [{"id": i, "nama": f"K{i}"} for i in range(9)]])
def test_malformed_camera_lists_are_refused(lingkungan, kamera):
    c, _, dev, _, _ = lingkungan
    with c.websocket_connect("/ws/penghubung") as ws:
        ws.send_json({"token": dev, "kamera": kamera})
        assert ws.receive_json()["ok"] is False
        assert tutup(ws) == KODE_DAFTAR_SALAH


def test_empty_camera_list_is_accepted_for_a_connector_managed_from_the_web(lingkungan):
    c, _, dev, _, _ = lingkungan
    with c.websocket_connect("/ws/penghubung") as ws:
        ws.send_json({"token": dev, "kamera": []})
        j = ws.receive_json()
        assert j["ok"] is True and j["diterima"] == []


def test_cameras_beyond_capacity_are_refused_individually_and_none_means_closed(tmp_path):
    toko, app, kapasitas = buat_lingkungan(tmp_path, maks_total=2, maks_sekolah=2)
    with TestClient(app) as c:
        _, dev = daftar_dan_pasang(c)
        with c.websocket_connect("/ws/penghubung") as ws:
            ws.send_json(hello(dev, (0, "A"), (1, "B"), (2, "C")))
            jawab = ws.receive_json()
            assert jawab["ok"] and jawab["diterima"] == [0, 1] and jawab["ditolak"][0]["id"] == 2
            with c.websocket_connect("/ws/penghubung") as dua:                  # tempat sudah habis sama sekali
                dua.send_json(hello(dev, (5, "D")))
                assert dua.receive_json()["ok"] is False
    toko.tutup()


def test_a_new_connection_with_the_same_token_replaces_a_stale_one(lingkungan):
    c, _, dev, kapasitas, _ = lingkungan
    with c.websocket_connect("/ws/penghubung") as lama:
        lama.send_json(hello(dev, (0, "A")))
        assert lama.receive_json()["ok"] is True
        with c.websocket_connect("/ws/penghubung") as baru:
            baru.send_json(hello(dev, (0, "A")))
            assert baru.receive_json()["ok"] is True
            assert tutup(lama) == KODE_DIGANTI
    assert kosong(kapasitas)                                                   # tidak ada kapasitas yang bocor


def test_a_revoked_device_cannot_connect(lingkungan):
    c, guru, dev, _, _ = lingkungan
    pid = c.get("/api/perangkat", headers={"Authorization": "Bearer " + guru}).json()["perangkat"][0]["id"]
    c.post(f"/api/perangkat/{pid}/cabut", headers={"Authorization": "Bearer " + guru})
    with c.websocket_connect("/ws/penghubung") as ws:
        ws.send_json(hello(dev, (0, "A")))
        assert ws.receive_json()["ok"] is False


def test_garbage_and_unknown_camera_frames_do_not_break_the_session(lingkungan):
    c, _, dev, _, _ = lingkungan
    with c.websocket_connect("/ws/penghubung") as ws:
        ws.send_json(hello(dev, (0, "A")))
        ws.receive_json()
        ws.send_bytes(b"")                                  # kosong
        ws.send_bytes(bytes([9]) + jpeg())                  # kamera yang tidak terdaftar
        ws.send_text("bukan json")
        ws.send_bytes(frame(0))
        assert ws.receive_json()["kamera"] == 0              # sesi tetap hidup


# ------------------------------------------------------------------------ pantau
def test_viewer_sees_cameras_appear_report_and_disappear(lingkungan):
    c, guru, dev, _, _ = lingkungan
    with c.websocket_connect("/ws/pantau", headers=ORIGIN) as lihat:
        lihat.send_json({"token": guru})
        assert lihat.receive_json() == {"tipe": "daftar", "kamera": [], "sensor": []}
        with c.websocket_connect("/ws/penghubung") as ws:
            ws.send_json(hello(dev, (0, "Kelas 7A")))
            ws.receive_json()
            muncul = lihat.receive_json()
            assert muncul["tipe"] == "daftar" and muncul["kamera"][0]["nama"] == "Kelas 7A" and muncul["kamera"][0]["jenis"] == "cctv"
            ws.send_bytes(frame(0))
            ws.receive_json()
            laporan = lihat.receive_json()
            assert laporan["tipe"] == "status" and laporan["nama"] == "Kelas 7A" and laporan["bar"] in ("aman", "tidak_dinilai")
        hilang = lihat.receive_json()
        assert hilang["tipe"] == "hilang" and hilang["kunci"].startswith("cctv:")


def test_a_viewer_joining_late_gets_the_cameras_already_running(lingkungan):
    c, guru, dev, _, _ = lingkungan
    with c.websocket_connect("/ws/penghubung") as ws:
        ws.send_json(hello(dev, (0, "Kelas 7A")))
        ws.receive_json()
        with c.websocket_connect("/ws/pantau", headers=ORIGIN) as lihat:
            lihat.send_json({"token": guru})
            assert [k["nama"] for k in lihat.receive_json()["kamera"]] == ["Kelas 7A"]


def test_viewer_needs_a_valid_login_and_a_same_site_origin(lingkungan):
    c, _, dev, _, _ = lingkungan
    with pytest.raises(WebSocketDisconnect) as exc:
        with c.websocket_connect("/ws/pantau", headers={"origin": "https://situs-lain.example"}):
            pass
    assert exc.value.code == KODE_DITOLAK
    with pytest.raises(WebSocketDisconnect) as exc:
        with c.websocket_connect("/ws/pantau"):                                  # tanpa Origin: bukan browser
            pass
    assert exc.value.code == KODE_DITOLAK
    with c.websocket_connect("/ws/pantau", headers=ORIGIN) as lihat:
        lihat.send_json({"token": dev})                                          # token perangkat bukan token guru
        assert lihat.receive_json()["tipe"] == "keluar" and tutup(lihat) == KODE_BELUM_MASUK


def test_another_school_never_sees_these_cameras(lingkungan):
    c, _, dev, _, _ = lingkungan
    guru_b, _ = daftar_dan_pasang(c, email="b@b.id", sekolah="SMP B")
    with c.websocket_connect("/ws/pantau", headers=ORIGIN) as lihat_b:
        lihat_b.send_json({"token": guru_b})
        assert lihat_b.receive_json()["kamera"] == []
        with c.websocket_connect("/ws/penghubung") as ws:
            ws.send_json(hello(dev, (0, "Rahasia SMP 29")))
            ws.receive_json()
            ws.send_bytes(frame(0))
            ws.receive_json()
        assert "Rahasia" not in repr(lihat_b.scope) and c.app.state.hub.jumlah_penonton(2) == 1


def test_browser_camera_also_shows_up_for_other_viewers(lingkungan):
    c, guru, _, _, _ = lingkungan
    with c.websocket_connect("/ws/pantau", headers=ORIGIN) as lihat:
        lihat.send_json({"token": guru})
        lihat.receive_json()
        with c.websocket_connect("/ws/kamera", headers=ORIGIN) as cam:
            cam.send_json({"token": guru})
            assert cam.receive_json()["ok"] is True
            assert lihat.receive_json()["kamera"][0]["jenis"] == "browser"


# ------------------------------------------------------------------------ Riwayat bersama
class RiwayatTiruan:
    def __init__(self, folder, pengaturan):
        self.folder, self.ditutup, self.dipangkas = folder, 0, 0

    def prune(self):
        self.dipangkas += 1

    def close(self):
        self.ditutup += 1


def test_one_history_per_school_is_shared_and_closed_only_after_the_last_camera(tmp_path):
    toko = Toko(tmp_path / "r.db")
    toko.daftar_sekolah("S", "a@b.id", SANDI)
    reg = RegistriRiwayat(tmp_path, toko, buat=lambda folder, p: RiwayatTiruan(folder, p))
    a, b = reg.ambil(1), reg.ambil(1)
    assert a is b and a.dipangkas == 1 and reg.jumlah() == 1 and a.folder == tmp_path / "klip" / "1"
    reg.lepas(1)
    assert a.ditutup == 0
    reg.lepas(1)
    reg.lepas(1)                                                               # lepas berlebih tidak membuat galat
    assert a.ditutup == 1 and reg.jumlah() == 0
    assert reg.ambil(1) is not a                                               # sesi baru mendapat Riwayat baru
    toko.tutup()


def test_a_session_only_indexes_its_own_cameras_events(tmp_path):
    toko = Toko(tmp_path / "i.db")
    toko.daftar_sekolah("S", "a@b.id", SANDI)
    riwayat = Riwayat(tmp_path / "riwayat", keep_clips=False)
    dev = toko.perangkat_browser(1)
    sesi = SesiKamera(object(), riwayat, toko, dev, kamera=("cctv0", "Kelas 7A"))
    riwayat.event(1.0, "kekerasan", "full", [1, 2], "model", kamera="cctv1", kamera_nama="Lorong")
    riwayat.event(2.0, "jatuh", "full", [3], "model", kamera="cctv0", kamera_nama="Kelas 7A")
    sesi._indeks_kejadian()
    kejadian = toko.daftar_kejadian(1)
    assert [(k["jenis"], k["kamera_nama"]) for k in kejadian] == [("jatuh", "Kelas 7A")]     # kejadian Lorong bukan miliknya
    toko.tutup()


def test_viewer_can_acknowledge_any_cameras_alarm_but_only_within_its_own_school(lingkungan):
    c, guru, dev, _, _ = lingkungan
    guru_b, _ = daftar_dan_pasang(c, email="b@b.id", sekolah="SMP B")
    with c.websocket_connect("/ws/penghubung") as ws:
        ws.send_json(hello(dev, (0, "Kelas 7A")))
        ws.receive_json()
        with c.websocket_connect("/ws/pantau", headers=ORIGIN) as lihat:
            lihat.send_json({"token": guru})
            kunci = lihat.receive_json()["kamera"][0]["kunci"]
            lihat.send_json({"aksi": "ack", "kunci": kunci})
            assert lihat.receive_json() == {"tipe": "ack", "kunci": kunci, "ok": True, "ditutup": False}      # kamera ada, tak ada alarm
            lihat.send_json({"aksi": "ack", "kunci": "cctv:99:9"})              # kamera yang tidak ada
            assert lihat.receive_json()["ok"] is False
        with c.websocket_connect("/ws/pantau", headers=ORIGIN) as asing:
            asing.send_json({"token": guru_b})
            asing.receive_json()
            asing.send_json({"aksi": "ack", "kunci": kunci})                    # kunci sekolah lain: ditolak
            assert asing.receive_json()["ok"] is False
            asing.send_text("bukan json")                                        # sampah tidak mematikan sambungan
            asing.send_json({"aksi": "ack", "kunci": 5})
            asing.send_json({"aksi": "ack", "kunci": kunci})
            assert asing.receive_json()["ok"] is False


def test_penghubung_baru_mendapat_konfirmasi_seketika_dan_server_tetap_membalas_hasil_penilaian(lingkungan):
    c, _, dev, _, _ = lingkungan
    with c.websocket_connect("/ws/penghubung") as ws:
        ws.send_json({**hello(dev, (0, "K")), "terima": True})
        assert ws.receive_json() == {"ok": True, "diterima": [0], "ditolak": [], "audio": [], "terima": True}
        ws.send_bytes(frame(0))
        pesan = [ws.receive_json(), ws.receive_json()]
        assert {"kamera": 0, "terima": True} in pesan                       # konfirmasi penerimaan, tanpa menunggu YOLO
        assert any(m.get("bar") for m in pesan)                             # hasil penilaian tetap datang


def test_penghubung_lama_tanpa_terima_tidak_menerima_pesan_tambahan(lingkungan):
    c, _, dev, _, _ = lingkungan
    with c.websocket_connect("/ws/penghubung") as ws:
        ws.send_json(hello(dev, (0, "K")))
        assert "terima" not in ws.receive_json()
        ws.send_bytes(frame(0))
        pesan = ws.receive_json()
        assert pesan.get("bar") and "terima" not in pesan

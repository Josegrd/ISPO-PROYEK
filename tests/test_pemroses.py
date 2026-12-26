"""WebSocket kamera: Origin, token, kapasitas, dan jalur frame -> status. Mesin memakai pose tiruan tanpa orang."""
import time

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from cloud.app import create_app
from cloud.pemroses import CSP, KODE_BELUM_MASUK, KODE_DITOLAK, KODE_PENUH, CadanganPose, Kapasitas, pasang_kamera
from cloud.store import Toko
from sahabat.config import Config
from sahabat.engine import Engine

ORIGIN = {"origin": "http://testserver"}
UNDANGAN = "undangan-rahasia-sekolah"


class PoseKosong:
    def detect(self, frame):
        return []


def engine_tiruan(riwayat, kamera=("", "")):
    return Engine(Config(), None, PoseKosong(), riwayat=riwayat)


def jpeg():
    ok, buf = cv2.imencode(".jpg", np.zeros((90, 160, 3), np.uint8))
    assert ok
    return buf.tobytes()


@pytest.fixture
def lingkungan(tmp_path):
    toko = Toko(tmp_path / "cloud.db")
    app = create_app(toko, kode_daftar=UNDANGAN)
    kapasitas = pasang_kamera(app, toko, tmp_path, buat_engine=engine_tiruan, kapasitas=Kapasitas(maks_total=2, maks_sekolah=1))
    with TestClient(app) as c:
        c.post("/api/daftar", json={"sekolah": "SMP 29", "email": "a@b.id", "sandi": "sandi-panjang-1", "undangan": UNDANGAN})
        token = c.post("/api/masuk", json={"email": "a@b.id", "sandi": "sandi-panjang-1"}).json()["token"]
        yield c, token, kapasitas
    toko.tutup()


def kode_tutup(ws):
    with pytest.raises(WebSocketDisconnect) as exc:
        ws.receive_json()
    return exc.value.code


def test_page_and_static_files_are_served_with_a_strict_policy(lingkungan):
    c, _, _ = lingkungan
    r = c.get("/")
    assert r.status_code == 200 and "Sahabat Sekolah" in r.text and r.headers["content-security-policy"] == CSP
    assert "script-src 'self'" in CSP and "unsafe-inline" not in CSP and "camera=(self)" in r.headers["permissions-policy"] and "microphone=(self)" in r.headers["permissions-policy"]
    assert c.get("/static/app.js").status_code == 200 and c.get("/static/style.css").status_code == 200
    assert "content-security-policy" not in c.get("/api/saya").headers            # API tidak perlu kebijakan halaman


def test_connection_without_or_with_a_foreign_origin_is_refused(lingkungan):
    c, _, _ = lingkungan
    for headers in ({}, {"origin": "https://situs-lain.example"}):
        with pytest.raises(WebSocketDisconnect) as exc:
            with c.websocket_connect("/ws/kamera", headers=headers):
                pass
        assert exc.value.code == KODE_DITOLAK


@pytest.mark.parametrize("pesan", [{"token": "ngawur"}, {"token": None}, {}, "bukan-objek"])
def test_unknown_token_or_malformed_first_message_is_refused(lingkungan, pesan):
    c, _, _ = lingkungan
    with c.websocket_connect("/ws/kamera", headers=ORIGIN) as ws:
        ws.send_json(pesan)
        try:
            assert ws.receive_json()["ok"] is False
        except WebSocketDisconnect as exc:
            assert exc.code == KODE_BELUM_MASUK
            return
        assert kode_tutup(ws) == KODE_BELUM_MASUK


def test_non_json_first_message_is_refused(lingkungan):
    c, _, _ = lingkungan
    with c.websocket_connect("/ws/kamera", headers=ORIGIN) as ws:
        ws.send_text("bukan json")
        assert ws.receive_json()["ok"] is False                 # dijelaskan, tidak hanya ditutup
        assert kode_tutup(ws) == KODE_BELUM_MASUK


def test_frames_become_status_and_ack_is_answered(lingkungan):
    c, token, _ = lingkungan
    with c.websocket_connect("/ws/kamera", headers=ORIGIN) as ws:
        ws.send_json({"token": token})
        hello = ws.receive_json()
        assert hello.pop("kunci").startswith("browser:")                    # supaya halaman tidak memproses statusnya dua kali
        tulang = hello.pop("tulang")                                       # sambungan titik tubuh untuk digambar di layar
        assert len(tulang) == 12 and all(len(e) == 2 for e in tulang)
        assert 5 <= hello.pop("fps") <= 30                                  # laju penilaian yang diumumkan ke browser (SAHABAT_CLOUD_FPS)
        assert hello == {"ok": True, "sekolah": "SMP 29", "klip": False, "samarkan": False}      # klip mati bawaan; bila hidup: barang bukti apa adanya
        ws.send_bytes(jpeg())
        status = ws.receive_json()
        assert status["ok"] and status["bar"] in ("aman", "tidak_dinilai") and status["people"] == 0
        ws.send_bytes(b"bukan jpeg")
        assert ws.receive_json()["dilewati"] is True                    # terlalu rapat dengan frame sebelumnya: dilewati
        time.sleep(0.15)
        ws.send_bytes(b"bukan jpeg")
        assert ws.receive_json()["ok"] is False
        ws.send_json({"aksi": "ack"})
        assert ws.receive_json()["ok"] is True


def test_capacity_is_enforced_and_released_on_disconnect(lingkungan):
    c, token, kapasitas = lingkungan
    with c.websocket_connect("/ws/kamera", headers=ORIGIN) as satu:
        satu.send_json({"token": token})
        assert satu.receive_json()["ok"] is True and kapasitas.aktif() == 1
        with c.websocket_connect("/ws/kamera", headers=ORIGIN) as dua:         # satu sekolah paling banyak satu sesi di uji ini
            dua.send_json({"token": token})
            penuh = dua.receive_json()
            assert penuh["ok"] is False and "penuh" in penuh["error"]
            assert kode_tutup(dua) == KODE_PENUH
    with c.websocket_connect("/ws/kamera", headers=ORIGIN) as lagi:               # sesi pertama sudah selesai: tempatnya kembali
        lagi.send_json({"token": token})
        assert lagi.receive_json()["ok"] is True


def test_capacity_counter_never_goes_negative():
    k = Kapasitas(maks_total=2, maks_sekolah=1)
    assert k.ambil(1) and not k.ambil(1) and k.ambil(2) and not k.ambil(3)
    k.lepas(1)
    k.lepas(1)                                                                      # lepas ganda tidak membuat kapasitas negatif
    assert k.aktif() == 1 and k.ambil(1)


def test_a_failing_engine_tells_the_browser_why_logs_it_and_releases_the_slot(tmp_path, capsys):
    toko = Toko(tmp_path / "gagal.db")
    app = create_app(toko, kode_daftar=UNDANGAN)

    def engine_rusak(riwayat, kamera=("", "")):
        raise OSError("model tidak bisa dimuat")

    kapasitas = pasang_kamera(app, toko, tmp_path, buat_engine=engine_rusak, kapasitas=Kapasitas(maks_total=1, maks_sekolah=1))
    with TestClient(app) as c:
        c.post("/api/daftar", json={"sekolah": "S", "email": "a@b.id", "sandi": "sandi-panjang-1", "undangan": UNDANGAN})
        token = c.post("/api/masuk", json={"email": "a@b.id", "sandi": "sandi-panjang-1"}).json()["token"]
        for _ in range(2):                                   # dua kali: tempatnya harus kembali setelah galat pertama
            with c.websocket_connect("/ws/kamera", headers=ORIGIN) as ws:
                ws.send_json({"token": token})
                pesan = ws.receive_json()
                assert pesan["ok"] is False and "OSError" in pesan["error"] and "gagal" in pesan["error"]
        assert kapasitas.aktif() == 0
    keluar = capsys.readouterr().out
    assert "[kamera] sesi sekolah 1 gagal: OSError: model tidak bisa dimuat" in keluar        # tercatat di log, tidak diam
    toko.tutup()


def test_a_normal_session_is_logged_start_and_end(lingkungan, capsys):
    c, token, _ = lingkungan
    with c.websocket_connect("/ws/kamera", headers=ORIGIN) as ws:
        ws.send_json({"token": token})
        assert ws.receive_json()["ok"] is True
    time.sleep(0.3)
    keluar = capsys.readouterr().out
    assert "[kamera] sesi browser dimulai: sekolah 1" in keluar and "[kamera] sesi browser selesai: sekolah 1" in keluar


# ---------------------------------------------------------------- cadangan model pose: kamera tidak menunggu model dimuat dari nol
def test_cadangan_pose_dipanaskan_di_latar_dan_sesi_mengambil_yang_sudah_siap():
    import threading
    dibuat, lepas = [], threading.Event()

    def buat():
        lepas.wait(5)
        dibuat.append(object())
        return dibuat[-1]

    c = CadanganPose(buat)
    c.isi()
    c.isi()                                                         # dipanggil dua kali: tetap satu pekerjaan di latar
    lepas.set()
    pertama = c.ambil()                                             # menunggu yang sedang dipanaskan, tidak membuat sendiri
    assert pertama is dibuat[0]
    kedua = c.ambil()                                               # ambil memicu cadangan baru; yang ini menunggunya
    assert kedua is dibuat[1] and kedua is not pertama
    assert c.tunggu_siap(5) and len(dibuat) == 3                    # selalu ada satu cadangan untuk sesi berikutnya


def test_cadangan_pose_yang_gagal_di_latar_tidak_menjatuhkan_server_dan_sesi_mencoba_lagi(capsys):
    hasil = [RuntimeError("model rusak"), "pose"]

    def buat():
        x = hasil.pop(0) if hasil else "pose lain"
        if isinstance(x, Exception):
            raise x
        return x

    c = CadanganPose(buat)
    c.isi()
    assert not c.tunggu_siap(5)                                     # gagal: tidak ada cadangan, server tetap hidup
    assert "model rusak" in capsys.readouterr().out
    assert c.ambil() == "pose"                                      # sesi membuat sendiri seperti sebelum ada cadangan


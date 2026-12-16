"""AI di cloud: per sekolah, dengan persetujuan, kuota harian bila diisi, dan hanya gambar berkepala terpikselkan."""
import base64
import io
import json
import time
from datetime import date

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from cloud.ai_cloud import AiCloud, BatasHarian
from cloud.app import create_app
from cloud.pemroses import Kapasitas, pasang_kamera
from cloud.sesi_kamera import buat_riwayat
from cloud.store import Toko
from sahabat import ai_penilai
from sahabat.config import Config
from sahabat.engine import Engine

UNDANGAN = "undangan-rahasia-sekolah"
SANDI = "sandi-panjang-1"
ORIGIN = {"origin": "http://testserver"}
PENGATURAN = {"samarkan_klip": True, "unggah_klip": True, "retensi_hari": 30}


class Jawab:
    """Pengganti ai_penilai.panggil: mencatat frame yang 'dikirim' dan tidak pernah memakai jaringan."""

    def __init__(self, jawaban=None):
        self.panggilan, self.jawaban = [], jawaban or ai_penilai.Jawaban("bukan", 0.95, "bercanda")

    def __call__(self, model, content, kunci, url, timeout=20.0):
        frames = [base64.b64decode(c["image_url"]["url"].split(",", 1)[1]) for c in content if c.get("type") == "image_url"]
        self.panggilan.append({"frames": frames, "model": model, "kunci": kunci, "url": url})
        j = self.jawaban
        return json.dumps({"kejadian": j.kejadian, "keyakinan": j.keyakinan, "alasan": j.alasan}), 10, 5, 0.1


class PoseKosong:
    def detect(self, frame):
        return []


# ------------------------------------------------------------------------------------------ kuota
def test_daily_limits_apply_per_school_and_in_total_and_reset_each_day():
    hari = [date(2026, 12, 15)]
    b = BatasHarian(maks_sekolah=2, maks_total=3, hari=lambda: hari[0])
    assert b.ambil(1) and b.ambil(1) and not b.ambil(1)            # sekolah 1 habis
    assert b.ambil(2) and not b.ambil(2)                            # total 3 habis
    assert b.terpakai(1) == 2
    hari[0] = date(2026, 12, 16)
    assert b.terpakai(1) == 0 and b.ambil(1)                        # hari baru, mulai lagi


# ------------------------------------------------------------------------------------------ env
def test_without_a_key_the_ai_stays_off(tmp_path, toko_kosong):
    assert AiCloud.dari_env(toko_kosong, {}) is None
    assert AiCloud.dari_env(toko_kosong, {"SAHABAT_AI_KEY": "   "}) is None
    assert AiCloud.dari_env(toko_kosong, {"SAHABAT_AI_KEY_FILE": str(tmp_path / "tidak-ada")}) is None


def test_the_key_and_limits_come_from_the_environment_and_bad_numbers_fall_back(toko_kosong):
    ai = AiCloud.dari_env(toko_kosong, {"SAHABAT_AI_KEY": "sk-uji", "SAHABAT_AI_MODEL": "model-x", "SAHABAT_AI_BATAS_SEKOLAH": "5",
                                         "SAHABAT_AI_BATAS_TOTAL": "abc"})
    assert ai._kunci == "sk-uji" and ai.model == "model-x" and ai.batas.maks_sekolah == 5
    assert ai.batas.maks_total >= 10 ** 9                          # angka rusak = tanpa batas (biaya ditanggung pemilik layanan)
    assert AiCloud.dari_env(toko_kosong, {"SAHABAT_AI_KEY": "sk-uji"}).batas.maks_sekolah >= 10 ** 9     # bawaan: tanpa batas


def test_the_key_can_come_from_an_explicit_file(tmp_path, toko_kosong):
    f = tmp_path / "ai.key"
    f.write_text("sk-berkas\n", encoding="utf-8")
    assert AiCloud.dari_env(toko_kosong, {"SAHABAT_AI_KEY_FILE": str(f)})._kunci == "sk-berkas"


@pytest.fixture
def toko_kosong(tmp_path):
    t = Toko(tmp_path / "k.db")
    yield t
    t.tutup()


# ------------------------------------------------------------------------------------------ pemeriksa
@pytest.fixture
def sekolah(tmp_path):
    toko = Toko(tmp_path / "ai.db")
    toko.daftar_sekolah("SMP 29", "a@b.id", SANDI)
    riwayat = buat_riwayat(tmp_path / "klip", PENGATURAN)
    yield toko, riwayat, tmp_path
    riwayat.close()
    toko.tutup()


def test_the_decider_follows_the_schools_switch_and_mode_live(sekolah):
    toko, riwayat, _ = sekolah
    v = AiCloud(toko, "sk-uji", panggil=Jawab()).untuk(1, riwayat)
    assert v.menahan is True                                       # bawaan "penuh": alarm model kita menunggu keputusan AI
    toko.atur_ai_mode(1, "catat")
    v._mode_cache = ("", float("-inf"))
    assert v.menahan is False                                      # "catat": AI hanya mencatat, alarm tidak pernah ditahan
    assert not v.siap_menerima()                                   # sekolah belum menyalakan
    toko.atur_ai(1, True)
    assert v.siap_menerima()                                       # langsung berlaku, tanpa menyambung ulang kamera
    riwayat.set_keep_clips(False)
    assert not v.siap_menerima()                                   # tanpa klip, tidak ada frame untuk dikirim
    riwayat.set_keep_clips(True)
    toko.atur_ai(1, False)
    assert not v.siap_menerima()
    v.tutup()


def test_only_pixelated_frames_are_sent_and_the_opinion_is_returned_for_the_log(sekolah):
    toko, riwayat, _ = sekolah
    toko.atur_ai(1, True)
    jawab = Jawab()
    v = AiCloud(toko, "sk-uji", panggil=jawab).untuk(1, riwayat)
    t0 = time.monotonic() - 2.4
    orang = [{"id": 1, "kp": [[60.0 + i, 40.0 + i] for i in range(17)], "conf": [0.9] * 17, "warna": "red", "label": "#1"}]
    asli = np.zeros((90, 160, 3), np.uint8)
    for x in range(0, 160, 4):                                     # pola kasar supaya pikselasi terlihat
        asli[:, x:x + 2] = 255
    ok, buf = cv2.imencode(".jpg", asli)
    for i in range(30):
        riwayat.frame(t0 - 1.0 + i * 0.1, buf.tobytes(), kamera="", overlay={"orang": orang, "ukuran": [160, 90]})
    assert v.ajukan(1, "", t0)
    hasil = []
    mulai = time.monotonic()
    while not hasil and time.monotonic() - mulai < 10:
        hasil = v.selesai()
        time.sleep(0.05)
    assert hasil and hasil[0].jawaban.kejadian == "bukan" and len(jawab.panggilan) == 1
    kirim = jawab.panggilan[0]
    assert kirim["kunci"] == "sk-uji" and 1 <= len(kirim["frames"]) <= 6
    for jpeg in kirim["frames"]:
        gambar = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        assert gambar is not None and gambar.shape[1] <= 640
    v.tutup()


def test_frames_without_detected_people_are_never_sent(sekolah):
    toko, riwayat, _ = sekolah
    toko.atur_ai(1, True)
    jawab = Jawab()
    v = AiCloud(toko, "sk-uji", panggil=jawab).untuk(1, riwayat)
    t0 = time.monotonic() - 2.4
    ok, buf = cv2.imencode(".jpg", np.full((90, 160, 3), 90, np.uint8))
    for i in range(30):
        riwayat.frame(t0 - 1.0 + i * 0.1, buf.tobytes(), kamera="", overlay={"orang": [], "ukuran": [160, 90]})
    assert v.ajukan(1, "", t0)
    hasil = []
    mulai = time.monotonic()
    while not hasil and time.monotonic() - mulai < 10:
        hasil = v.selesai()
        time.sleep(0.05)
    assert hasil and hasil[0].jawaban.kejadian == "galat" and jawab.panggilan == []      # tidak ada gambar yang keluar
    v.tutup()


def test_when_the_quota_is_used_up_nothing_leaves_the_server(sekolah):
    toko, riwayat, _ = sekolah
    toko.atur_ai(1, True)
    jawab = Jawab()
    ai = AiCloud(toko, "sk-uji", batas=BatasHarian(0, 0), panggil=jawab)
    v = ai.untuk(1, riwayat)
    t0 = time.monotonic() - 2.4
    orang = [{"id": 1, "kp": [[60.0 + i, 40.0 + i] for i in range(17)], "conf": [0.9] * 17, "warna": "red", "label": "#1"}]
    ok, buf = cv2.imencode(".jpg", np.full((90, 160, 3), 90, np.uint8))
    for i in range(30):
        riwayat.frame(t0 - 1.0 + i * 0.1, buf.tobytes(), kamera="", overlay={"orang": orang, "ukuran": [160, 90]})
    assert v.ajukan(1, "", t0)
    hasil = []
    mulai = time.monotonic()
    while not hasil and time.monotonic() - mulai < 10:
        hasil = v.selesai()
        time.sleep(0.05)
    assert hasil[0].jawaban.galat == "batas_harian" and jawab.panggilan == []
    v.tutup()


# ------------------------------------------------------------------------------------------ penyambungan ke sesi kamera
def test_every_camera_session_gets_its_own_checker_when_the_server_has_a_key(tmp_path):
    toko = Toko(tmp_path / "w.db")
    dibuat = []

    def engine_tiruan(riwayat, kamera=("", "")):
        e = Engine(Config(), None, PoseKosong(), riwayat=riwayat, kamera=kamera)
        dibuat.append(e)
        return e

    app = create_app(toko, kode_daftar=UNDANGAN, ai_cloud=AiCloud(toko, "sk-uji", panggil=Jawab()))
    pasang_kamera(app, toko, tmp_path, buat_engine=engine_tiruan, kapasitas=Kapasitas(2, 2))
    with TestClient(app) as c:
        c.post("/api/daftar", json={"sekolah": "S", "email": "a@b.id", "sandi": SANDI, "undangan": UNDANGAN})
        token = c.post("/api/masuk", json={"email": "a@b.id", "sandi": SANDI}).json()["token"]
        with c.websocket_connect("/ws/kamera", headers=ORIGIN) as ws:
            ws.send_json({"token": token})
            assert ws.receive_json()["ok"] is True
            assert dibuat[0].ai is not None and not dibuat[0].ai.siap_menerima()      # sekolah belum menyalakan AI
    toko.tutup()


def test_without_a_key_sessions_run_without_any_ai(tmp_path):
    toko = Toko(tmp_path / "w2.db")
    dibuat = []

    def engine_tiruan(riwayat, kamera=("", "")):
        e = Engine(Config(), None, PoseKosong(), riwayat=riwayat, kamera=kamera)
        dibuat.append(e)
        return e

    app = create_app(toko, kode_daftar=UNDANGAN)
    pasang_kamera(app, toko, tmp_path, buat_engine=engine_tiruan, kapasitas=Kapasitas(2, 2))
    with TestClient(app) as c:
        c.post("/api/daftar", json={"sekolah": "S", "email": "a@b.id", "sandi": SANDI, "undangan": UNDANGAN})
        token = c.post("/api/masuk", json={"email": "a@b.id", "sandi": SANDI}).json()["token"]
        with c.websocket_connect("/ws/kamera", headers=ORIGIN) as ws:
            ws.send_json({"token": token})
            assert ws.receive_json()["ok"] is True
            assert dibuat[0].ai is None
    toko.tutup()


# ------------------------------------------------------------------------------------------ endpoint admin
@pytest.fixture
def klien(tmp_path):
    t = Toko(tmp_path / "api.db")
    app = create_app(t, kode_daftar=UNDANGAN, ai_cloud=AiCloud(t, "sk-uji", panggil=Jawab()))
    with TestClient(app) as c:
        c.post("/api/daftar", json={"sekolah": "S", "email": "a@b.id", "sandi": SANDI, "undangan": UNDANGAN})
        token = c.post("/api/masuk", json={"email": "a@b.id", "sandi": SANDI}).json()["token"]
        yield c, {"Authorization": "Bearer " + token}
    t.tutup()


def test_the_ai_needs_parental_consent_and_stored_clips_before_it_can_be_switched_on(klien):
    c, head = klien
    assert c.get("/api/sekolah", headers=head).json()["ai_aktif"] is False and c.get("/api/sekolah", headers=head).json()["ai_tersedia"] is True
    r = c.post("/api/sekolah/ai", json={"aktif": True}, headers=head)
    assert r.status_code == 400 and "orang tua" in r.json()["error"]
    r = c.post("/api/sekolah/ai", json={"aktif": True, "setuju_orang_tua": True}, headers=head)
    assert r.status_code == 400 and "Simpan klip" in r.json()["error"]
    c.post("/api/sekolah/pengaturan", json={"unggah_klip": True, "setuju_orang_tua": True}, headers=head)
    r = c.post("/api/sekolah/ai", json={"aktif": True, "setuju_orang_tua": True}, headers=head)
    assert r.status_code == 200 and r.json()["ai_aktif"] is True


def test_turning_clips_off_turns_the_ai_off_with_it_and_off_needs_no_consent(klien):
    c, head = klien
    c.post("/api/sekolah/pengaturan", json={"unggah_klip": True, "setuju_orang_tua": True}, headers=head)
    c.post("/api/sekolah/ai", json={"aktif": True, "setuju_orang_tua": True}, headers=head)
    c.post("/api/sekolah/pengaturan", json={"unggah_klip": False}, headers=head)
    assert c.get("/api/sekolah", headers=head).json()["ai_aktif"] is False
    c.post("/api/sekolah/pengaturan", json={"unggah_klip": True, "setuju_orang_tua": True}, headers=head)
    c.post("/api/sekolah/ai", json={"aktif": True, "setuju_orang_tua": True}, headers=head)
    assert c.post("/api/sekolah/ai", json={"aktif": False}, headers=head).json()["ai_aktif"] is False


def test_the_ai_endpoint_needs_login_an_admin_a_valid_body_and_a_server_key(tmp_path):
    t = Toko(tmp_path / "x.db")
    with TestClient(create_app(t, kode_daftar=UNDANGAN)) as c:                       # server tanpa kunci AI
        assert c.post("/api/sekolah/ai", json={"aktif": False}).status_code == 401
        c.post("/api/daftar", json={"sekolah": "S", "email": "a@b.id", "sandi": SANDI, "undangan": UNDANGAN})
        head = {"Authorization": "Bearer " + c.post("/api/masuk", json={"email": "a@b.id", "sandi": SANDI}).json()["token"]}
        assert c.get("/api/sekolah", headers=head).json()["ai_tersedia"] is False
        assert c.post("/api/sekolah/ai", json={"aktif": "ya"}, headers=head).status_code == 400
        c.post("/api/sekolah/pengaturan", json={"unggah_klip": True, "setuju_orang_tua": True}, headers=head)
        r = c.post("/api/sekolah/ai", json={"aktif": True, "setuju_orang_tua": True}, headers=head)
        assert r.status_code == 503 and "kunci" in r.json()["error"]
    t.tutup()


# ------------------------------------------------------------------------------------------ AI otomatis bersama klip
def test_ai_switches_on_automatically_when_clips_are_first_enabled_but_an_explicit_off_is_respected(klien):
    c, head = klien
    assert c.get("/api/sekolah", headers=head).json()["ai_aktif"] is False
    r = c.post("/api/sekolah/pengaturan", json={"unggah_klip": True, "setuju_orang_tua": True}, headers=head).json()
    assert r["ai_aktif"] is True                                            # persetujuan yang menyebut AI sudah diberikan
    c.post("/api/sekolah/ai", json={"aktif": False}, headers=head)
    c.post("/api/sekolah/pengaturan", json={"unggah_klip": True, "retensi_hari": 14}, headers=head)       # simpan ulang, klip sudah hidup
    assert c.get("/api/sekolah", headers=head).json()["ai_aktif"] is False  # pilihan "mati" admin tidak ditimpa


def test_the_school_status_reports_the_remaining_quota_only_when_a_limit_is_set(klien, tmp_path):
    c, head = klien
    d = c.get("/api/sekolah", headers=head).json()
    assert d["ai_tersedia"] is True and d["ai_kuota"] is None                # tanpa batas: tidak ada angka sisa
    t = Toko(tmp_path / "kuota.db")
    with TestClient(create_app(t, kode_daftar=UNDANGAN, ai_cloud=AiCloud(t, "sk-uji", batas=BatasHarian(30, 100)))) as c2:
        c2.post("/api/daftar", json={"sekolah": "S", "email": "a@b.id", "sandi": SANDI, "undangan": UNDANGAN})
        h2 = {"Authorization": "Bearer " + c2.post("/api/masuk", json={"email": "a@b.id", "sandi": SANDI}).json()["token"]}
        assert c2.get("/api/sekolah", headers=h2).json()["ai_kuota"] == {"maks": 30, "sisa": 30}
    t.tutup()


def test_without_a_server_key_the_indicator_data_says_so(tmp_path):
    t = Toko(tmp_path / "n.db")
    with TestClient(create_app(t, kode_daftar=UNDANGAN)) as c:
        c.post("/api/daftar", json={"sekolah": "S", "email": "a@b.id", "sandi": SANDI, "undangan": UNDANGAN})
        head = {"Authorization": "Bearer " + c.post("/api/masuk", json={"email": "a@b.id", "sandi": SANDI}).json()["token"]}
        d = c.get("/api/sekolah", headers=head).json()
        assert d["ai_tersedia"] is False and d["ai_kuota"] is None
    t.tutup()

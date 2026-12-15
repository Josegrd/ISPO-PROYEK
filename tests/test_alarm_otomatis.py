"""Alarm: ditahan sampai guru memeriksa (bawaan) atau kembali normal sendiri setelah 5 detik (pilihan sekolah)."""
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from cloud.app import create_app
from cloud.sesi_kamera import SesiKamera
from cloud.store import Toko
from sahabat.riwayat import Riwayat

UNDANGAN = "undangan-rahasia-sekolah"
SANDI = "sandi-panjang-1"


class MesinTiruan:
    """Alarm kekerasan yang bertahan sampai acknowledge(), seperti AlarmManager sungguhan."""

    def __init__(self):
        self.alarm, self.diperiksa = True, 0

    def step(self, t, frame):
        return SimpleNamespace(bar="kekerasan" if self.alarm else "aman", text="", fps=10.0, people=2, slow=False,
                               alarm_seq=1, slow_text="", overlays=[])

    def acknowledge(self):
        self.diperiksa += 1
        self.alarm = False
        return True


class Jam:
    t = 0.0

    def __call__(self):
        return self.t


@pytest.fixture
def lingkungan(tmp_path):
    toko = Toko(tmp_path / "a.db")
    toko.daftar_sekolah("SMP 29", "a@b.id", SANDI)
    riwayat = Riwayat(tmp_path / "klip", keep_clips=False, background=False)
    mesin, jam = MesinTiruan(), Jam()
    sesi = SesiKamera(mesin, riwayat, toko, {"id": 1, "sekolah_id": 1, "nama": "P"}, clock=jam)
    ok, buf = cv2.imencode(".jpg", np.full((90, 160, 3), 80, np.uint8))
    yield toko, mesin, jam, sesi, buf.tobytes()
    toko.tutup()


def jalan(sesi, jam, jpeg, detik, langkah=0.2):
    hasil = None
    for _ in range(int(detik / langkah)):
        jam.t += langkah
        hasil = sesi.proses(jpeg)
    return hasil


def test_by_default_the_alarm_stays_until_the_teacher_checks_it(lingkungan):
    toko, mesin, jam, sesi, jpeg = lingkungan
    assert toko.sekolah(1)["alarm_otomatis"] is False
    hasil = jalan(sesi, jam, jpeg, 30)
    assert hasil["bar"] == "kekerasan" and mesin.diperiksa == 0              # 30 detik berlalu: tetap berbunyi


def test_with_the_automatic_choice_the_alarm_clears_itself_after_five_seconds(lingkungan):
    toko, mesin, jam, sesi, jpeg = lingkungan
    toko.atur_alarm(1, True)
    assert jalan(sesi, jam, jpeg, 3.0)["bar"] == "kekerasan" and mesin.diperiksa == 0      # belum 5 detik
    hasil = jalan(sesi, jam, jpeg, 4.0)
    assert mesin.diperiksa == 1 and hasil["bar"] == "aman"


def test_switching_the_choice_takes_effect_without_reconnecting(lingkungan):
    toko, mesin, jam, sesi, jpeg = lingkungan
    jalan(sesi, jam, jpeg, 8.0)
    assert mesin.diperiksa == 0
    toko.atur_alarm(1, True)
    jalan(sesi, jam, jpeg, 4.0)
    assert mesin.diperiksa == 1


def test_a_new_alarm_gets_its_own_five_seconds(lingkungan):
    toko, mesin, jam, sesi, jpeg = lingkungan
    toko.atur_alarm(1, True)
    jalan(sesi, jam, jpeg, 8.0)
    assert mesin.diperiksa == 1
    mesin.alarm = True                                                       # alarm baru
    jalan(sesi, jam, jpeg, 3.0)
    assert mesin.diperiksa == 1
    jalan(sesi, jam, jpeg, 4.0)
    assert mesin.diperiksa == 2


def test_only_an_admin_can_change_the_choice_and_it_must_be_a_boolean(tmp_path):
    t = Toko(tmp_path / "x.db")
    with TestClient(create_app(t, kode_daftar=UNDANGAN)) as c:
        assert c.post("/api/sekolah/alarm", json={"otomatis": True}).status_code == 401
        c.post("/api/daftar", json={"sekolah": "S", "email": "a@b.id", "sandi": SANDI, "undangan": UNDANGAN})
        head = {"Authorization": "Bearer " + c.post("/api/masuk", json={"email": "a@b.id", "sandi": SANDI}).json()["token"]}
        assert c.post("/api/sekolah/alarm", json={"otomatis": "ya"}, headers=head).status_code == 400
        assert c.post("/api/sekolah/alarm", json={"otomatis": True}, headers=head).json()["alarm_otomatis"] is True
        assert c.get("/api/sekolah", headers=head).json()["alarm_otomatis"] is True
        assert c.post("/api/sekolah/alarm", json={"otomatis": False}, headers=head).json()["alarm_otomatis"] is False
    t.tutup()

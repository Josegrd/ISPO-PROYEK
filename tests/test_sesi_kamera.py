"""Sesi kamera browser: penyamaran klip, pemilihan Riwayat dari pengaturan sekolah, jalur alarm, dan gambar tidak valid."""
import cv2
import numpy as np
import pytest

from cloud.sesi_kamera import MAKS_JPEG_BYTE, MIN_ANTAR_S, RiwayatSamar, SesiKamera, buat_riwayat
from cloud.store import Toko
from sahabat.config import Config
from sahabat.engine import Engine
from sahabat.riwayat import Riwayat
from tests.helpers import ticks
from tests.scenes import repeated_punch


def jpeg(image):
    ok, buf = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 95])
    assert ok
    return buf.tobytes()


def noise(size=(240, 320)):
    """Papan catur 8 px (sejajar blok JPEG, jadi bertahan dua kali kompresi) dengan tekstur 3 px yang lebih halus di area
    kepala. Derau acak tidak cocok: kompresi JPEG saja sudah mengubahnya jauh."""
    ys, xs = np.mgrid[0:size[0], 0:size[1]]
    papan = np.where(((ys // 8) + (xs // 8)) % 2 == 0, 192, 64).astype(np.uint8)
    halus = np.where(((ys // 3) + (xs // 3)) % 2 == 0, 255, 0).astype(np.uint8)
    papan[45:75, 140:180] = halus[45:75, 140:180]
    return np.dstack([papan] * 3)


def decode(data):
    return cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)


def orang_di(x, y, conf=1.0):
    """Satu orang: kepala (titik 0-4) di sekitar (x, y), bahu di bawahnya, sisanya lebih bawah lagi."""
    kp = np.zeros((17, 2))
    kp[0:5] = [x, y]
    kp[0:5, 0] += np.array([0, -6, 6, -10, 10])
    kp[5], kp[6] = [x - 20, y + 30], [x + 20, y + 30]
    kp[7:] = [x, y + 90]
    return {"kp": kp.tolist(), "conf": [conf] * 17}


def selisih(a, b):
    return float(np.abs(a.astype(int) - b.astype(int)).mean())


def test_head_is_pixelated_but_the_rest_of_the_frame_is_kept():
    asli = noise()
    hasil = decode(RiwayatSamar._aman(jpeg(asli), {"orang": [orang_di(160, 60)]}))
    kepala = (slice(45, 75), slice(140, 180))
    jauh = (slice(150, 230), slice(10, 100))
    assert hasil[kepala].std() < asli[kepala].std() * 0.5          # kepala jadi blok-blok halus
    assert selisih(hasil[jauh], asli[jauh]) < 12                   # bagian lain tetap (hanya kompresi JPEG)


def test_frame_without_overlay_is_pixelated_entirely():
    asli = noise()
    hasil = decode(RiwayatSamar._aman(jpeg(asli), None))
    assert hasil.std() < asli.std() * 0.3


def test_person_whose_head_cannot_be_found_pixelates_the_whole_frame():
    asli = noise()
    hasil = decode(RiwayatSamar._aman(jpeg(asli), {"orang": [orang_di(160, 60, conf=0.0)]}))
    assert hasil.std() < asli.std() * 0.3


def test_frame_with_nobody_is_left_alone():
    asli = noise()
    assert selisih(decode(RiwayatSamar._aman(jpeg(asli), {"orang": []})), asli) < 12


def test_undecodable_bytes_become_empty_not_a_crash():
    assert RiwayatSamar._aman(b"bukan jpeg", {"orang": []}) == b""


def test_school_settings_pick_the_history_class_and_retention(tmp_path):
    hidup = buat_riwayat(tmp_path / "a", {"samarkan_klip": True, "unggah_klip": True, "retensi_hari": 14})
    assert type(hidup) is Riwayat and hidup.keep_clips and hidup.keep_days == 14      # tidak pernah disamarkan, apa pun isian lamanya
    terbuka = buat_riwayat(tmp_path / "b", {"samarkan_klip": False, "unggah_klip": False, "retensi_hari": 30})
    assert type(terbuka) is Riwayat and not terbuka.keep_clips


class Jam:
    t = 0.0

    def __call__(self):
        return self.t


class PoseTiruan:
    def __init__(self, jam):
        self.jam = jam

    def detect(self, frame):
        return repeated_punch(self.jam.t)


@pytest.fixture
def sesi(tmp_path):
    jam = Jam()
    toko = Toko(tmp_path / "cloud.db")
    toko.daftar_sekolah("SMP", "a@b.id", "sandi-panjang-1")
    perangkat = toko.perangkat_browser(1)
    riwayat = Riwayat(tmp_path / "riwayat", keep_clips=False)
    engine = Engine(Config(), None, PoseTiruan(jam), riwayat=riwayat)
    yield SesiKamera(engine, riwayat, toko, perangkat, clock=jam), jam, toko
    toko.tutup()


def putar(sesi, jam, dari, sampai):
    hasil = None
    for t in ticks(dari, sampai):
        jam.t = t
        hasil = sesi.proses(jpeg(np.zeros((90, 160, 3), np.uint8)))
    return hasil


def test_violence_alarm_flows_from_frames_to_status_and_the_cloud_event_list(sesi):
    s, jam, toko = sesi
    putar(s, jam, 0.0, 22.0)
    status = s.proses(jpeg(np.zeros((90, 160, 3), np.uint8)))
    assert status["ok"] and status["alarm_seq"] >= 1
    kejadian = toko.daftar_kejadian(1)
    assert kejadian and {k["jenis"] for k in kejadian} == {"kekerasan"} and kejadian[0]["perangkat"] == "Browser"
    assert len({k["id"] for k in kejadian}) == len(kejadian)         # tiap kejadian ditulis sekali


def test_status_fields_are_what_the_page_needs(sesi):
    s, jam, _ = sesi
    jam.t = 1.0
    status = s.proses(jpeg(np.zeros((90, 160, 3), np.uint8)))
    assert set(status) >= {"ok", "bar", "text", "fps", "people", "slow", "alarm_seq"} and status["ok"] is True


@pytest.mark.parametrize("data", [b"", b"x" * (MAKS_JPEG_BYTE + 1), b"bukan jpeg", None, "teks"])
def test_invalid_frames_are_refused_without_touching_the_engine(sesi, data):
    s, jam, _ = sesi
    jam.t = 5.0
    assert s.proses(data)["ok"] is False


def test_frames_arriving_too_fast_are_skipped(sesi):
    s, jam, _ = sesi
    jam.t = 10.0
    s.proses(jpeg(np.zeros((90, 160, 3), np.uint8)))
    jam.t = 10.0 + MIN_ANTAR_S / 2
    assert s.proses(jpeg(np.zeros((90, 160, 3), np.uint8)))["dilewati"] is True


def test_oversized_dimensions_are_refused(sesi):
    s, jam, _ = sesi
    jam.t = 3.0
    besar = np.zeros((2200, 2300, 3), np.uint8)
    assert s.proses(jpeg(besar))["ok"] is False


def test_close_is_safe_to_call_twice(sesi):
    s, _, _ = sesi
    s.tutup()
    s.tutup()


def test_skeleton_data_is_sent_only_when_asked_and_has_the_shape_the_page_draws(sesi):
    s, jam, _ = sesi
    jam.t = 1.0
    tanpa = s.proses(jpeg(np.zeros((90, 160, 3), np.uint8)))
    assert "orang" not in tanpa and "ukuran" not in tanpa                      # jalur penghubung tetap ringan
    jam.t = 2.0
    dengan = s.proses(jpeg(np.zeros((90, 160, 3), np.uint8)), kerangka=True)
    assert dengan["ukuran"] == [160, 90] and len(dengan["orang"]) == dengan["people"] >= 1
    orang = dengan["orang"][0]
    assert set(orang) == {"id", "warna", "label", "kp", "conf"} and orang["warna"] in ("green", "red", "gray", "out")
    assert len(orang["kp"]) == 17 and all(len(titik) == 2 for titik in orang["kp"]) and len(orang["conf"]) == 17

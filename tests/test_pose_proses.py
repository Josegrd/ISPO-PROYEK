"""PoseProses: model pose di proses terpisah per kamera (bukti dari uji beban VPS: satu proses banyak model jauh lebih lambat)."""
import gc
import os
import time

import numpy as np
import pytest

from cloud.pose_proses import PengaturInti, PoseProses
from sahabat.types import Person


class PoseTiruan:
    def __init__(self, imgsz):
        self.imgsz, self.dipanggil = imgsz, 0

    def detect(self, frame):
        self.dipanggil += 1
        if frame.shape[0] == 1:
            raise ValueError("frame rusak")
        xy = np.full((17, 2), float(frame.shape[1]), dtype=np.float32)
        return [Person(self.dipanggil, xy, np.ones(17, dtype=np.float32), (0.0, 0.0, 1.0, 1.0))]

    def reset(self):
        self.dipanggil = 0


def buat_tiruan(imgsz):
    return PoseTiruan(imgsz)


def buat_gagal(imgsz):
    raise FileNotFoundError("model tidak ada")


def test_pekerja_menjawab_detect_dan_reset_lintas_proses():
    pose = PoseProses(416, buat=buat_tiruan)
    try:
        a = pose.detect(np.zeros((4, 7, 3), np.uint8))
        assert a[0].track_id == 1 and a[0].kp.shape == (17, 2) and a[0].kp[0, 0] == 7.0           # Person utuh melewati pipa
        assert pose.detect(np.zeros((4, 7, 3), np.uint8))[0].track_id == 2
        pose.reset()
        assert pose.detect(np.zeros((4, 7, 3), np.uint8))[0].track_id == 1                        # keadaan pekerja dikosongkan
        assert pose._proses.pid != os.getpid()
    finally:
        pose.tutup()


def test_galat_di_pekerja_sampai_ke_pemanggil_dan_pekerja_tetap_hidup():
    pose = PoseProses(416, buat=buat_tiruan)
    try:
        with pytest.raises(RuntimeError, match="frame rusak"):
            pose.detect(np.zeros((1, 7, 3), np.uint8))
        assert pose.detect(np.zeros((4, 7, 3), np.uint8))[0].track_id >= 1
    finally:
        pose.tutup()


def test_gagal_memuat_model_dilaporkan_dan_kelompok_inti_dilepas():
    pengatur = PengaturInti([0, 1], 2)
    with pytest.raises(RuntimeError, match="model tidak ada"):
        PoseProses(416, pengatur, buat=buat_gagal)
    assert pengatur.ambil()[0] == 0 and pengatur.ambil()[0] == 1                            # kedua kelompok bebas lagi


def test_tutup_menghentikan_proses_dan_melepas_kelompok():
    pengatur = PengaturInti([0, 1, 2, 3], 2)
    pose = PoseProses(416, pengatur, buat=buat_tiruan)
    proses = pose._proses
    assert proses.is_alive() and pengatur._dipakai == {0}
    pose.tutup()
    assert not proses.is_alive() and pengatur._dipakai == set()
    pose.tutup()                                                                            # aman dipanggil dua kali


def test_objek_dibuang_tanpa_tutup_pekerjanya_tetap_dihentikan():
    pose = PoseProses(416, buat=buat_tiruan)
    proses = pose._proses
    del pose
    gc.collect()
    for _ in range(50):
        if not proses.is_alive():
            break
        time.sleep(0.1)
    assert not proses.is_alive()


def test_pengatur_inti_membagi_rata_tidak_tumpang_tindih_dan_berbagi_bila_penuh():
    p = PengaturInti([0, 1, 2, 3, 4, 5], 3)
    a, b, c = p.ambil(), p.ambil(), p.ambil()
    assert [x[0] for x in (a, b, c)] == [0, 1, 2]
    assert sorted(a[1] + b[1] + c[1]) == [0, 1, 2, 3, 4, 5] and not set(a[1]) & set(b[1])
    assert p.ambil()[0] == -1                                                               # penuh: berbagi (indeks -1 = tidak perlu dilepas)
    p.lepas(1)
    assert p.ambil()[0] == 1

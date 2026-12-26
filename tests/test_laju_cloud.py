"""Laju penilaian cloud: bisa diatur (SAHABAT_CLOUD_FPS), konfirmasi alarm ikut diskalakan supaya durasinya tetap, dan jumlah thread inferensi
mengikuti kuota CPU kontainer (kuota Docker tidak membatasi jumlah inti yang dilihat OpenVINO)."""
import math
import os

import pytest

from cloud import cpu
from cloud.sesi_kamera import MIN_ANTAR_S, config_laju, fps_cloud
from sahabat.config import Config


@pytest.mark.parametrize("env, harapan", [({}, 15.0), ({"SAHABAT_CLOUD_FPS": "20"}, 20.0), ({"SAHABAT_CLOUD_FPS": "10"}, 10.0),
                                          ({"SAHABAT_CLOUD_FPS": "2"}, 5.0), ({"SAHABAT_CLOUD_FPS": "999"}, 30.0),
                                          ({"SAHABAT_CLOUD_FPS": "abc"}, 15.0), ({"SAHABAT_CLOUD_FPS": ""}, 15.0)])
def test_laju_dari_env_dibatasi_dan_kembali_ke_bawaan_bila_salah(env, harapan):
    assert fps_cloud(env) == harapan


def test_frame_yang_lebih_rapat_dari_laju_dilewati():
    assert MIN_ANTAR_S == pytest.approx(0.8 / fps_cloud(os.environ))


def test_konfirmasi_alarm_diskalakan_supaya_durasinya_tetap():
    dasar = Config()
    assert config_laju(dasar, 10.0) == dasar                                      # 10 Hz: tidak ada yang berubah
    c = config_laju(dasar, 15.0)
    assert c.rate_hz == 15.0
    assert (c.confirm_k, c.confirm_n) == (9, 15) and (c.fall_confirm_k, c.fall_confirm_n) == (5, 8)
    for k0, n0, k1, n1 in ((dasar.confirm_k, dasar.confirm_n, c.confirm_k, c.confirm_n),
                           (dasar.fall_confirm_k, dasar.fall_confirm_n, c.fall_confirm_k, c.fall_confirm_n)):
        assert n1 / 15.0 == pytest.approx(n0 / 10.0, abs=0.04)                    # lamanya jendela (detik) hampir sama
        assert k1 / n1 >= k0 / n0 - 1e-9                                          # tidak lebih longgar dari aslinya
    assert c.history_s == dasar.history_s and c.fall_window_s == dasar.fall_window_s     # yang berbasis detik tidak disentuh


def test_kuota_cpu_cgroup_v2_dan_v1():
    assert cpu.kuota_cgroup(lambda p: "600000 100000\n" if p.endswith("cpu.max") else None) == 6.0
    assert cpu.kuota_cgroup(lambda p: "max 100000\n" if p.endswith("cpu.max") else None) is None
    assert cpu.kuota_cgroup(lambda p: {"cpu.cfs_quota_us": "250000\n", "cpu.cfs_period_us": "100000\n"}.get(p.rsplit("/", 1)[-1])) == 2.5
    assert cpu.kuota_cgroup(lambda p: {"cpu.cfs_quota_us": "-1\n", "cpu.cfs_period_us": "100000\n"}.get(p.rsplit("/", 1)[-1])) is None
    assert cpu.kuota_cgroup(lambda p: None) is None


def test_jumlah_thread_mengikuti_kuota_inti_tersedia_dan_env():
    v2 = lambda p: "600000 100000" if p.endswith("cpu.max") else None            # noqa: E731
    assert cpu.thread_efektif({}, inti_tersedia=16, baca=v2) == 6
    assert cpu.thread_efektif({}, inti_tersedia=4, baca=v2) == 4                  # tak boleh melebihi inti nyata
    assert cpu.thread_efektif({}, inti_tersedia=8, baca=lambda p: None) == 8      # tanpa kuota: tidak mengubah apa pun
    assert cpu.thread_efektif({"SAHABAT_CLOUD_CPU": "3"}, inti_tersedia=16, baca=lambda p: None) == 3
    assert cpu.thread_efektif({"SAHABAT_CLOUD_CPU": "0"}, inti_tersedia=16, baca=lambda p: None) == 16     # salah: diabaikan
    assert cpu.thread_efektif({}, inti_tersedia=16, baca=lambda p: "250000 100000" if p.endswith("cpu.max") else None) == math.ceil(2.5)


def test_batasi_hanya_mengecilkan_afinitas_dan_mengisi_env(monkeypatch):
    dipasang = {}
    monkeypatch.setattr(cpu.os, "sched_getaffinity", lambda _: set(range(16)), raising=False)
    monkeypatch.setattr(cpu.os, "sched_setaffinity", lambda pid, inti: dipasang.update(inti=set(inti)), raising=False)
    v2 = lambda p: "600000 100000" if p.endswith("cpu.max") else None            # noqa: E731
    env = {}
    n = cpu.batasi(env, baca=v2)
    assert n == 6 and len(dipasang["inti"]) == 6 and dipasang["inti"] <= set(range(16))
    assert env["OMP_NUM_THREADS"] == "6" and env["OPENBLAS_NUM_THREADS"] == "6"
    env2 = {"OMP_NUM_THREADS": "2"}
    cpu.batasi(env2, baca=v2)
    assert env2["OMP_NUM_THREADS"] == "2"                                         # pilihan admin yang sudah ada tidak ditimpa
    dipasang.clear()
    assert cpu.batasi({}, baca=lambda p: None) == 16 and "inti" not in dipasang    # tanpa kuota: tidak menyentuh afinitas

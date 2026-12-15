"""Uji beban: hanya logika murni (pembagian inti, ringkasan, kesimpulan). Proses dan model nyata tidak dijalankan."""
import pytest

from cloud.uji_beban import bagi_inti, ringkas, terbanyak_muat


def test_cores_are_split_evenly_and_never_empty():
    assert bagi_inti([0, 1, 2, 3], 1) == [[0, 1, 2, 3]]
    assert bagi_inti([0, 1, 2, 3], 2) == [[0, 2], [1, 3]]
    assert bagi_inti([0, 1, 2, 3], 4) == [[0], [1], [2], [3]]
    assert all(len(c) >= 1 for c in bagi_inti([0, 1, 2, 3], 3))


def test_more_cameras_than_cores_share_cores():
    assert bagi_inti([0, 1], 4) == [[0], [1], [0], [1]]


@pytest.mark.parametrize("inti,n", [([], 1), ([0], 0)])
def test_invalid_split_is_refused(inti, n):
    with pytest.raises(ValueError):
        bagi_inti(inti, n)


def test_summary_uses_the_slowest_camera_for_the_verdict():
    cepat = ringkas([20.0, 21.0], target=5.0)
    assert cepat["kamera"] == 2 and cepat["terendah"] == 20.0 and cepat["muat"] is True
    lambat = ringkas([20.0, 3.0], target=5.0)             # satu kamera yang tersiksa membuat semuanya tidak muat
    assert lambat["muat"] is False and lambat["rata_rata"] == 11.5


def test_summary_of_nothing_is_not_a_fit():
    assert ringkas([], 5.0)["muat"] is False


def test_pipeline_overhead_is_included_in_the_verdict():
    # inferensi 5,2/dtk belum tentu cukup 5 penilaian/dtk setelah biaya fitur dan model penilai ditambahkan
    assert ringkas([5.2], target=5.0)["muat"] is False and ringkas([8.0], target=5.0)["muat"] is True


def test_largest_fit_stops_at_the_first_failure():
    hasil = [{"kamera": 1, "muat": True}, {"kamera": 2, "muat": True}, {"kamera": 3, "muat": False}, {"kamera": 4, "muat": True}]
    assert terbanyak_muat(hasil) == 2                      # 4 yang kebetulan lolos tidak dihitung setelah 3 gagal
    assert terbanyak_muat([{"kamera": 1, "muat": False}]) == 0 and terbanyak_muat([]) == 0

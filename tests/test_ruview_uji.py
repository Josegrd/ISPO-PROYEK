import json

from latih.ruview_uji import GRACE_AFTER_S, INSTRUKSI, WINDOW_S, Rekam, jadwal, nilai_jatuh, nilai_posisi


def msg(fall, gerak=0.0, hadir=0.0, node=1, rssi=-60):
    return json.dumps({"type": "edge_vitals", "node_id": node, "fall_detected": fall, "motion_energy": gerak,
                       "presence_score": hadir, "rssi": rssi})


def test_schedule_has_every_label_equally_often_and_is_reproducible():
    a, b = jadwal(4, seed=1), jadwal(4, seed=1)
    assert a == b and len(a) == 4 * len(INSTRUKSI)
    assert all(a.count(label) == 4 for label in INSTRUKSI)
    assert a != jadwal(4, seed=2)


def test_only_rising_edges_count_and_garbage_is_ignored():
    r = Rekam()
    for t, fall in ((1.0, False), (2.0, True), (2.1, True), (3.0, False), (4.0, True)):
        r.terima(msg(fall), t)
    for junk in ("bukan json", "[1]", json.dumps({"type": "pose"}), json.dumps({"type": "edge_vitals", "node_id": 1})):
        r.terima(junk, 5.0)
    assert [t for t, _ in r.tepi] == [2.0, 4.0] and len(r.contoh) == 5


def test_fall_trials_are_scored_by_edges_inside_their_window_and_strays_are_counted():
    r = Rekam()
    r.terima(msg(False), 0.0)
    r.terima(msg(True), 12.0)                      # dalam jendela percobaan jatuh (go=10)
    r.terima(msg(False), 13.0)
    r.terima(msg(True), 31.0)                      # dalam jendela duduk_cepat (go=30): alarm keliru
    r.terima(msg(False), 32.0)
    r.terima(msg(True), 60.0)                      # di luar semua percobaan
    trials = [{"label": "jatuh", "go": 10.0}, {"label": "jatuh", "go": 20.0},
              {"label": "duduk_cepat", "go": 30.0}, {"label": "tepuk_keras", "go": 40.0}]
    out = nilai_jatuh(r, trials)
    assert out["jatuh_tertangkap"] == "1/2"
    assert out["gerakan_biasa_keliru"] == "1/2"
    assert out["sinyal_di_luar_percobaan"] == 1
    assert out["per_label"]["duduk_cepat"] == {"percobaan": 1, "terdeteksi": 1}
    assert out["percobaan"][0]["tunda_s"] == 2.0 and out["percobaan"][1]["tunda_s"] is None


def test_signal_just_after_the_window_still_belongs_to_the_trial_but_later_does_not():
    r = Rekam()
    r.terima(msg(False), 0.0)
    r.terima(msg(True), 10.0 + WINDOW_S + GRACE_AFTER_S - 0.1)
    assert nilai_jatuh(r, [{"label": "jatuh", "go": 10.0}])["jatuh_tertangkap"] == "1/1"
    late = Rekam()
    late.terima(msg(False), 0.0)
    late.terima(msg(True), 10.0 + WINDOW_S + GRACE_AFTER_S + 0.5)
    out = nilai_jatuh(late, [{"label": "jatuh", "go": 10.0}])
    assert out["jatuh_tertangkap"] == "0/1" and out["sinyal_di_luar_percobaan"] == 1


def _stages(r, plan):
    """plan: [(grup, mulai, nilai)] -> 12 sampel per tahap, tiap 0,5 detik."""
    out = []
    for grup, mulai, nilai in plan:
        for i in range(12):
            r.terima(msg(False, gerak=nilai + (i % 3) * 0.1, rssi=-60), mulai + 0.2 + i * 0.5)
        out.append({"grup": grup, "mulai": mulai, "selesai": mulai + 6.5})
    return out


def test_position_says_sensitive_when_walking_clearly_raises_the_signal():
    r = Rekam()
    tahap = _stages(r, [("diam", 0.0, 2.0), ("jalan", 10.0, 8.0), ("diam", 20.0, 2.2), ("jalan", 30.0, 7.5)])
    out = nilai_posisi(r, tahap)
    assert out["grup"]["diam"]["contoh"] == 24 and out["grup"]["jalan"]["contoh"] == 24
    verdict = out["jalan_dibanding_diam"]
    assert verdict["selisih_median"] > 5 and verdict["p_satu_sisi"] < 0.01 and "peka)" in verdict["kesimpulan"]
    assert len(out["mentah"]) == 4 and out["mentah"][0]["gerak"][0] == 2.0


def test_position_does_not_claim_sensitivity_when_walking_is_not_higher_than_still():
    r = Rekam()
    same = nilai_posisi(r, _stages(r, [("diam", 0.0, 5.0), ("jalan", 10.0, 5.0), ("diam", 20.0, 5.0), ("jalan", 30.0, 5.0)]))
    assert "tidak ada bukti" in same["jalan_dibanding_diam"]["kesimpulan"]
    r2 = Rekam()
    lower = nilai_posisi(r2, _stages(r2, [("diam", 0.0, 9.0), ("jalan", 10.0, 5.0), ("diam", 20.0, 9.0), ("jalan", 30.0, 5.0)]))
    assert lower["jalan_dibanding_diam"]["selisih_median"] < 0 and "curiga" in lower["jalan_dibanding_diam"]["kesimpulan"]


def test_position_with_too_few_samples_gives_no_verdict_and_invents_nothing():
    r = Rekam()
    out = nilai_posisi(r, [{"grup": "diam", "mulai": 0.0, "selesai": 6.0}, {"grup": "jalan", "mulai": 10.0, "selesai": 16.0}])
    assert "jalan_dibanding_diam" not in out and out["grup"]["diam"]["gerak_median"] is None


def test_schedule_can_be_limited_to_chosen_labels_and_rejects_unknown_ones():
    short = jadwal(3, pilih=["jatuh", "lompat"])
    assert len(short) == 6 and set(short) == {"jatuh", "lompat"} and short.count("jatuh") == 3
    import pytest
    with pytest.raises(ValueError):
        jadwal(2, pilih=["jatuh", "terbang"])

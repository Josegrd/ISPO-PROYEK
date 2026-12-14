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


def test_position_summary_gives_medians_and_motion_ratio():
    r = Rekam()
    for i in range(10):
        r.terima(msg(False, gerak=1.0, hadir=2.0, rssi=-70), 1.0 + i * 0.5)       # diam jauh: t 1..5.5
        r.terima(msg(False, gerak=6.0, hadir=5.0, rssi=-60), 11.0 + i * 0.5)      # jalan: t 11..15.5
    out = nilai_posisi(r, [{"nama": "diam_jauh", "mulai": 0.0, "selesai": 6.0},
                           {"nama": "jalan_antara", "mulai": 10.0, "selesai": 16.0},
                           {"nama": "diam_dekat_node", "mulai": 20.0, "selesai": 26.0}])
    assert out["diam_jauh"]["gerak_median"] == 1.0 and out["jalan_antara"]["gerak_median"] == 6.0
    assert out["rasio_gerak_jalan_per_diam"] == 6.0 and out["jalan_antara"]["rssi_median"] == -60
    assert out["diam_dekat_node"]["gerak_median"] is None            # tidak ada contoh: tidak mengarang angka

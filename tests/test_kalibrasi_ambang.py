"""Kalibrasi ambang dari tanda guru: klip Riwayat sintetis (zip dengan overlay.json berisi skor per frame)."""
import json
import zipfile

from latih.kalibrasi_ambang import baca_kejadian, kalibrasi, puncak_skor, usul
from sahabat.riwayat import CLIP_DIR, LOG_FILE, META_FILE, OVERLAY_FILE, TIMES_FILE


def tulis_klip(folder, kid, skor, kejadian_t=2.0, tanpa_skor=False):
    (folder / CLIP_DIR).mkdir(parents=True, exist_ok=True)
    times = [i * 0.5 for i in range(len(skor))]
    overlay = [None if tanpa_skor else {"orang": [], "skor": {"jatuh": False, "kekerasan": s}} for s in skor]
    with zipfile.ZipFile(folder / CLIP_DIR / f"{kid}.zip", "w") as z:
        z.writestr(TIMES_FILE, "\n".join(map(str, times)))
        z.writestr(OVERLAY_FILE, json.dumps(overlay))
        z.writestr(META_FILE, json.dumps({"versi": 2, "lebar": 640, "tinggi": 480, "kejadian_t": kejadian_t}))


def catat(folder, rows):
    with (folder / LOG_FILE).open("a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


def isi_riwayat(folder, benar, keliru, kamera="cam1"):
    rows = []
    for i, p in enumerate(benar):
        kid = f"b{i}-{kamera}"
        tulis_klip(folder, kid, [0.1, 0.3, p, 0.2, 0.1])
        rows.append({"id": kid, "jenis": "kekerasan", "tanda": "benar", "kamera": kamera})
    for i, p in enumerate(keliru):
        kid = f"k{i}-{kamera}"
        tulis_klip(folder, kid, [0.1, 0.3, p, 0.2, 0.1])
        rows.append({"id": kid, "jenis": "kekerasan", "tanda": "keliru", "kamera": kamera})
    catat(folder, rows)


def test_peak_uses_scores_only_up_to_just_after_the_alarm(tmp_path):
    tulis_klip(tmp_path, "a", [0.2, 0.85, 0.9, 0.99], kejadian_t=1.0)        # t = 0, .5, 1, 1.5; batas 2.0: semua dihitung
    assert puncak_skor(tmp_path / CLIP_DIR / "a.zip") == 0.99
    tulis_klip(tmp_path, "b", [0.2, 0.85, 0.9, 0.7, 0.99], kejadian_t=0.5)   # t = 2.0 melewati 0.5 + 1.0: tidak dihitung
    assert puncak_skor(tmp_path / CLIP_DIR / "b.zip") == 0.9


def test_clip_without_scores_or_broken_is_skipped(tmp_path):
    tulis_klip(tmp_path, "x", [0.9, 0.9], tanpa_skor=True)
    assert puncak_skor(tmp_path / CLIP_DIR / "x.zip") is None
    (tmp_path / CLIP_DIR / "rusak.zip").write_bytes(b"bukan zip")
    assert puncak_skor(tmp_path / CLIP_DIR / "rusak.zip") is None
    assert puncak_skor(tmp_path / CLIP_DIR / "tidak-ada.zip") is None


def test_only_marked_violence_events_with_scores_are_read(tmp_path):
    for kid in ("ok", "jatuh", "belum"):
        tulis_klip(tmp_path, kid, [0.9, 0.9, 0.9])
    catat(tmp_path, [{"id": "ok", "jenis": "kekerasan", "tanda": "benar", "kamera": ""},
                     {"id": "jatuh", "jenis": "jatuh", "tanda": "benar"},
                     {"id": "belum", "jenis": "kekerasan", "tanda": ""},
                     {"id": "tanpa-klip", "jenis": "kekerasan", "tanda": "keliru"}])
    got = baca_kejadian(tmp_path)
    assert [(g["tanda"], g["kamera"]) for g in got] == [("benar", "(kamera utama)")]


def test_not_enough_data_gives_no_suggestion():
    r = usul([0.95] * 5, [0.82] * 20)
    assert r["usulan"] is None and "belum cukup" in r["alasan"]


def test_threshold_suppresses_false_alarms_but_keeps_the_real_ones():
    benar = [0.93, 0.95, 0.97, 0.99] * 5                 # 20 kejadian benar, semuanya >= 0.93
    keliru = [0.81, 0.83, 0.85, 0.88] * 5                # 20 alarm keliru, semuanya < 0.93
    r = usul(benar, keliru)
    assert r["usulan"] is not None and 0.89 <= r["usulan"] <= 0.93
    assert r["benar_tetap"] == 20 and r["keliru_tersaring"] == 20
    assert r["keliru_tersaring_selang"][0] < 1.0 and r["benar_tetap_selang"][0] < 1.0     # selang jujur, bukan 100%


def test_threshold_never_goes_below_the_current_one():
    r = usul([0.9] * 15, [0.85] * 15, lantai=0.8)
    assert r["usulan"] >= 0.8


def test_overlapping_scores_never_cost_more_than_five_percent_of_real_events():
    benar = [0.82, 0.9, 0.95] * 5
    keliru = [0.9, 0.95, 0.99] * 5                       # alarm keliru lebih tinggi dari kejadian benar
    r = usul(benar, keliru)
    assert r["usulan"] is None or r["benar_tetap"] / r["benar"] >= 0.95


def test_end_to_end_per_camera_and_overall(tmp_path):
    isi_riwayat(tmp_path, [0.95, 0.97, 0.99, 0.96, 0.98, 0.94, 0.97, 0.99, 0.95, 0.96],
                [0.81, 0.84, 0.82, 0.86, 0.83, 0.85, 0.81, 0.84, 0.82, 0.86], kamera="cam1")
    isi_riwayat(tmp_path, [0.9], [0.9], kamera="cam2")
    hasil = kalibrasi(tmp_path)
    assert hasil["per_kamera"]["cam1"]["usulan"] is not None
    assert hasil["per_kamera"]["cam2"]["usulan"] is None                  # satu kejadian tidak cukup
    assert hasil["semua"]["benar"] == 11 and hasil["semua"]["keliru"] == 11


def test_missing_history_is_empty_not_an_error(tmp_path):
    hasil = kalibrasi(tmp_path / "tidak-ada")
    assert hasil["semua"]["usulan"] is None and hasil["per_kamera"] == {}

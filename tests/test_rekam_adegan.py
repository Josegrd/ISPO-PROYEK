import numpy as np

from latih.ai_uji import ringkas as ringkas_metrik
from latih.rekam_adegan import BIASA, KEKERASAN, frame_aman, jadwal, manifest_adegan, pilih_merata


def orang(head=True):
    kp, conf = np.zeros((17, 2)), np.zeros(17)
    if head:
        for i, (dx, dy) in enumerate([(0, 0), (-5, -5), (5, -5), (-10, -2), (10, -2)]):
            kp[i], conf[i] = (80 + dx, 40 + dy), 0.9
    kp[5], kp[6], conf[5], conf[6] = (60, 70), (100, 70), 0.9, 0.9
    return {"kp": kp.tolist(), "conf": conf.tolist()}


def test_schedule_alternates_violence_and_ordinary_scenes_with_unique_ids():
    plan = jadwal(2)
    assert len(plan) == 2 * (len(KEKERASAN) + len(BIASA))
    assert len({item[0] for item in plan}) == len(plan)
    assert [label for _, label, _ in plan[:4]] == ["positif", "negatif", "positif", "negatif"]
    assert sum(label == "positif" for _, label, _ in plan) == 2 * len(KEKERASAN)


def test_a_frame_is_saved_only_when_everyone_in_it_can_be_anonymized():
    frame = np.random.default_rng(1).integers(0, 255, (120, 160, 3), dtype=np.uint8)
    assert frame_aman(frame, [], "kepala") is None                                   # tanpa orang: wajah bisa lolos
    ghost = {"kp": np.zeros((17, 2)).tolist(), "conf": np.zeros(17).tolist()}
    assert frame_aman(frame, [orang(), ghost], "kepala") is None                      # satu orang tak bisa disamarkan
    safe = frame_aman(frame, [orang(), orang()], "kepala")
    assert safe is not None and safe.std() < frame.std() and (frame != safe).any()


def test_manifest_matches_what_the_evaluator_expects_and_labels_follow_the_schedule(tmp_path):
    adegan = [{"id": "pukul_tertahan_1", "label": "positif", "teks": "x", "frame": 5},
              {"id": "tos_1", "label": "negatif", "teks": "y", "frame": 6}]
    manifest = manifest_adegan(adegan, {"dilewati_tanpa_orang": 1}, "kepala")
    first, second = manifest["kejadian"]
    assert first["jenis"] == "kekerasan" and first["label"] == "positif" and first["tanda"] == "benar"
    assert second["label"] == "negatif" and second["tanda"] == "keliru" and manifest["tingkat"] == "kepala"
    rows = [{"label": item["label"], "kejadian": "bukan" if item["label"] == "negatif" else "kekerasan",
             "keyakinan": 0.9, "detik": 1.0, "biaya": 0.0} for item in manifest["kejadian"]]
    assert ringkas_metrik(rows)["kejadian_benar_hilang"] == "0/1"                       # cocok dengan penilai ai_uji


def test_even_frame_selection_handles_short_and_empty_captures():
    assert pilih_merata([], 6) == [] and pilih_merata([1], 3) == [1, 1, 1]
    assert pilih_merata(list(range(10)), 3) == [0, 4, 9]

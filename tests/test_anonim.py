import numpy as np
import pytest

from sahabat.anonim import jumlah_tak_tersamarkan, kotak_kepala, samarkan


def person(cx=100.0, cy=60.0, conf=0.9, head=True, shoulders=True):
    kp = np.zeros((17, 2))
    c = np.zeros(17)
    if head:                                   # hidung, mata, telinga di sekitar (cx, cy)
        for i, (dx, dy) in enumerate([(0, 0), (-6, -6), (6, -6), (-12, -3), (12, -3)]):
            kp[i] = (cx + dx, cy + dy)
            c[i] = conf
    if shoulders:
        kp[5], kp[6] = (cx - 25, cy + 40), (cx + 25, cy + 40)
        c[5] = c[6] = conf
    return {"kp": kp.tolist(), "conf": c.tolist()}


def textured(h=200, w=240):
    rng = np.random.default_rng(3)
    return rng.integers(0, 255, (h, w, 3), dtype=np.uint8)


def test_head_region_is_pixelated_and_the_rest_of_the_frame_is_untouched():
    frame = textured()
    out = samarkan(frame, [person()])
    x0, y0, x1, y1 = (int(v) for v in kotak_kepala(np.array(person()["kp"]), np.array(person()["conf"])))
    inside_before, inside_after = frame[y0:y1, x0:x1], out[y0:y1, x0:x1]
    assert inside_after.std() < 0.25 * inside_before.std()             # detail wajah hilang
    outside = np.ones(frame.shape[:2], bool)
    outside[max(0, y0 - 1):y1 + 1, max(0, x0 - 1):x1 + 1] = False
    assert (out[outside] == frame[outside]).all()                       # selain kotak kepala tidak berubah
    assert (frame == textured()).all()                                  # frame asli tidak diubah


def test_head_is_estimated_from_shoulders_when_face_points_are_not_visible():
    p = person(head=False)
    box = kotak_kepala(np.array(p["kp"]), np.array(p["conf"]))
    assert box is not None and box[1] < 100 and box[0] < 100 < box[2]    # di atas bahu, di tengahnya
    out = samarkan(textured(), [p])
    assert out.std() < textured().std()


def test_body_level_pixelates_the_whole_visible_person_and_unknown_level_is_rejected():
    frame = textured()
    p = person()
    head_only = samarkan(frame, [p], "kepala")
    whole = samarkan(frame, [p], "tubuh")
    assert (whole != frame).sum() > (head_only != frame).sum()
    with pytest.raises(ValueError):
        samarkan(frame, [p], "wajah")


def test_people_without_enough_points_are_counted_so_the_caller_can_refuse_to_send():
    ghost = person(head=False, shoulders=False)
    assert jumlah_tak_tersamarkan([person(), ghost]) == 1
    assert jumlah_tak_tersamarkan([person()]) == 0
    assert (samarkan(textured(), [ghost]) == textured()).all()          # tidak ada yang diubah, tidak ada galat


def test_region_near_the_frame_edge_does_not_crash():
    out = samarkan(textured(80, 80), [person(cx=2.0, cy=2.0), person(cx=79.0, cy=79.0)])
    assert out.shape == (80, 80, 3)

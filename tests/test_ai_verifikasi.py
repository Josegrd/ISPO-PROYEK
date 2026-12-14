import time

import cv2
import numpy as np

from sahabat import ai_penilai
from sahabat.ai_verifikasi import GALAT_BERUNTUN_MAKS, Verifikator, pilih_indeks, siapkan_frame

RNG = np.random.default_rng(11)


def jpeg(h=120, w=160):
    return cv2.imencode(".jpg", RNG.integers(0, 255, (h, w, 3), dtype=np.uint8))[1].tobytes()


def orang(cx=80.0, cy=40.0, head=True):
    kp, conf = np.zeros((17, 2)), np.zeros(17)
    if head:
        for i, (dx, dy) in enumerate([(0, 0), (-5, -5), (5, -5), (-10, -2), (10, -2)]):
            kp[i], conf[i] = (cx + dx, cy + dy), 0.9
    kp[5], kp[6], conf[5], conf[6] = (cx - 20, cy + 30), (cx + 20, cy + 30), 0.9, 0.9
    return {"id": 1, "kp": kp.tolist(), "conf": conf.tolist(), "warna": "green", "label": ""}


def ring(n=10, step=0.5, t0=0.0, overlay=None):
    return [(t0 + i * step, jpeg(), {"orang": [orang()]} if overlay is None else overlay) for i in range(n)]


def test_frame_selection_is_spread_and_clamped():
    times = [i * 0.5 for i in range(12)]
    picked = pilih_indeks(times, 3.0, 6)
    assert picked == sorted(set(picked)) and len(picked) == 6 and pilih_indeks([], 1.0) == []


def test_only_frames_that_can_be_anonymized_are_prepared():
    frames = ring(8, overlay=None)
    frames[1] = (frames[1][0], frames[1][1], None)                          # tanpa kerangka
    frames[2] = (frames[2][0], frames[2][1], {"orang": []})                 # tanpa orang: wajah bisa lolos
    frames[3] = (frames[3][0], frames[3][1], {"orang": [orang(), orang(head=False, cx=30.0)]})
    frames[3][2]["orang"][1] = {"kp": np.zeros((17, 2)).tolist(), "conf": np.zeros(17).tolist()}   # orang tak bisa disamarkan
    out = siapkan_frame(frames, t_event=1.75, n=8)
    assert 0 < len(out) < 8 and all(b[:2] == b"\xff\xd8" for b in out)
    assert siapkan_frame([(0.0, jpeg(), None)], 0.0) == []


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def make(tanya, frames=None, siap=True, **kw):
    c = Clock()
    v = Verifikator(lambda kamera, t0, t1: frames if frames is not None else ring(), lambda: siap, "kunci",
                    clock=c, sleep=c.sleep, tanya=tanya, **kw)
    return v, c


def wait(v, n=1, seconds=5.0):
    out, end = [], time.monotonic() + seconds
    while len(out) < n and time.monotonic() < end:
        out += v.selesai()
        time.sleep(0.01)
    return out


def test_result_arrives_in_the_queue_with_the_model_and_status_reflects_it():
    seen = {}

    def tanya(frames, model, kunci, url, timeout):
        seen.update(n=len(frames), model=model, timeout=timeout)
        return ai_penilai.Jawaban("bukan", 0.9, "bercanda")

    v, c = make(tanya)
    assert v.ajukan(7, "", t_event=100.0) is True
    (hasil,) = wait(v)
    assert hasil.key == 7 and hasil.jawaban.kejadian == "bukan" and hasil.model == "claude-haiku-5-5"
    assert seen["n"] >= 1 and seen["timeout"] <= 20.0
    st = v.status()
    assert st["mode"] == "anotasi" and st["menunggu"] == 0 and st["terakhir"]["kejadian"] == "bukan"
    v.tutup()


def test_every_failure_becomes_an_error_answer_never_a_suppression():
    def boom(*a, **k):
        raise RuntimeError("rusak")

    v, _ = make(boom)
    v.ajukan(1, "", 100.0)
    assert wait(v)[0].jawaban.kejadian == "galat"
    none, _ = make(lambda *a, **k: ai_penilai.Jawaban("bukan", 0.99), frames=[(100.0, jpeg(), None)])
    none.ajukan(2, "", 100.0)
    late = wait(none)[0].jawaban
    assert late.kejadian == "galat" and late.galat == "tanpa_frame_aman"      # tak ada frame aman: tidak ada pendapat
    v.tutup(), none.tutup()


def test_too_little_time_left_gives_an_error_answer():
    v, c = make(lambda *a, **k: ai_penilai.Jawaban("bukan", 0.99), batas_s=2.0)      # tenggat terlalu pendek untuk panggilan API
    v.ajukan(1, "", 100.0)
    answer = wait(v)[0].jawaban
    assert answer.kejadian == "galat" and answer.galat == "terlambat"
    v.tutup()


def test_circuit_breaker_stops_calls_after_repeated_errors_and_recovers_later():
    v, c = make(lambda *a, **k: ai_penilai.Jawaban("galat", galat="X"))
    for key in range(GALAT_BERUNTUN_MAKS):
        assert v.ajukan(key, "", c.t) is True
        wait(v)
    assert v.ajukan(99, "", c.t) is False and v.status()["mati_s"] > 0              # diputus: Engine akan membunyikan alarm
    c.t += 400.0
    assert v.ajukan(100, "", c.t) is True
    wait(v)
    v.tutup()


def test_daily_cap_and_clips_disabled_refuse_without_calling_the_api():
    calls = []
    v, c = make(lambda *a, **k: calls.append(1) or ai_penilai.Jawaban("bukan", 0.9), batas_hari=2)
    assert [v.ajukan(i, "", c.t) for i in range(3)] == [True, True, False]
    wait(v, 2)
    assert len(calls) == 2
    off, _ = make(lambda *a, **k: calls.append(1), siap=False)
    assert off.ajukan(1, "", 100.0) is False and len(calls) == 2
    v.tutup(), off.tutup()


def test_env_switch_needs_both_the_flag_and_a_key_file(tmp_path):
    key = tmp_path / "k"
    key.write_text("sk-x", encoding="utf-8")
    env = {"SAHABAT_AI": "1", "SAHABAT_AI_KEY_FILE": str(key), "SAHABAT_AI_REDAM": "1", "SAHABAT_AI_AMBANG": "0.9",
           "SAHABAT_AI_TUNGGU_S": "abc"}
    v = Verifikator.dari_env(lambda *a: [], lambda: True, env)
    assert v.menahan is True and v.ambang == 0.9 and v.batas_s == 10.0           # angka rusak -> bawaan
    assert Verifikator.dari_env(lambda *a: [], lambda: True, {}) is None
    assert Verifikator.dari_env(lambda *a: [], lambda: True, {"SAHABAT_AI": "1", "SAHABAT_AI_KEY_FILE": str(tmp_path / "x")}) is None
    assert Verifikator.dari_env(lambda *a: [], lambda: True, {**env, "SAHABAT_AI_REDAM": "0"}).menahan is False
    v.tutup()

from types import SimpleNamespace

from sahabat.ai_penilai import Jawaban
from sahabat.ai_verifikasi import Hasil
from sahabat.config import Config
from sahabat.engine import Engine

from .helpers import ticks
from .scenes import repeated_punch
from .test_engine import BLACK, FakePose, FakeRiwayat
from .test_fall import fall_script


class AIRiwayat(FakeRiwayat):
    def __init__(self):
        super().__init__()
        self.ai = {}

    def event(self, t, jenis, mode, ids, sumber="model", **kw):
        super().event(t, jenis, mode, ids, sumber)
        return SimpleNamespace(id=f"r{len(self.events)}")

    def set_ai(self, record_id, ai):
        self.ai[record_id] = ai
        return True


class FakeAI:
    def __init__(self, menahan=True, accept=True, ready=True, batas_s=10.0):
        self.menahan, self.accept, self.ready, self.batas_s = menahan, accept, ready, batas_s
        self.ambang, self.tenang_s = 0.8, 20.0
        self.diajukan, self._hasil = [], []

    def siap_menerima(self):
        return self.ready

    def ajukan(self, key, kamera, t):
        self.diajukan.append((key, t))
        return self.accept

    def selesai(self):
        out, self._hasil = self._hasil, []
        return out

    def jawab(self, key, kejadian, keyakinan=0.95):
        self._hasil.append(Hasil(key, Jawaban(kejadian, keyakinan, "alasan"), "model-uji"))


def build(script, ai, riwayat=None):
    return Engine(Config(), None, FakePose(script), riwayat=riwayat or AIRiwayat(), ai=ai)


def step(e, t):
    e.pose.t = t
    return e.step(t, BLACK)


def run_until_submitted(e, ai, limit=12.0):
    snap = None
    for t in ticks(0.0, limit):
        snap = step(e, t)
        if ai.diajukan:
            return t, snap
    raise AssertionError("tidak ada kejadian kekerasan")


def test_annotation_mode_sounds_immediately_and_only_records_the_opinion():
    ai, r = FakeAI(menahan=False), AIRiwayat()
    e = build(repeated_punch, ai, r)
    t, snap = run_until_submitted(e, ai)
    assert snap.alarm_seq == 1 and e.alarm.active is not None                  # berbunyi seketika
    key = ai.diajukan[0][0]
    ai.jawab(key, "bukan", 0.99)                                               # AI tidak setuju: tidak meredam apa pun
    step(e, t + 0.1)
    assert e.alarm.active is not None and r.ai["r1"]["kejadian"] == "bukan" and r.ai["r1"]["diredam"] is False


def test_redam_mode_holds_the_alarm_then_suppresses_only_when_ai_is_confident_it_is_not_violence():
    ai, r = FakeAI(), AIRiwayat()
    e = build(repeated_punch, ai, r)
    t, snap = run_until_submitted(e, ai)
    assert snap.alarm_seq == 0 and e.alarm.active is None and snap.bar != "kekerasan"      # ditahan, belum berbunyi
    assert len(r.events) == 1 and r.events[0][1] == "kekerasan"                              # tetap tercatat di Riwayat
    ai.jawab(ai.diajukan[0][0], "bukan", 0.95)
    snap = step(e, t + 0.1)
    assert snap.alarm_seq == 0 and e.alarm.active is None                                    # diredam
    assert r.ai["r1"]["diredam"] is True and r.ai["r1"]["model"] == "model-uji"
    calls = len(ai.diajukan)
    for tt in ticks(t + 0.2, 6.0):                                                           # masa tenang: tidak memanggil lagi
        step(e, tt)
    assert len(ai.diajukan) == calls and e.alarm.active is None


def test_redam_mode_sounds_when_ai_confirms_is_unsure_or_not_confident_enough():
    for kejadian, keyakinan in (("kekerasan", 0.99), ("tidak_yakin", 0.9), ("galat", 0.0), ("bukan", 0.5)):
        ai = FakeAI()
        e = build(repeated_punch, ai)
        t, _ = run_until_submitted(e, ai)
        ai.jawab(ai.diajukan[0][0], kejadian, keyakinan)
        snap = step(e, t + 0.1)
        assert snap.alarm_seq == 1 and e.alarm.active is not None, (kejadian, keyakinan)    # bila ragu, bunyikan


def test_redam_mode_sounds_at_the_deadline_when_the_ai_never_answers():
    ai = FakeAI(batas_s=10.0)
    e = build(repeated_punch, ai)
    t, snap = run_until_submitted(e, ai)
    assert snap.alarm_seq == 0
    assert step(e, t + 9.0).alarm_seq == 0
    late = step(e, t + 10.1)
    assert late.alarm_seq == 1 and e.alarm.active is not None
    ai.jawab(ai.diajukan[0][0], "bukan", 0.99)                                 # jawaban terlambat tidak meredam lagi
    step(e, t + 11.0)
    assert e.alarm.active is not None and e.snapshot().alarm_seq == 1


def test_redam_mode_does_not_hold_when_the_ai_cannot_or_will_not_answer():
    for kw in ({"ready": False}, {"accept": False}):
        ai = FakeAI(**kw)
        e = build(repeated_punch, ai)
        snap = None
        for t in ticks(0.0, 12.0):
            snap = step(e, t)
            if snap.alarm_seq:
                break
        assert snap.alarm_seq == 1 and e.alarm.active is not None, kw


def test_falls_are_never_held_or_sent_to_the_ai():
    ai = FakeAI()
    e = build(fall_script, ai)
    snap = None
    for t in ticks(0.0, 8.0):
        snap = step(e, t)
    assert snap.alarm_seq == 1 and ai.diajukan == []


def test_camera_loss_releases_everything_that_is_held():
    ai = FakeAI()
    e = build(repeated_punch, ai)
    t, snap = run_until_submitted(e, ai)
    assert snap.alarm_seq == 0
    lost = e.step(t + 0.1, None)                                               # kamera terputus
    assert lost.alarm_seq == 1 and e.alarm.active is not None


def test_a_broken_ai_never_stops_the_alarm():
    class Broken(FakeAI):
        def ajukan(self, *a):
            raise RuntimeError("rusak")

        def selesai(self):
            raise RuntimeError("rusak")

    e = build(repeated_punch, Broken())
    snap = None
    for t in ticks(0.0, 12.0):
        snap = step(e, t)
        if snap.alarm_seq:
            break
    assert snap.alarm_seq == 1 and e.alarm.active is not None

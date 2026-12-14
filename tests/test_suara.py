import threading
import time

import numpy as np

from sahabat.alarm import Event
from sahabat.config import Config
from sahabat.engine import Engine
from sahabat.listener import Listener
from sahabat.suara import JENDELA_S, Penganalisis, ValidatorSuara

from .test_engine import FakePose, FakeRiwayat, run
from .test_fall import fall_script
from .test_listener import FakeMic, FakeRecognizer

RATE = 16000
RNG = np.random.default_rng(7)


def floor_noise(sec, amp=20.0):
    return RNG.normal(0, amp, int(RATE * sec)).astype(np.int16)


def tone_mix(sec, freqs, amp):
    t = np.arange(int(RATE * sec)) / RATE
    return sum(amp * np.sin(2 * np.pi * f * t) for f in freqs).astype(np.int16)


def scream(sec=0.8):
    return tone_mix(sec, (1500, 2200, 3000), 5000)


def impact():
    return RNG.normal(0, 12000, int(RATE * 0.06)).astype(np.int16)


def kinds(audio, t_end=100.0):
    return [k for k, _ in Penganalisis().feed(audio, t_end)]


def test_scream_over_quiet_room_is_detected_once_and_is_not_an_impact():
    audio = np.concatenate([floor_noise(2.0), scream(), floor_noise(1.0)])
    assert kinds(audio) == ["teriak"]


def test_short_sharp_impact_is_detected_as_impact_only():
    audio = np.concatenate([floor_noise(2.0), impact(), floor_noise(1.0)])
    assert kinds(audio) == ["benturan"]


def test_steady_loud_noise_low_rumble_and_quiet_talk_raise_nothing():
    fan = RNG.normal(0, 800, int(RATE * 5)).astype(np.int16)              # kipas keras sejak awal
    rumble = np.concatenate([floor_noise(2.0), tone_mix(2.0, (120,), 8000)])    # keras tetapi rendah
    talk = np.concatenate([floor_noise(2.0), tone_mix(1.5, (800, 1600), 300), floor_noise(1.0)])
    assert kinds(fan) == [] and kinds(rumble) == [] and kinds(talk) == []


def test_nothing_is_decided_during_warm_up_and_digital_silence_is_safe():
    assert kinds(np.concatenate([scream(0.8)])) == []
    assert kinds(np.zeros(RATE * 3, dtype=np.int16)) == []


def test_chunking_does_not_change_the_result_and_timestamps_are_ordered():
    audio = np.concatenate([floor_noise(2.0), scream(), floor_noise(1.0)])
    whole = Penganalisis().feed(audio, 50.0)
    chunked, a, t = [], Penganalisis(), 0
    for i in range(0, len(audio), 1600):
        block = audio[i:i + 1600]
        t += len(block) / RATE
        chunked += a.feed(block, t)
    assert [k for k, _ in chunked] == [k for k, _ in whole] == ["teriak"]


def event(kind, t, source="aturan"):
    return Event(kind, t, (1,), "full", source)


def heard(v, audio, t):
    v.terima_blok(audio, t=t)


def test_fall_needs_an_impact_and_violence_accepts_either_within_the_window():
    v = ValidatorSuara()
    heard(v, np.concatenate([floor_noise(2.0), scream()]), 10.0)           # teriak sekitar t=10
    assert v.padukan(11.0, [event("violence", 11.0)])[0].source == "aturan+suara"
    assert v.padukan(11.0, [event("fall", 11.0)])[0].source == "aturan"       # teriak bukan benturan
    assert v.padukan(10.0 + JENDELA_S + 5, [event("violence", 30.0)])[0].source == "aturan"
    w = ValidatorSuara()
    heard(w, np.concatenate([floor_noise(2.0), impact(), floor_noise(1.0)]), 10.0)
    (e,) = w.padukan(10.5, [event("fall", 10.5)])
    assert e.source == "aturan+suara" and w.padukan(10.5, [e])[0].source == "aturan+suara"


def test_env_switch(monkeypatch):
    assert ValidatorSuara.dari_env({}) is None and ValidatorSuara.dari_env({"SAHABAT_SUARA": "0"}) is None
    assert ValidatorSuara.dari_env({"SAHABAT_SUARA": "1"}) is not None


def test_engine_tags_camera_event_that_sound_confirms_and_combines_with_ruview():
    v = ValidatorSuara()
    heard(v, np.concatenate([floor_noise(2.0), impact(), floor_noise(1.0)]), 3.0)
    r = FakeRiwayat()
    s = run(Engine(Config(), None, FakePose(fall_script), riwayat=r, suara=v), seconds=12.0)
    assert s.alarm_seq == 1 and [e[4] for e in r.events] == ["aturan+suara"]


def test_broken_sound_validator_does_not_stop_the_camera_alarm():
    class Broken:
        def padukan(self, t, events):
            raise RuntimeError("rusak")

    r = FakeRiwayat()
    s = run(Engine(Config(), None, FakePose(fall_script), riwayat=r, suara=Broken()), seconds=8.0)
    assert s.alarm_seq == 1 and [e[4] for e in r.events] == ["aturan"]


def test_listener_keeps_mic_open_for_taps_without_running_speech_recognition(tmp_path):
    words = tmp_path / "kata.txt"
    words.write_text("anjir\n", encoding="utf-8")
    rec, got, mics = FakeRecognizer(), [], []

    def open_mic(device):
        mics.append(FakeMic(loop=True))
        return mics[-1]

    listener = Listener(Config(words_enabled=False), words, lambda: rec, open_mic, retry_s=0.05)
    listener.tambah_penyadap(lambda block: (_ for _ in ()).throw(RuntimeError("rusak")))   # penyadap rusak
    listener.tambah_penyadap(lambda block: got.append(len(block)))
    listener.start()
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline and len(got) < 5:
        time.sleep(0.01)
    state = listener.snapshot()
    listener.stop()
    assert len(got) >= 5 and set(got) == {1600}
    assert rec.calls == 0 and state.status == "mati"      # kata kasar tetap mati; hanya penyadap yang mendengar
    assert mics and mics[0].closed


def test_status_reports_current_level_and_last_marker_for_the_screen():
    clock = [50.0]
    v = ValidatorSuara(clock=lambda: clock[0])
    assert v.status()["terakhir"] is None
    v.terima_blok(np.concatenate([floor_noise(2.0), scream(), floor_noise(0.3)]), t=48.0)
    st = v.status()
    assert st["terakhir"] == "teriak" and st["umur_s"] > 0 and st["level_db"] < -30

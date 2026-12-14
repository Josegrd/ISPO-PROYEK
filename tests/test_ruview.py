import json
import threading
import time

import pytest

from sahabat.alarm import Event
from sahabat.config import Config
from sahabat.engine import Engine
from sahabat.ruview import DEBOUNCE_S, JENDELA_S, RuViewValidator, baca_pesan

from .test_engine import BLACK, FakePose, FakeRiwayat, run
from .test_fall import fall_script


def msg(fall, node=1, nested=False):
    body = {"node_id": node, "presence": True, "fall_detected": fall, "n_persons": 1}
    return json.dumps({"type": "sensing_update", "edge_vitals": body} if nested else {"type": "edge_vitals", **body})


def fall_event(t, source="model"):
    return Event("fall", t, (1,), "full", source)


def test_message_parsing_accepts_both_shapes_and_rejects_noise():
    assert baca_pesan(msg(True)) == (1, True)
    assert baca_pesan(msg(False, node=7, nested=True)) == (7, False)
    for bad in ("tidak json", "[1]", json.dumps({"type": "edge_vitals", "node_id": "1", "fall_detected": True}),
                json.dumps({"type": "edge_vitals", "node_id": 1, "fall_detected": 1}),
                json.dumps({"type": "edge_vitals", "node_id": True, "fall_detected": True}),
                json.dumps({"type": "pose"}), None):
        assert baca_pesan(bad) is None


def test_only_rising_edge_counts_and_debounce_applies_per_node():
    v = RuViewValidator()
    assert v.terima(msg(True), t=10.0) is True
    assert v.terima(msg(True), t=10.1) is False                 # masih menyala: bukan tepi naik
    assert v.terima(msg(False), t=10.5) is False
    assert v.terima(msg(True), t=10.5 + 1.0) is False           # di dalam jeda
    assert v.terima(msg(False), t=12.0) is False
    assert v.terima(msg(True, node=2), t=12.5) is True          # node lain tidak ikut jeda
    assert v.terima(msg(True), t=10.0 + DEBOUNCE_S + 0.2) is True    # jeda sudah lewat, tepi naik baru
    v.terima(msg(False), t=16.0)
    assert v.terima(msg(True), t=17.0) is False                      # lagi di dalam jeda


def test_camera_fall_gets_ruview_suffix_only_when_both_agree():
    v = RuViewValidator()
    v.terima(msg(True), t=10.0)
    (e,) = v.padukan(11.5, [fall_event(11.5)])
    assert e.source == "model+ruview"
    assert v.padukan(11.6, [e])[0].source == "model+ruview"     # tidak bertumpuk
    assert v.padukan(40.0, [fall_event(40.0)])[0].source == "model"        # sinyal sudah lama
    violence = Event("violence", 11.5, (1, 2), "full", "model")
    assert v.padukan(11.5, [violence]) == [violence]            # kekerasan tidak disentuh


def test_unmatched_signal_is_reported_once_after_the_window():
    v = RuViewValidator()
    v.terima(msg(True), t=10.0)
    assert v.sendirian(10.0 + JENDELA_S - 0.1) == []
    lone = v.sendirian(10.0 + JENDELA_S)
    assert [s["node"] for s in lone] == [1]
    assert v.sendirian(100.0) == []


def test_signal_matched_by_camera_is_never_reported_alone_in_either_order():
    v = RuViewValidator()
    v.terima(msg(True, node=1), t=10.0)                         # RuView lebih dulu
    v.padukan(12.0, [fall_event(12.0)])
    v2 = RuViewValidator()
    v2.padukan(20.0, [fall_event(20.0)])                        # kamera lebih dulu
    v2.terima(msg(True, node=1), t=22.0)
    assert v.sendirian(100.0) == [] and v2.sendirian(100.0) == []


def test_config_from_env_and_url_check():
    assert RuViewValidator.dari_env({}) is None
    v = RuViewValidator.dari_env({"SAHABAT_RUVIEW_URL": " ws://10.0.0.5:3001/ws/sensing ",
                                  "SAHABAT_RUVIEW_TOKEN": "abc"})
    assert v.url == "ws://10.0.0.5:3001/ws/sensing" and v.token == "abc"
    with pytest.raises(ValueError):
        RuViewValidator("http://10.0.0.5:3001")


def test_engine_tags_camera_fall_that_ruview_confirms():
    v = RuViewValidator()
    v.terima(msg(True), t=3.0)
    r = FakeRiwayat()
    s = run(Engine(Config(), None, FakePose(fall_script), riwayat=r, ruview=v), seconds=12.0)
    assert s.alarm_seq == 1
    assert [e[4] for e in r.events] == ["aturan+ruview"]


def test_engine_records_ruview_only_fall_without_raising_alarm():
    v = RuViewValidator()
    v.terima(msg(True), t=1.0)
    r = FakeRiwayat()
    s = run(Engine(Config(), None, FakePose(lambda t: []), riwayat=r, ruview=v), seconds=10.0)
    assert s.alarm_seq == 0 and s.bar == "aman"
    assert r.events == [(r.events[0][0], "jatuh", "none", (), "ruview")]


def test_validator_failure_does_not_stop_the_camera_alarm():
    class Broken:
        def padukan(self, t, events):
            raise RuntimeError("rusak")

        def sendirian(self, t):
            raise RuntimeError("rusak")

    r = FakeRiwayat()
    s = run(Engine(Config(), None, FakePose(fall_script), riwayat=r, ruview=Broken()), seconds=8.0)
    assert s.alarm_seq == 1 and [e[4] for e in r.events] == ["aturan"]


def test_live_websocket_feeds_the_validator_and_reconnects_after_close():
    from websockets.sync.server import serve

    sent = threading.Event()

    def handler(ws):
        ws.send(json.dumps({"type": "pose"}))
        ws.send(msg(False))
        ws.send(msg(True, node=3))
        sent.set()
        time.sleep(0.3)

    with serve(handler, "127.0.0.1", 0) as server:
        port = server.socket.getsockname()[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        v = RuViewValidator(f"ws://127.0.0.1:{port}/ws/sensing", jendela_s=0.0)
        v.mulai()
        assert sent.wait(5.0)
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and not v._sinyal:
            time.sleep(0.02)
        v.berhenti()
        server.shutdown()
    assert [s["node"] for s in v._sinyal] == [3]
    assert v.terhubung is False


def test_status_reports_connection_and_last_signal_for_the_screen():
    clock = [100.0]
    v = RuViewValidator(clock=lambda: clock[0])
    assert v.status() == {"terhubung": False, "sinyal": 0, "node": None, "umur_s": None}
    v.terhubung = True
    v.terima(msg(True, node=3), t=96.5)
    assert v.status() == {"terhubung": True, "sinyal": 1, "node": 3, "umur_s": 3.5}

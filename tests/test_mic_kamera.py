"""Audio kamera CCTV sebagai mikrofon: PyAV diganti tiruan; tidak ada kamera atau jaringan sungguhan."""
import time
from types import SimpleNamespace

import numpy as np
import pytest

from sahabat import mic as mic_module
from sahabat.kamera import KameraStore
from sahabat.mic_kamera import BLOCK, RATE, KameraMic


class FakeFrame:
    def __init__(self, samples):
        self.samples = samples

    def to_ndarray(self):
        return self.samples.reshape(1, -1)


def fake_av(audio_samples=None, open_error=None, no_audio=False, calls=None):
    """audio_samples: daftar larik int16, satu larik = satu frame hasil resample."""
    frames = [FakeFrame(a) for a in (audio_samples or [])]

    class Packet:
        def __init__(self, frame):
            self.frame = frame

        def decode(self):
            return [self.frame]

    class Container:
        streams = [] if no_audio else [SimpleNamespace(type="audio")]

        def demux(self, stream):
            for f in frames:
                yield Packet(f)

        def close(self):
            pass

    def open_(url, options=None, timeout=None):
        if calls is not None:
            calls.append((url, options))
        if open_error:
            raise OSError(open_error)
        return Container()

    class Resampler:
        def __init__(self, **kw):
            pass

        def resample(self, frame):
            return [frame]

    return SimpleNamespace(open=open_, audio=SimpleNamespace(resampler=SimpleNamespace(AudioResampler=Resampler)))


def read_all(mic, want, tries=20):
    out = []
    for _ in range(tries):
        try:
            block = mic.read()
        except OSError:
            break
        if block is not None:
            out.append(block)
            if len(out) >= want:
                break
    return out


def test_frames_become_100ms_int16_blocks_and_remainder_is_kept():
    audio = [np.arange(BLOCK * 2 + 400, dtype=np.int16), np.arange(BLOCK - 400, dtype=np.int16)]
    mic = KameraMic("rtsp://u:p@10.0.0.9/live", "Kamera A", av_module=fake_av(audio))
    blocks = read_all(mic, 3)
    mic.close()
    assert len(blocks) == 3 and all(b.dtype == np.int16 and len(b) == BLOCK for b in blocks)
    assert mic.name == "Kamera A" and RATE == 16000


def test_rtsp_uses_tcp_and_a_timeout():
    calls = []
    mic = KameraMic("rtsp://h/x", "K", av_module=fake_av([np.zeros(BLOCK, np.int16)], calls=calls))
    mic.close()
    assert calls[0][1]["rtsp_transport"] == "tcp" and "stimeout" in calls[0][1]


def test_camera_without_audio_track_says_so():
    with pytest.raises(OSError, match="tidak punya jalur audio"):
        KameraMic("rtsp://h/x", "K", av_module=fake_av(no_audio=True))


def test_open_error_never_leaks_the_login():
    err = "gagal membuka rtsp://admin:rahasia123@10.0.0.9:554/Streaming/Channels/102"
    with pytest.raises(OSError) as exc:
        KameraMic("rtsp://admin:rahasia123@10.0.0.9/x", "K", av_module=fake_av(open_error=err))
    assert "rahasia123" not in str(exc.value) and "admin" not in str(exc.value)


def test_empty_url_is_refused():
    with pytest.raises(OSError):
        KameraMic("", "K", av_module=fake_av())


def test_read_raises_when_stream_ends():
    mic = KameraMic("rtsp://h/x", "K", av_module=fake_av([np.zeros(BLOCK, np.int16)]))
    assert read_all(mic, 1)
    deadline = time.monotonic() + 3
    with pytest.raises(OSError):
        while time.monotonic() < deadline:       # aliran habis: thread selesai, pembaca harus melapor putus
            mic.read()
    mic.close()


def test_audio_catalog_lists_only_network_cameras(tmp_path):
    store = KameraStore(tmp_path / "kamera.json")
    a = store.save({"nama": "Kelas 7A", "jenis": "alamat", "alamat": "rtsp://u:p@10.0.0.9/live"})
    store.save({"nama": "Capture", "jenis": "perangkat", "perangkat": "camera:usb"})
    assert store.audio_catalog() == [{"id": "kamera:" + a["id"], "name": "Audio kamera: Kelas 7A"}]


def test_open_mic_routes_kamera_spec_to_the_camera(monkeypatch, tmp_path):
    store = KameraStore(tmp_path / "kamera.json")
    item = store.save({"nama": "Kelas 7A", "jenis": "alamat", "alamat": "rtsp://u:p@10.0.0.9/live"})
    seen = {}

    class Fake:
        def __init__(self, url, name, rate):
            seen.update(url=url, name=name, rate=rate)

    monkeypatch.setattr("sahabat.kamera.default_store", lambda: store)
    monkeypatch.setattr("sahabat.mic_kamera.KameraMic", Fake)
    mic_module.open_mic("kamera:" + item["id"])
    assert seen["url"].startswith("rtsp://") and seen["name"] == "Audio kamera: Kelas 7A" and seen["rate"] == 16000


def test_open_mic_reports_a_camera_that_was_deleted(monkeypatch, tmp_path):
    monkeypatch.setattr("sahabat.kamera.default_store", lambda: KameraStore(tmp_path / "kamera.json"))
    with pytest.raises(OSError, match="tidak ada lagi"):
        mic_module.open_mic("kamera:abc123")


def test_device_panel_lists_and_applies_camera_audio(monkeypatch, tmp_path):
    from sahabat import input_control as ic
    from sahabat.config import Config
    from sahabat.source import VideoSource
    from tests.test_server import StubEngine
    monkeypatch.setattr(ic, "list_cameras", lambda: [])
    monkeypatch.setattr(ic, "list_microphones", lambda: [{"id": "mic:usb", "name": "USB mic"}])
    store = KameraStore(tmp_path / "kamera.json")
    cam = store.save({"nama": "Kelas 7A", "jenis": "alamat", "alamat": "rtsp://u:p@10.0.0.9/live"})
    engine = StubEngine()
    engine.cfg, engine.source = Config(), VideoSource(None)

    class Listener:
        microphone, mic_name = None, ""

        def set_microphone(self, value):
            self.microphone = value

        def snapshot(self):
            return SimpleNamespace(status="mati", label="Kata kasar: MATI", notice="", notice_seq=0)

    listener = Listener()
    control = ic.InputDevices(engine, listener, tmp_path / "settings.json", kamera=store)
    ids = [m["id"] for m in control.scan()["microphones"]]
    assert ids == ["mic:usb", "kamera:" + cam["id"]]                      # USB (A) dan audio kamera (B) berdampingan
    control.apply({"microphone": "kamera:" + cam["id"]})
    assert listener.microphone == "kamera:" + cam["id"]
    with pytest.raises(ValueError):
        control.apply({"microphone": "kamera:tidakada"})

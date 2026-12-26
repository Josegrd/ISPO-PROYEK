import json
from types import SimpleNamespace

import cv2
import pytest

from sahabat import devices


def cam(index, name, path, backend):
    return SimpleNamespace(index=index, name=name, path=path, backend=backend)


def test_camera_catalog_merges_backends_and_keeps_external_beyond_index_three(monkeypatch):
    rows = {cv2.CAP_DSHOW: [cam(0, "Internal", "usb#a#{one}", cv2.CAP_DSHOW),
                           cam(7, "External", "usb#b#{one}", cv2.CAP_DSHOW)],
            cv2.CAP_MSMF: [cam(2, "External", "USB#B#{two}", cv2.CAP_MSMF)]}
    monkeypatch.setattr(devices, "_enumerate_cameras", lambda backend: rows[backend])
    monkeypatch.setattr(devices, "camera_backends", lambda: (cv2.CAP_DSHOW, cv2.CAP_MSMF))
    found = devices.list_cameras()
    assert [c["name"] for c in found] == ["Internal", "External"]
    assert found[1]["routes"] == [(7, cv2.CAP_DSHOW), (2, cv2.CAP_MSMF)]
    assert devices.camera_routes(found[1]["id"]) == found[1]["routes"]
    rows[cv2.CAP_DSHOW][1].index = 5
    assert devices.camera_routes(found[1]["id"])[0] == (5, cv2.CAP_DSHOW)
    assert devices.camera_routes("camera:usb#missing") == []


def test_automatic_choice_tries_physical_cameras_before_virtual_ones(monkeypatch):
    avf = cv2.CAP_AVFOUNDATION
    rows = {avf: [cam(0, "Iriun Camera", "id-iriun", avf), cam(1, "FaceTime HD Camera", "id-facetime", avf), cam(2, "OBS Virtual Camera", "id-obs", avf),
                  cam(3, "USB Webcam", "id-usb", avf)]}
    monkeypatch.setattr(devices, "_enumerate_cameras", lambda backend: rows[backend])
    monkeypatch.setattr(devices, "camera_backends", lambda: (avf,))
    assert [i for i, _ in devices.camera_routes(None)] == [1, 3, 0, 2]          # fisik dulu (urutan asli), virtual sebagai cadangan
    assert devices.camera_routes("camera:id-iriun") == [(0, avf)]                # pilihan eksplisit tetap dihormati
    assert [c["name"] for c in devices.list_cameras()][0] == "Iriun Camera"      # daftar di panel Perangkat tidak berubah urutan
    rows[avf] = [cam(0, "Iriun Camera", "id-iriun", avf)]
    assert devices.camera_routes(None) == [(0, avf)]                              # hanya kamera virtual: tetap dipakai, bukan tidak ada kamera


@pytest.mark.parametrize("platform, backends", [("win32", (cv2.CAP_DSHOW, cv2.CAP_MSMF)),
                                                  ("darwin", (cv2.CAP_AVFOUNDATION,)),
                                                  ("linux", (cv2.CAP_V4L2,))])
def test_camera_backends_follow_platform(monkeypatch, platform, backends):
    monkeypatch.setattr(devices.sys, "platform", platform)
    assert devices.camera_backends() == backends
    assert devices.camera_routes(3) == [(3, b) for b in backends]
    assert devices.camera_routes(1205) == [(5, cv2.CAP_AVFOUNDATION)]


def test_microphone_catalog_excludes_outputs_and_system_aliases():
    rows = [{"name": "Microsoft Sound Mapper - Input", "hostapi": 0, "max_input_channels": 2},
            {"name": "Internal", "hostapi": 0, "max_input_channels": 2},
            {"name": "USB mic", "hostapi": 0, "max_input_channels": 1},
            {"name": "Speaker", "hostapi": 0, "max_input_channels": 0},
            {"name": "USB mic", "hostapi": 1, "max_input_channels": 2}]
    apis = [{"name": "MME"}, {"name": "Windows WASAPI"}]
    found = devices.microphone_catalog(rows, apis)
    assert [d["name"] for d in found] == ["Internal", "USB mic"]
    sd = SimpleNamespace(query_devices=lambda: rows, query_hostapis=lambda: apis)
    assert devices.resolve_microphone(sd, found[1]["id"]) == 2
    rows[1], rows[2] = rows[2], rows[1]
    assert devices.resolve_microphone(sd, found[1]["id"]) == 1
    rows.pop(1)
    with pytest.raises(OSError, match="tidak terhubung"):
        devices.resolve_microphone(sd, found[1]["id"])


def test_microphone_scan_uses_isolated_process_with_timeout(monkeypatch):
    seen = {}
    def run(args, **kw):
        seen.update(kw)
        assert args[-2:] == ["sahabat.devices", "--microphones"]
        return SimpleNamespace(stdout=json.dumps([{"id": "mic:usb", "name": "USB"}]))
    monkeypatch.setattr(devices.subprocess, "run", run)
    assert devices.list_microphones()[0]["name"] == "USB"
    assert seen["timeout"] <= 10 and seen["check"]


def test_video_catalog_lists_only_video_files_in_the_folder(tmp_path):
    from sahabat.devices import list_videos
    (tmp_path / "B.MP4").write_bytes(b"")
    (tmp_path / "a.avi").write_bytes(b"")
    (tmp_path / "foto.jpg").write_bytes(b"")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "c.mp4").write_bytes(b"")
    assert [v["id"] for v in list_videos(tmp_path)] == ["video:a.avi", "video:B.MP4"]
    assert list_videos(tmp_path / "tidak-ada") == []

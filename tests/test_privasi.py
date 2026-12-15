"""Telemetri pihak ketiga dimatikan: folder rumah diarahkan ke folder sementara, pustaka Ultralytics diganti tiruan."""
import os
import sys
import types
from pathlib import Path

import pytest

from sahabat import privasi

pytestmark = pytest.mark.skipif(os.name == "nt", reason="lokasi berkas persetujuan berbeda di Windows")


@pytest.fixture
def rumah(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    return tmp_path


def berkas(rumah):
    return rumah / "intel" / "openvino_telemetry"


def test_openvino_telemetry_is_declined_when_there_is_no_consent_file(rumah):
    pytest.importorskip("openvino_telemetry")
    assert not berkas(rumah).exists()
    assert privasi._openvino() is True
    assert berkas(rumah).read_text().strip() == "0"


def test_an_existing_opt_in_is_switched_off_and_the_call_is_idempotent(rumah):
    pytest.importorskip("openvino_telemetry")
    berkas(rumah).parent.mkdir(parents=True)
    berkas(rumah).write_text("1")
    assert privasi._openvino() is True and berkas(rumah).read_text().strip() == "0"
    assert privasi._openvino() is True and berkas(rumah).read_text().strip() == "0"


def test_the_clients_own_id_file_is_not_deleted(rumah):
    pytest.importorskip("openvino_telemetry")
    cid = rumah / "intel" / "openvino_ga_cid"
    cid.parent.mkdir(parents=True)
    cid.write_text("id-milik-pengguna")
    privasi._openvino()
    assert cid.read_text() == "id-milik-pengguna"


class Pengaturan(dict):
    def update(self, **kw):
        super().update(kw)


def pasang_ultralytics(monkeypatch, settings):
    paket = types.ModuleType("ultralytics")
    utils = types.ModuleType("ultralytics.utils")
    utils.SETTINGS = settings
    monkeypatch.setitem(sys.modules, "ultralytics", paket)
    monkeypatch.setitem(sys.modules, "ultralytics.utils", utils)


def test_ultralytics_sync_is_turned_off(monkeypatch):
    settings = Pengaturan(sync=True, uuid="x")
    pasang_ultralytics(monkeypatch, settings)
    assert privasi._ultralytics() is True and settings["sync"] is False and settings["uuid"] == "x"


def test_ultralytics_already_off_stays_off(monkeypatch):
    settings = Pengaturan(sync=False)
    pasang_ultralytics(monkeypatch, settings)
    assert privasi._ultralytics() is True and settings["sync"] is False


def test_a_failing_update_is_reported_not_raised(monkeypatch):
    class Rusak(dict):
        def update(self, **kw):
            raise OSError("tidak bisa menulis")

    pasang_ultralytics(monkeypatch, Rusak(sync=True))
    assert privasi._ultralytics() is False


def test_missing_libraries_are_not_an_error(monkeypatch):
    monkeypatch.setitem(sys.modules, "ultralytics.utils", None)
    monkeypatch.setitem(sys.modules, "openvino_telemetry.utils.opt_in_checker", None)
    assert privasi._ultralytics() is True and privasi._openvino() is True


def test_public_entry_returns_both_results_and_sets_the_config_dir(rumah, monkeypatch):
    monkeypatch.delenv("YOLO_CONFIG_DIR", raising=False)
    pasang_ultralytics(monkeypatch, Pengaturan(sync=True))
    hasil = privasi.matikan_telemetri()
    assert set(hasil) == {"openvino", "ultralytics"} and hasil["ultralytics"] is True
    assert os.environ["YOLO_CONFIG_DIR"].endswith("ultralytics")
    monkeypatch.delenv("YOLO_CONFIG_DIR", raising=False)

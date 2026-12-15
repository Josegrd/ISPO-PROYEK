"""Endpoint /api/model: daftar versi, pasang, dan kembali. Folder model dan Riwayat diarahkan ke folder sementara."""
import pytest
from fastapi.testclient import TestClient

from sahabat import paket_model as pm
from sahabat import server
from sahabat.server import _local_only, create_app
from tests.test_server import StubEngine

OK = lambda nama, path: True          # noqa: E731


@pytest.fixture
def client(tmp_path, monkeypatch):
    models = tmp_path / "models"
    models.mkdir()
    monkeypatch.setattr(server, "MODELS_DIR", models)
    monkeypatch.setattr(server, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(pm, "cek_muat", OK)                  # berkas tiruan; pemeriksa asli diuji di test_paket_model
    with TestClient(create_app(StubEngine())) as c:
        yield c, models, tmp_path


def buat(models, tmp_path, tag):
    src = tmp_path / ("src-" + tag)
    src.mkdir()
    (src / "fall_model.joblib").write_bytes(b"fall-" + tag.encode())
    (src / "violence_model.joblib").write_bytes(b"viol-" + tag.encode())
    return pm.buat_versi(models, {n: src / n for n in ("fall_model.joblib", "violence_model.joblib")}, catatan=tag)


def test_panel_lists_versions_and_has_a_calibration_section(client):
    c, models, tmp = client
    empty = c.get("/api/model").json()
    assert empty["ok"] and empty["versi"] == [] and empty["kalibrasi"]["semua"]["usulan"] is None
    assert empty["ambang_sekarang"] == 0.8
    buat(models, tmp, "a")
    assert [v["catatan"] for v in c.get("/api/model").json()["versi"]] == ["a"]


def test_install_requires_explicit_consent_and_then_changes_the_model_files(client):
    c, models, tmp = client
    v = buat(models, tmp, "baru")
    assert c.post("/api/model/pasang", json={"versi": v["versi"]}).status_code == 400
    assert c.post("/api/model/pasang", json={"versi": v["versi"], "setuju": "ya"}).status_code == 400
    assert not (models / "violence_model.joblib").exists()
    ok = c.post("/api/model/pasang", json={"versi": v["versi"], "setuju": True}).json()
    assert ok["ok"] and "dinyalakan ulang" in ok["catatan"]
    assert (models / "violence_model.joblib").read_bytes() == b"viol-baru"
    assert c.get("/api/model").json()["aktif"]["versi"] == v["versi"]


@pytest.mark.parametrize("body", [{"versi": 99}, {"versi": "1"}, {"versi": True}, {"versi": None}, {}])
def test_install_rejects_bad_version_numbers(client, body):
    c, models, tmp = client
    buat(models, tmp, "a")
    r = c.post("/api/model/pasang", json={**body, "setuju": True})
    assert r.status_code == 400 and not r.json()["ok"]


def test_rollback_goes_back_to_the_previously_installed_models(client):
    c, models, tmp = client
    (models / "fall_model.joblib").write_bytes(b"fall-lama")
    (models / "violence_model.joblib").write_bytes(b"viol-lama")
    v = buat(models, tmp, "baru")
    assert c.post("/api/model/kembali", json={"setuju": True}).status_code == 400            # belum ada yang bisa dikembalikan
    c.post("/api/model/pasang", json={"versi": v["versi"], "setuju": True})
    assert c.post("/api/model/kembali", json={}).status_code == 400                           # tanpa persetujuan
    assert c.post("/api/model/kembali", json={"setuju": True}).json()["ok"]
    assert (models / "violence_model.joblib").read_bytes() == b"viol-lama"


def test_changing_models_is_only_allowed_from_the_school_laptop():
    assert _local_only("POST", "/api/model/pasang") and _local_only("POST", "/api/model/kembali")
    assert not _local_only("GET", "/api/model")                      # hanya membaca

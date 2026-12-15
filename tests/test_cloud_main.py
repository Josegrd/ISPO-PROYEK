"""Pintu masuk layanan cloud: pengaturan dari lingkungan, tanpa menjalankan server sungguhan."""
import os
import stat

import pytest
from fastapi.testclient import TestClient

from cloud.__main__ import UNDANGAN_MIN, bangun


def lingkungan(tmp_path, **extra):
    return {"SAHABAT_CLOUD_DB": str(tmp_path / "sub" / "cloud.db"), **extra}


def daftar(c, undangan):
    return c.post("/api/daftar", json={"sekolah": "S", "email": "a@b.id", "sandi": "sandi-panjang-1", "undangan": undangan})


def test_registration_is_closed_when_no_invitation_file_is_set(tmp_path):
    with TestClient(bangun(lingkungan(tmp_path))) as c:
        assert daftar(c, "apa-saja").status_code == 403


def test_invitation_comes_from_the_file_and_must_match(tmp_path):
    f = tmp_path / "undangan.txt"
    f.write_text("kode-undangan-sekolah-123\n")
    with TestClient(bangun(lingkungan(tmp_path, SAHABAT_CLOUD_UNDANGAN_FILE=str(f)))) as c:
        assert daftar(c, "salah").status_code == 403
        assert daftar(c, "kode-undangan-sekolah-123").status_code == 201


def test_short_or_missing_invitation_file_stops_startup(tmp_path):
    f = tmp_path / "pendek.txt"
    f.write_text("a" * (UNDANGAN_MIN - 1))
    with pytest.raises(SystemExit, match="terlalu pendek"):
        bangun(lingkungan(tmp_path, SAHABAT_CLOUD_UNDANGAN_FILE=str(f)))
    with pytest.raises(SystemExit, match="tidak bisa dibaca"):
        bangun(lingkungan(tmp_path, SAHABAT_CLOUD_UNDANGAN_FILE=str(tmp_path / "tidak-ada.txt")))


@pytest.mark.skipif(os.name == "nt", reason="izin berkas POSIX")
def test_new_database_is_private_to_the_owner(tmp_path):
    bangun(lingkungan(tmp_path))
    mode = stat.S_IMODE((tmp_path / "sub" / "cloud.db").stat().st_mode)
    assert mode == 0o600


def test_voice_listener_capacity_has_sane_defaults_and_can_be_configured():
    from cloud.__main__ import kapasitas_suara_dari_env
    k = kapasitas_suara_dari_env({})
    assert (k.maks_total, k.maks_sekolah) == (4, 2)                                  # laptop dan HP satu sekolah boleh bersamaan
    k = kapasitas_suara_dari_env({"SAHABAT_CLOUD_MAKS_SUARA": "6", "SAHABAT_CLOUD_MAKS_SUARA_SEKOLAH": "3"})
    assert (k.maks_total, k.maks_sekolah) == (6, 3)
    k = kapasitas_suara_dari_env({"SAHABAT_CLOUD_MAKS_SUARA": "abc", "SAHABAT_CLOUD_MAKS_SUARA_SEKOLAH": "0"})
    assert (k.maks_total, k.maks_sekolah) == (4, 1)                                  # tidak sah -> bawaan; nol dinaikkan jadi 1

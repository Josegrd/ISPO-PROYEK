"""Versi model dan paket: berkas tiruan dengan pemeriksa tiruan; satu tes memakai model asli bawaan repo."""
import json
import zipfile
from pathlib import Path

import pytest

from sahabat import paket_model as pm
from sahabat.paket_model import PaketError

OK = lambda nama, path: True          # noqa: E731
KUNCI = b"kunci-rahasia-sekolah-1234"
MODELS = Path(__file__).resolve().parent.parent / "models"


def isi(folder: Path, **berkas) -> dict[str, Path]:
    folder.mkdir(parents=True, exist_ok=True)
    out = {}
    for nama, data in berkas.items():
        (folder / nama).write_bytes(data)
        out[nama] = folder / nama
    return out


@pytest.fixture
def md(tmp_path):
    d = tmp_path / "models"
    d.mkdir()
    return d


def dua_model(folder, tag=b"a"):
    return isi(folder, **{"fall_model.joblib": b"fall-" + tag, "violence_model.joblib": b"viol-" + tag})


def test_versions_are_numbered_and_listed(md, tmp_path):
    a = pm.buat_versi(md, dua_model(tmp_path / "s1", b"1"), catatan="awal", skor={"f1": 0.5})
    b = pm.buat_versi(md, dua_model(tmp_path / "s2", b"2"), induk=a["versi"])
    assert (a["versi"], b["versi"]) == (1, 2) and [m["versi"] for m in pm.daftar(md)] == [1, 2]
    assert b["induk"] == 1 and a["skor"] == {"f1": 0.5} and set(a["berkas"]) == {"fall_model.joblib", "violence_model.joblib"}


def test_unknown_file_names_are_refused(md, tmp_path):
    with pytest.raises(PaketError):
        pm.buat_versi(md, isi(tmp_path / "s", **{"evil.joblib": b"x"}))


def test_install_then_rollback_restores_previous_models(md, tmp_path):
    isi(md, **{"fall_model.joblib": b"fall-lama", "violence_model.joblib": b"viol-lama"})
    v = pm.buat_versi(md, dua_model(tmp_path / "s", b"baru"))
    pm.pasang(md, v["versi"], OK)
    assert (md / "violence_model.joblib").read_bytes() == b"viol-baru" and pm.aktif(md)["versi"] == v["versi"]
    pm.kembali(md, OK)                                   # model lama yang terpasang tadi otomatis tersimpan sebagai versi
    assert (md / "violence_model.joblib").read_bytes() == b"viol-lama" and (md / "fall_model.joblib").read_bytes() == b"fall-lama"


def test_failed_check_leaves_installed_models_untouched(md, tmp_path):
    isi(md, **{"fall_model.joblib": b"fall-lama", "violence_model.joblib": b"viol-lama"})
    v = pm.buat_versi(md, dua_model(tmp_path / "s", b"baru"))
    with pytest.raises(PaketError, match="tidak bisa dipakai"):
        pm.pasang(md, v["versi"], lambda n, p: False)
    assert (md / "violence_model.joblib").read_bytes() == b"viol-lama" and pm.aktif(md) == {}


def test_tampered_version_is_refused(md, tmp_path):
    v = pm.buat_versi(md, dua_model(tmp_path / "s"))
    (md / "versi" / str(v["versi"]) / "fall_model.joblib").write_bytes(b"diubah")
    with pytest.raises(PaketError, match="rusak atau berubah"):
        pm.pasang(md, v["versi"], OK)


def test_other_sklearn_minor_version_is_refused(md, tmp_path):
    v = pm.buat_versi(md, dua_model(tmp_path / "s"))
    meta_path = md / "versi" / str(v["versi"]) / "meta.json"
    meta = json.loads(meta_path.read_text())
    meta["pustaka"]["sklearn"] = "0.20.0"
    meta_path.write_text(json.dumps(meta))
    with pytest.raises(PaketError, match="scikit-learn"):
        pm.pasang(md, v["versi"], OK)


def test_profile_models_not_in_the_version_are_removed(md, tmp_path):
    isi(md, **{"fall_model.joblib": b"f", "violence_model.joblib": b"v", "violence_model_dekat.joblib": b"d"})
    v = pm.buat_versi(md, dua_model(tmp_path / "s", b"baru"))
    pm.pasang(md, v["versi"], OK)
    assert not (md / "violence_model_dekat.joblib").exists()          # profil dekat lama tidak tercampur dengan model baru


def test_rollback_without_history_says_so(md):
    with pytest.raises(PaketError, match="Tidak ada versi sebelumnya"):
        pm.kembali(md, OK)


# ---- paket antar komputer ----

def paket(md, tmp_path, kunci=None, tag=b"x"):
    v = pm.buat_versi(md, dua_model(tmp_path / "src", tag), catatan="malam", skor={"tangkap": 0.8})
    return pm.ekspor(md, v["versi"], tmp_path / "paket.zip", kunci)


def test_export_import_roundtrip_gets_a_new_version_and_is_not_installed(md, tmp_path):
    z = paket(md, tmp_path)
    lain = tmp_path / "server-lain"
    lain.mkdir()
    meta = pm.impor(lain, z, cek=OK)
    assert meta["versi"] == 1 and meta["catatan"] == "malam" and meta["skor"] == {"tangkap": 0.8}
    assert meta["asal"]["versi"] == 1 and not (lain / "fall_model.joblib").exists() and pm.aktif(lain) == {}
    pm.pasang(lain, 1, OK)
    assert (lain / "fall_model.joblib").read_bytes() == b"fall-x"


def test_signed_package_requires_the_same_key(md, tmp_path):
    z = paket(md, tmp_path, kunci=KUNCI)
    lain = tmp_path / "lain"
    lain.mkdir()
    pm.impor(lain, z, kunci=KUNCI, cek=OK)
    with pytest.raises(PaketError, match="Tanda tangan"):
        pm.impor(lain, z, kunci=b"kunci-orang-lain-9999", cek=OK)


def test_unsigned_package_is_refused_when_a_key_is_configured(md, tmp_path):
    z = paket(md, tmp_path)                              # dibuat tanpa kunci
    with pytest.raises(PaketError, match="tidak bertanda tangan"):
        pm.impor(tmp_path / "lain", z, kunci=KUNCI, cek=OK)


def salin_zip(sumber: Path, tujuan: Path, ubah=None, tambah=None) -> Path:
    asli = zipfile.ZipFile(sumber)
    with zipfile.ZipFile(tujuan, "w") as z:
        for info in asli.infolist():
            data = asli.read(info.filename)
            z.writestr(info.filename, ubah(info.filename, data) if ubah else data)
        for nama, data in (tambah or {}).items():
            z.writestr(nama, data)
    return tujuan


def test_package_with_unknown_or_path_names_is_refused(md, tmp_path):
    z = salin_zip(paket(md, tmp_path), tmp_path / "x.zip", tambah={"../../evil.py": b"import os"})
    with pytest.raises(PaketError, match="tidak dikenal"):
        pm.impor(tmp_path / "lain", z, cek=OK)


def test_package_with_changed_model_bytes_is_refused_before_loading(md, tmp_path):
    z = salin_zip(paket(md, tmp_path), tmp_path / "diubah.zip",
                  ubah=lambda n, d: b"pickle-jahat" if n == "violence_model.joblib" else d)
    dimuat = []
    with pytest.raises(PaketError, match="tidak cocok dengan hash"):
        pm.impor(tmp_path / "lain", z, cek=lambda n, p: dimuat.append(n) or True)
    assert dimuat == []                                  # tidak ada berkas yang dimuat sebelum hash lolos


def test_corrupt_zip_and_missing_meta_are_refused(md, tmp_path):
    jelek = tmp_path / "jelek.zip"
    jelek.write_bytes(b"bukan zip")
    with pytest.raises(PaketError):
        pm.impor(md, jelek, cek=OK)
    kosong = tmp_path / "tanpa-meta.zip"
    with zipfile.ZipFile(kosong, "w") as z:
        z.writestr("fall_model.joblib", b"x")
    with pytest.raises(PaketError, match="meta.json"):
        pm.impor(md, kosong, cek=OK)


def test_key_file_is_read_and_short_keys_are_refused(tmp_path):
    f = tmp_path / "k.key"
    f.write_bytes(KUNCI + b"\n")
    assert pm.baca_kunci(f) == KUNCI
    f.write_bytes(b"pendek")
    with pytest.raises(PaketError, match="terlalu pendek"):
        pm.baca_kunci(f)
    with pytest.raises(PaketError):
        pm.baca_kunci(tmp_path / "tidak-ada.key")


def test_shipped_models_pass_the_real_loadability_check():
    for nama in ("fall_model.joblib", "violence_model.joblib"):
        assert pm.cek_muat(nama, MODELS / nama), nama
    assert not pm.cek_muat("violence_model.joblib", MODELS / "tidak-ada.joblib")


def test_real_models_roundtrip_through_a_signed_package(tmp_path):
    asal, lain = tmp_path / "asal", tmp_path / "lain"
    asal.mkdir()
    lain.mkdir()
    v = pm.buat_versi(asal, {n: MODELS / n for n in ("fall_model.joblib", "violence_model.joblib")}, catatan="bawaan")
    z = pm.ekspor(asal, v["versi"], tmp_path / "p.zip", KUNCI)
    meta = pm.impor(lain, z, KUNCI)                       # pemeriksa asli: model benar-benar dimuat dan menilai
    pm.pasang(lain, meta["versi"])
    assert pm.aktif(lain)["versi"] == 1 and (lain / "violence_model.joblib").stat().st_size > 0

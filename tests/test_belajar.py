"""Belajar di latar: bahan latih AI -> klip, gerbang, kandidat sebagai versi, folder model di volume, jadwal, dan panel superadmin."""
import gzip
import json
import os
from pathlib import Path

import joblib
import numpy as np
import pytest
from fastapi.testclient import TestClient
from sklearn.ensemble import HistGradientBoostingClassifier

from cloud import belajar as bl
from cloud.app import create_app
from cloud.pemroses import FOLDER_MODEL, Kapasitas, model_kamera, pasang_kamera
from cloud.store import Toko
from sahabat import paket_model as pm
from sahabat.config import Config
from sahabat.pair_features import WINDOW_FEATURE_NAMES
from sahabat.person_features import PERSON_FEATURE_NAMES

from .test_grup import SANDI, UNDANGAN, engine_tiruan, masuk

HARI = 86400.0
SEKARANG = 1_800_000_000.0
BEKAL_ASLI = Path(__file__).resolve().parent.parent / "models" / "bekal" / bl.NAMA_BEKAL


def model_kecil(n_ciri, geser=0.0):
    rng = np.random.default_rng(0)
    X = rng.normal(size=(200, n_ciri)).astype(np.float32)
    y = (X[:, 0] + geser > 0).astype(int)
    return HistGradientBoostingClassifier(max_iter=5).fit(X, y)


def simpan_model(folder: Path, geser=0.0):
    folder.mkdir(parents=True, exist_ok=True)
    joblib.dump(model_kecil(len(WINDOW_FEATURE_NAMES), geser), folder / "violence_model.joblib")
    joblib.dump(model_kecil(len(PERSON_FEATURE_NAMES)), folder / "fall_model.joblib")


def orang(tid, x, y, angkat=0.0):
    """Kerangka berdiri sederhana setinggi ±170 piksel; `angkat` menggeser pergelangan tangan ke samping."""
    kp = np.array([[x, y], [x - 5, y - 4], [x + 5, y - 4], [x - 10, y], [x + 10, y], [x - 25, y + 30], [x + 25, y + 30],
                   [x - 30, y + 60], [x + 30, y + 60], [x - 32 - angkat, y + 85], [x + 32 + angkat, y + 85], [x - 15, y + 95],
                   [x + 15, y + 95], [x - 15, y + 135], [x + 15, y + 135], [x - 15, y + 170], [x + 15, y + 170]], float)
    return {"id": tid, "kp": kp.round(1).tolist(), "conf": [0.9] * 17}


def pose_dua_orang(n=30, gerak=True):
    out = []
    for i in range(n):
        a = 60.0 * ((i % 4) - 1.5) if gerak else 0.0
        out.append({"t": round(-1.5 + i * 0.1, 2), "ukuran": [640, 480], "skor": 0.5,
                    "orang": [orang(1, 280, 100, a), orang(2, 360, 100, -a)]})
    return out


def tulis_latih(folder: Path, baris: list[dict], sekolah=1, tanggal="2027-01-01"):
    path = folder / str(sekolah) / f"{tanggal}.jsonl.gz"
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "at", encoding="utf-8") as f:
        for b in baris:
            f.write(json.dumps(b) + "\n")


def kejadian(i, ai="kekerasan", keyakinan=0.9, waktu=SEKARANG - 10 * HARI, pemicu="alarm_kita", pose=True):
    return {"id": i, "sekolah": 1, "waktu": waktu, "pemicu": pemicu, "ai": ai, "keyakinan": keyakinan,
            "pose": pose_dua_orang() if pose else []}


# ---- bahan latih ----------------------------------------------------------------------------------------------------

def test_only_confident_violence_labels_with_a_skeleton_and_not_from_sound_are_read(tmp_path):
    tulis_latih(tmp_path, [kejadian(1), kejadian(2, ai="bukan"), kejadian(3, ai="jatuh"), kejadian(4, keyakinan=0.6),
                           kejadian(5, ai="tidak_yakin"), kejadian(6, pemicu="suara_kata"), kejadian(7, pose=False),
                           kejadian(8, ai="kerumunan"), kejadian(9, keyakinan=None)])
    with open(tmp_path / "1" / "2027-01-01.jsonl.gz", "ab") as f:
        f.write(b"\x1f\x8b\x08")                                             # ekor berkas yang sedang ditulis: rusak
    tulis_latih(tmp_path, [kejadian(10, ai="bukan")], tanggal="2027-01-02")
    ids = sorted(d["id"] for d in bl.baca_kejadian(tmp_path))
    assert ids in ([1, 2, 3, 10], [10])                                     # berkas rusak boleh terlewat seluruhnya, tidak boleh membuat galat


def test_a_saved_skeleton_sequence_replays_through_the_same_pipeline_as_the_app():
    frames, hw = bl.frames_dari_pose(pose_dua_orang())
    assert hw == (480, 640) and len(frames) == 30 and len(frames[0][1]) == 2
    x1, y1, x2, y2 = frames[0][1][0].box
    assert x1 < 280 < x2 and y1 < 100 < y2
    k = bl.putar("uji", True, frames, hw, Config())
    assert len(k.ticks) == len(k.t) == 30
    assert k.rows, "dua orang berdekatan harus menghasilkan jendela pasangan"
    assert len(k.rows[0][3]) == len(WINDOW_FEATURE_NAMES)
    rows = bl.baris_klip(k, np.arange(len(k.rows), dtype=float))
    assert 0 < len(rows) <= 2 * bl.PUNCAK
    biasa = bl.baris_klip(bl.Klip("b", False, k.t, k.rows, k.ticks), None)
    assert len(biasa) == 2 * len(k.rows)


# ---- gerbang --------------------------------------------------------------------------------------------------------

def m(tp, pos, fp, neg):
    return {"tp": tp, "pos": pos, "fp": fp, "neg": neg}


@pytest.mark.parametrize("baru,uji_baru,lolos", [
    ({"rlvs": m(27, 39, 0, 21)}, m(5, 6, 1, 10), True),                    # alarm keliru sekolah turun, kena tetap
    ({"rlvs": m(27, 39, 0, 21)}, m(6, 6, 2, 10), True),                    # kena naik, keliru tetap
    ({"rlvs": m(26, 39, 0, 21)}, m(6, 6, 0, 10), False),                   # tolok lama turun: ditolak walau sekolah membaik
    ({"rlvs": m(27, 39, 1, 21)}, m(6, 6, 0, 10), False),                   # alarm keliru lama naik
    ({"rlvs": m(27, 39, 0, 21)}, m(5, 6, 2, 10), False),                   # tidak lebih baik
    ({"rlvs": m(27, 39, 0, 21)}, m(6, 6, 3, 10), False),                   # kena naik tapi keliru naik
])
def test_the_gate_never_lets_an_old_benchmark_drop_and_requires_better_agreement_with_ai(baru, uji_baru, lolos):
    ok, alasan = bl.gerbang({"rlvs": m(27, 39, 0, 21)}, baru, m(5, 6, 2, 10), uji_baru)
    assert ok is lolos and (not alasan) is lolos


# ---- latih --------------------------------------------------------------------------------------------------------

def bekal_kecil():
    rng = np.random.default_rng(1)
    X = rng.normal(size=(300, len(WINDOW_FEATURE_NAMES))).astype(np.float32)
    return {"versi": bl.VERSI_BEKAL, "cfg": Config(), "latih": {"X": X, "y": (X[:, 0] > 0).astype(np.int8),
                                                                  "w": np.ones(300, np.float32)},
            "tolok": {"rlvs": [bl.Klip("r", True, [0.0], [], [({}, [], set(), set())])]}}


def test_too_little_data_trains_nothing_and_says_how_much_is_missing(tmp_path):
    tulis_latih(tmp_path, [kejadian(i) for i in range(5)])
    model, hasil = bl.latih(bekal_kecil(), tmp_path, model_kecil(len(WINDOW_FEATURE_NAMES)), SEKARANG, catat=lambda *_: None)
    assert model is None and hasil["status"] == "kurang_data" and "Belum cukup data" in hasil["pesan"]
    assert hasil["data"]["latih"] == 5 and hasil["data"]["uji"] == 0


def test_old_events_train_and_the_last_week_only_judges_school_rows_get_school_weight(tmp_path, monkeypatch):
    lama = [kejadian(i, ai="kekerasan" if i % 3 == 0 else "bukan", waktu=SEKARANG - 9 * HARI) for i in range(40)]
    baru = [kejadian(100 + i, ai="kekerasan" if i % 2 else "bukan", waktu=SEKARANG - 2 * HARI) for i in range(12)]
    tulis_latih(tmp_path, lama + baru)
    dilatih = {}

    def fit_tiruan(X, y, w=None):
        dilatih.update(n=len(y), w=w)
        return model_kecil(len(WINDOW_FEATURE_NAMES), geser=0.5)
    monkeypatch.setattr(bl, "fit", fit_tiruan)
    nilai = iter([m(27, 39, 0, 21), m(27, 39, 0, 21), m(5, 6, 3, 6), m(5, 6, 1, 6)])     # lama, baru, sekolah lama, sekolah baru
    cara = []
    monkeypatch.setattr(bl, "metrik", lambda model, klips, cfg, puncak=False: cara.append(puncak) or next(nilai))
    bekal = bekal_kecil()
    model, hasil = bl.latih(bekal, tmp_path, model_kecil(len(WINDOW_FEATURE_NAMES)), SEKARANG, catat=lambda *_: None)
    assert model is not None and hasil["status"] == "lolos"
    assert cara == [False, False, True, True]                              # tolok lama: alarm penuh; klip sekolah pendek: skor puncak
    assert hasil["data"]["latih"] == 40 and hasil["data"]["uji"] == 12 and hasil["data"]["latih_kekerasan"] == 14
    n_sekolah = hasil["data"]["baris_sekolah"]
    assert n_sekolah > 0 and dilatih["n"] == 300 + n_sekolah
    assert np.all(dilatih["w"][300:] == bl.BOBOT_SEKOLAH) and np.all(dilatih["w"][:300] == 1.0)


# ---- bekal ----------------------------------------------------------------------------------------------------------

def test_a_bundle_is_only_loaded_when_its_checksum_is_the_known_one(tmp_path):
    with pytest.raises(bl.BelajarError, match="belum dipasang"):
        bl.muat_bekal(tmp_path, sha="a" * 64)
    joblib.dump(bekal_kecil(), tmp_path / bl.NAMA_BEKAL)
    with pytest.raises(bl.BelajarError, match="tidak cocok"):
        bl.muat_bekal(tmp_path, sha="a" * 64)
    with pytest.raises(bl.BelajarError, match="tidak cocok"):
        bl.muat_bekal(tmp_path, sha="")                                    # sidik kosong: semua ditolak
    assert bl.muat_bekal(tmp_path, sha=bl.sha256(tmp_path / bl.NAMA_BEKAL))["versi"] == bl.VERSI_BEKAL


def test_the_server_uses_a_copied_bundle_first_and_the_image_bundle_otherwise(tmp_path):
    data, bawaan = tmp_path / "data", tmp_path / "image"
    (data / "bekal").mkdir(parents=True); bawaan.mkdir()
    assert bl.folder_bekal(data, bawaan) == data / "bekal"                   # tidak ada di mana pun: pesan galat menunjuk folder data
    joblib.dump(bekal_kecil(), bawaan / bl.NAMA_BEKAL)
    assert bl.folder_bekal(data, bawaan) == bawaan                          # tanpa salinan: bekal bawaan image
    joblib.dump(bekal_kecil(), data / "bekal" / bl.NAMA_BEKAL)
    assert bl.folder_bekal(data, bawaan) == data / "bekal"                  # salinan pemilik server menang


def test_the_real_bundle_is_in_the_repository_and_matches_the_pinned_checksum():
    assert BEKAL_ASLI.is_file(), "models/bekal harus ikut repo supaya image Docker membawanya"
    assert bl.sha256(BEKAL_ASLI) == bl.SHA_BEKAL


@pytest.mark.skipif(not BEKAL_ASLI.is_file(), reason="bekal asli dibuat di laptop (latih.bekal), belum diunduh")
def test_the_real_bundle_reproduces_the_installed_model_numbers_on_rlvs():
    bekal = bl.muat_bekal(BEKAL_ASLI.parent)
    model = joblib.load(Path(__file__).resolve().parent.parent / "models" / "violence_model.joblib")
    assert bl.metrik(model, bekal["tolok"]["rlvs"], bekal["cfg"]) == bekal["acuan"]["rlvs"] == m(27, 39, 0, 21)


def test_short_school_clips_are_judged_by_the_peak_score_against_the_app_threshold():
    k = bl.Klip("x", True, [0.0, 0.1], [(0, 1, 2, np.full(len(WINDOW_FEATURE_NAMES), 3.0, np.float32),
                                         np.full(len(WINDOW_FEATURE_NAMES), 3.0, np.float32))], [({}, [], set(), set())] * 2)

    class Yakin:
        def __init__(self, p):
            self.p = p

        def predict_proba(self, X):
            return np.tile([1 - self.p, self.p], (len(X), 1))
    cfg = Config()
    assert bl.metrik(Yakin(0.95), [k], cfg, puncak=True)["tp"] == 1
    assert bl.metrik(Yakin(cfg.violence_threshold - 0.05), [k], cfg, puncak=True)["tp"] == 0


# ---- folder model, kandidat, pemasangan -----------------------------------------------------------------------------

def test_the_volume_folder_is_seeded_from_the_image_and_a_new_image_model_replaces_only_a_non_learned_one(tmp_path):
    image, volume = tmp_path / "image", tmp_path / "data" / "model"
    simpan_model(image)
    bl.siapkan_folder_model(volume, image)
    assert (volume / "violence_model.joblib").read_bytes() == (image / "violence_model.joblib").read_bytes()
    simpan_model(image, geser=1.0)                                          # deploy ulang membawa model bawaan baru
    bl.siapkan_folder_model(volume, image)
    assert (volume / "violence_model.joblib").read_bytes() == (image / "violence_model.joblib").read_bytes()
    assert (volume / "fall_model.joblib").is_file()
    kandidat = bl.simpan_kandidat(volume, model_kecil(len(WINDOW_FEATURE_NAMES), 2.0),
                                  {"status": "lolos", "data": {}, "pesan": "lolos"})
    pm.pasang(volume, kandidat["versi"])
    terpasang = (volume / "violence_model.joblib").read_bytes()
    simpan_model(image, geser=-1.0)
    bl.siapkan_folder_model(volume, image)
    assert (volume / "violence_model.joblib").read_bytes() == terpasang     # model hasil belajar tidak ditimpa deploy


def test_a_candidate_keeps_the_other_model_files_and_records_the_gate(tmp_path):
    folder = tmp_path / "model"
    simpan_model(folder)
    meta = bl.simpan_kandidat(folder, model_kecil(len(WINDOW_FEATURE_NAMES), 1.0),
                              {"status": "tidak_lolos", "data": {"latih": 40}, "alasan": ["rlvs turun"], "pesan": "x"})
    assert set(meta["berkas"]) == {"violence_model.joblib", "fall_model.joblib"}
    assert meta["skor"]["lolos"] is False and meta["skor"]["alasan"] == ["rlvs turun"] and meta["asal"]["sumber"] == "belajar"
    assert not (folder / ".kunci").exists()


def test_jalankan_without_a_bundle_writes_a_clear_status(tmp_path, monkeypatch):
    monkeypatch.setattr(bl, "BEKAL_BAWAAN", tmp_path / "image-tanpa-bekal")
    simpan_model(tmp_path / "model")
    hasil = bl.jalankan(tmp_path, tmp_path / "model", SEKARANG, catat=lambda *_: None)
    assert hasil["status"] == "galat" and "Bekal latih belum dipasang" in hasil["pesan"]
    assert bl.baca_status(tmp_path / "model")["status"] == "galat"


def test_the_schedule_is_two_oclock_jakarta_and_only_one_training_runs_at_a_time(tmp_path):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    t = bl.jadwal_berikutnya(datetime(2027, 1, 5, 1, 30, tzinfo=ZoneInfo("Asia/Jakarta")).timestamp())
    assert datetime.fromtimestamp(t, ZoneInfo("Asia/Jakarta")) == datetime(2027, 1, 5, 2, 0, tzinfo=ZoneInfo("Asia/Jakarta"))
    t = bl.jadwal_berikutnya(datetime(2027, 1, 5, 2, 0, tzinfo=ZoneInfo("Asia/Jakarta")).timestamp())
    assert datetime.fromtimestamp(t, ZoneInfo("Asia/Jakarta")).day == 6
    jalan = []
    j = bl.PenjadwalBelajar(tmp_path, tmp_path / "model", jalankan=lambda d, f: jalan.append((d, f)) or (j.sekali() is False))
    assert j.sekali() is True and len(jalan) == 1 and not j.berjalan


def test_camera_models_come_from_the_volume_folder_when_it_is_set(tmp_path):
    simpan_model(tmp_path)
    try:
        FOLDER_MODEL[0] = tmp_path
        assert model_kamera("dada").violence == tmp_path / "violence_model.joblib"
    finally:
        FOLDER_MODEL[0] = None
    assert model_kamera("dada").violence != tmp_path / "violence_model.joblib"


# ---- panel superadmin -----------------------------------------------------------------------------------------------

@pytest.fixture
def panel(tmp_path, monkeypatch):
    monkeypatch.setattr(bl, "BEKAL_BAWAAN", tmp_path / "image-tanpa-bekal")       # panel diuji seperti server tanpa bekal
    toko = Toko(tmp_path / "cloud.db")
    app = create_app(toko, kode_daftar=UNDANGAN)
    pasang_kamera(app, toko, tmp_path, buat_engine=engine_tiruan, kapasitas=Kapasitas(6, 3))
    folder = tmp_path / "model"
    simpan_model(folder)
    app.state.folder_model = folder
    app.state.belajar = bl.PenjadwalBelajar(tmp_path, folder, jalankan=lambda d, f: None)
    ganti = []
    app.state.ganti_model_semua = lambda: ganti.append(1) or 2
    with TestClient(app) as c:
        for email, nama in (("super@b.id", "Pusat"), ("a@b.id", "SMP A")):
            c.post("/api/daftar", json={"sekolah": nama, "email": email, "sandi": SANDI, "undangan": UNDANGAN})
        toko.jadikan_superadmin("super@b.id")
        c.cookies.clear()
        yield c, folder, ganti
    toko.tutup()


def test_only_the_superadmin_sees_training_and_a_failed_candidate_cannot_be_installed(panel):
    c, folder, ganti = panel
    biasa, _ = masuk(c, "a@b.id")
    assert c.get("/api/super/belajar", headers=biasa).status_code == 403
    assert c.post("/api/super/belajar/latih", headers=biasa, json={}).status_code == 403
    sup, _ = masuk(c, "super@b.id")
    gagal = bl.simpan_kandidat(folder, model_kecil(len(WINDOW_FEATURE_NAMES), 1.0),
                               {"status": "tidak_lolos", "data": {}, "alasan": ["rlvs turun"], "pesan": "x"})
    lolos = bl.simpan_kandidat(folder, model_kecil(len(WINDOW_FEATURE_NAMES), 2.0), {"status": "lolos", "data": {}, "pesan": "ok"})
    d = c.get("/api/super/belajar", headers=sup).json()
    assert d["tersedia"] and d["bekal"] is False and [v["versi"] for v in d["versi"]] == [lolos["versi"], gagal["versi"]]
    r = c.post("/api/super/belajar/pasang", headers=sup, json={"versi": gagal["versi"]})
    assert r.status_code == 400 and "tidak lolos" in r.json()["error"] and not ganti
    sebelum = (folder / "violence_model.joblib").read_bytes()
    r = c.post("/api/super/belajar/pasang", headers=sup, json={"versi": lolos["versi"]}).json()
    assert r["ok"] and r["versi"] == lolos["versi"] and r["kamera"] == 2 and ganti == [1]
    assert (folder / "violence_model.joblib").read_bytes() != sebelum
    assert c.get("/api/super/belajar", headers=sup).json()["aktif"]["versi"] == lolos["versi"]
    r = c.post("/api/super/belajar/kembali", headers=sup, json={}).json()
    assert r["ok"] and (folder / "violence_model.joblib").read_bytes() == sebelum and ganti == [1, 1]
    assert c.post("/api/super/belajar/latih", headers=sup, json={}).json()["ok"]


def test_the_training_panel_says_it_is_unavailable_without_the_camera_processor(tmp_path):
    toko = Toko(tmp_path / "cloud.db")
    app = create_app(toko, kode_daftar=UNDANGAN)
    with TestClient(app) as c:
        c.post("/api/daftar", json={"sekolah": "Pusat", "email": "super@b.id", "sandi": SANDI, "undangan": UNDANGAN})
        toko.jadikan_superadmin("super@b.id")
        c.cookies.clear()
        sup, _ = masuk(c, "super@b.id")
        assert c.get("/api/super/belajar", headers=sup).json() == {"ok": True, "tersedia": False}
        assert c.post("/api/super/belajar/pasang", headers=sup, json={"versi": 1}).status_code == 404
    toko.tutup()

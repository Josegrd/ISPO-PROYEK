"""Layanan HTTP cloud: pendaftaran dengan undangan, masuk, pairing, kejadian, pencabutan, dan pengaman."""
import pytest
from fastapi.testclient import TestClient

from cloud.app import MAKS_ISI_BYTE, Pembatas, create_app
from cloud.store import Toko

UNDANGAN = "undangan-rahasia-sekolah"
SANDI = "sandi-panjang-1"


@pytest.fixture
def toko(tmp_path):
    t = Toko(tmp_path / "cloud.db")
    yield t
    t.tutup()


@pytest.fixture
def klien(toko):
    with TestClient(create_app(toko, kode_daftar=UNDANGAN)) as c:
        yield c


def daftar(c, email="guru@a.id", sekolah="SMP 29", undangan=UNDANGAN, sandi=SANDI):
    return c.post("/api/daftar", json={"sekolah": sekolah, "email": email, "sandi": sandi, "undangan": undangan})


def login(c, email="guru@a.id", sandi=SANDI):
    return {"Authorization": "Bearer " + c.post("/api/masuk", json={"email": email, "sandi": sandi}).json()["token"]}


def pasang_perangkat(c, head, nama="Kelas 7A"):
    m = c.post("/api/pairing/mulai", json={"nama": nama}).json()
    assert c.post("/api/pairing/klaim", json={"kode": m["kode"]}, headers=head).json()["ok"]
    cek = c.post("/api/pairing/cek", json={"kode": m["kode"], "rahasia": m["rahasia"]}).json()
    return {"Authorization": "Bearer " + cek["token"]}


def test_registration_is_closed_without_an_invitation_code_on_the_server(toko):
    with TestClient(create_app(toko, kode_daftar=None)) as c:
        r = daftar(c)
        assert r.status_code == 403 and "ditutup" in r.json()["error"]


def test_registration_needs_the_right_invitation_code(klien):
    assert daftar(klien, undangan="tebakan").status_code == 403
    assert daftar(klien, undangan=None).status_code == 403
    assert daftar(klien).status_code == 201
    assert daftar(klien).status_code == 400                     # email yang sama


def test_login_session_and_logout(klien):
    daftar(klien)
    assert klien.get("/api/saya").status_code == 401
    head = login(klien)
    saya = klien.get("/api/saya", headers=head).json()
    assert saya["email"] == "guru@a.id" and saya["peran"] == "admin" and saya["sekolah"] == "SMP 29"
    klien.post("/api/keluar", headers=head)
    assert klien.get("/api/saya", headers=head).status_code == 401


def test_wrong_password_and_unknown_email_look_the_same(klien):
    daftar(klien)
    a = klien.post("/api/masuk", json={"email": "guru@a.id", "sandi": "salah"})
    b = klien.post("/api/masuk", json={"email": "tidak@ada.id", "sandi": "salah"})
    assert a.status_code == b.status_code == 401 and a.json() == b.json()


def test_login_is_rate_limited_per_account(toko):
    with TestClient(create_app(toko, kode_daftar=UNDANGAN)) as c:
        daftar(c)
        codes = [c.post("/api/masuk", json={"email": "guru@a.id", "sandi": "salah"}).status_code for _ in range(10)]
        assert codes[:8] == [401] * 8 and codes[8] == 429
        assert c.post("/api/masuk", json={"email": "guru@a.id", "sandi": SANDI}).status_code == 429     # sandi benar pun ditahan


def test_full_pairing_then_event_flow(klien):
    daftar(klien)
    head = login(klien)
    dev = pasang_perangkat(klien, head)
    ev = {"id": "k1", "waktu": 1_800_000_100.0, "jenis": "jatuh", "kamera_nama": "Kelas 7A", "skor": 0.9}
    assert klien.post("/api/agen/kejadian", json=ev, headers=dev).json() == {"ok": True, "baru": True}
    assert klien.post("/api/agen/kejadian", json=ev, headers=dev).json()["baru"] is False
    rows = klien.get("/api/kejadian", headers=head).json()["kejadian"]
    assert [r["id"] for r in rows] == ["k1"] and rows[0]["perangkat"] == "Kelas 7A"


def test_pairing_code_cannot_be_used_by_someone_who_is_not_logged_in(klien):
    m = klien.post("/api/pairing/mulai", json={}).json()
    assert klien.post("/api/pairing/klaim", json={"kode": m["kode"]}).status_code == 401
    assert klien.post("/api/pairing/cek", json={"kode": m["kode"], "rahasia": "tebakan"}).status_code == 403


def test_claiming_wrong_codes_is_rate_limited(klien):
    daftar(klien)
    head = login(klien)
    codes = [klien.post("/api/pairing/klaim", json={"kode": "ABCDEFGH"}, headers=head).status_code for _ in range(7)]
    assert codes[:5] == [404] * 5 and codes[5] == 429


def test_events_need_a_device_token_and_user_tokens_do_not_work(klien):
    daftar(klien)
    head = login(klien)
    ev = {"id": "k1", "waktu": 1_800_000_100.0, "jenis": "jatuh"}
    assert klien.post("/api/agen/kejadian", json=ev).status_code == 401
    assert klien.post("/api/agen/kejadian", json=ev, headers=head).status_code == 401      # token guru bukan token perangkat
    assert klien.post("/api/agen/kejadian", json=ev, headers={"Authorization": "Bearer ngawur"}).status_code == 401


def test_revoked_device_is_locked_out_and_only_admins_can_revoke(klien):
    daftar(klien)
    head = login(klien)
    dev = pasang_perangkat(klien, head)
    pid = klien.get("/api/perangkat", headers=head).json()["perangkat"][0]["id"]
    assert klien.post(f"/api/perangkat/{pid}/cabut").status_code == 401
    assert klien.post(f"/api/perangkat/{pid}/cabut", headers=head).json()["ok"]
    ev = {"id": "k9", "waktu": 1_800_000_100.0, "jenis": "jatuh"}
    assert klien.post("/api/agen/kejadian", json=ev, headers=dev).status_code == 401
    assert klien.post("/api/perangkat/999/cabut", headers=head).status_code == 404


def test_one_school_cannot_see_or_revoke_anothers_devices(klien):
    daftar(klien)
    daftar(klien, email="b@b.id", sekolah="SMP B")
    a, b = login(klien), login(klien, email="b@b.id")
    dev = pasang_perangkat(klien, a)
    klien.post("/api/agen/kejadian", json={"id": "rahasia", "waktu": 1_800_000_100.0, "jenis": "jatuh"}, headers=dev)
    assert klien.get("/api/kejadian", headers=b).json()["kejadian"] == []
    pid = klien.get("/api/perangkat", headers=a).json()["perangkat"][0]["id"]
    assert klien.post(f"/api/perangkat/{pid}/cabut", headers=b).status_code == 404


def test_oversized_body_and_security_headers(klien):
    r = klien.post("/api/masuk", content=b"x" * (MAKS_ISI_BYTE + 1), headers={"Content-Type": "application/json"})
    assert r.status_code == 413
    ok = klien.get("/api/saya")
    assert ok.headers["cache-control"] == "no-store" and ok.headers["x-content-type-options"] == "nosniff"


def test_bad_json_and_non_object_bodies_are_not_a_server_error(klien):
    for body in (b"bukan json", b"[1,2]", b"null"):
        assert klien.post("/api/masuk", content=body, headers={"Content-Type": "application/json"}).status_code == 401


def test_docs_endpoints_are_not_exposed(klien):
    assert klien.get("/docs").status_code == 404 and klien.get("/openapi.json").status_code == 404


def test_forwarded_header_is_ignored_unless_behind_our_own_proxy(toko):
    with TestClient(create_app(toko, kode_daftar=UNDANGAN, percaya_proxy=False, pembatas=Pembatas())) as c:
        for i in range(5):
            c.post("/api/daftar", json={"undangan": "x"}, headers={"X-Forwarded-For": f"10.0.0.{i}"})
        # alamat palsu yang berganti-ganti tidak menghindari pembatas
        assert c.post("/api/daftar", json={"undangan": "x"}, headers={"X-Forwarded-For": "10.9.9.9"}).status_code == 429


def test_school_defaults_are_the_privacy_friendly_ones(klien):
    daftar(klien)
    s = klien.get("/api/sekolah", headers=login(klien)).json()
    assert s["unggah_klip"] is False and s["samarkan_klip"] is False and s["retensi_hari"] == 30      # klip mati; bila nanti hidup: barang bukti, tanpa sensor
    assert klien.get("/api/sekolah").status_code == 401


def test_saving_clips_needs_the_parent_consent_statement_and_faces_are_never_blurred(klien):
    daftar(klien)
    head = login(klien)
    assert klien.post("/api/sekolah/pengaturan", json={"unggah_klip": True}, headers=head).status_code == 400
    assert klien.post("/api/sekolah/pengaturan", json={"unggah_klip": True, "setuju_orang_tua": "ya"}, headers=head).status_code == 400
    ok = klien.post("/api/sekolah/pengaturan", json={"unggah_klip": True, "retensi_hari": 14, "setuju_orang_tua": True}, headers=head).json()
    assert ok["unggah_klip"] is True and ok["retensi_hari"] == 14
    assert ok["samarkan_klip"] is False and ok["rekam_suara"] is True      # barang bukti apa adanya; suara kata kasar ikut
    tolak = klien.post("/api/sekolah/pengaturan", json={"samarkan_klip": True}, headers=head)
    assert tolak.status_code == 400 and "barang bukti" in tolak.json()["error"]      # penyamaran tidak bisa dihidupkan


def test_turning_things_off_never_needs_consent_and_bad_values_are_refused(klien):
    daftar(klien)
    head = login(klien)
    klien.post("/api/sekolah/pengaturan", json={"unggah_klip": True, "setuju_orang_tua": True}, headers=head)
    assert klien.post("/api/sekolah/pengaturan", json={"unggah_klip": False}, headers=head).json()["unggah_klip"] is False
    for buruk in ({"retensi_hari": 0}, {"retensi_hari": 400}, {"retensi_hari": "30"}, {"retensi_hari": True}, {"unggah_klip": "ya"}):
        assert klien.post("/api/sekolah/pengaturan", json=buruk, headers=head).status_code == 400
    assert klien.post("/api/sekolah/pengaturan", json={"retensi_hari": 7}).status_code == 401


def test_one_school_changing_settings_does_not_touch_another(klien):
    daftar(klien)
    daftar(klien, email="b@b.id", sekolah="SMP B")
    klien.post("/api/sekolah/pengaturan", json={"unggah_klip": True, "setuju_orang_tua": True}, headers=login(klien))
    assert klien.get("/api/sekolah", headers=login(klien, email="b@b.id")).json()["unggah_klip"] is False


def test_audio_and_ai_follow_the_clips(klien):
    daftar(klien)
    head = login(klien)
    r = klien.post("/api/sekolah/pengaturan", json={"unggah_klip": True, "setuju_orang_tua": True}, headers=head).json()
    assert r["rekam_suara"] is True and r["samarkan_klip"] is False
    mati = klien.post("/api/sekolah/pengaturan", json={"unggah_klip": False}, headers=head).json()
    assert mati["rekam_suara"] is False and mati["ai_aktif"] is False        # tanpa klip, suara dan AI ikut mati


def test_audio_recording_needs_consent_and_clips_and_off_needs_nothing(klien):
    daftar(klien)
    head = login(klien)
    assert klien.post("/api/sekolah/suara", json={"aktif": True, "setuju_orang_tua": True}, headers=head).status_code == 400   # belum ada klip
    klien.post("/api/sekolah/pengaturan", json={"unggah_klip": True, "setuju_orang_tua": True}, headers=head)
    assert klien.post("/api/sekolah/suara", json={"aktif": False}, headers=head).json()["rekam_suara"] is False
    assert klien.post("/api/sekolah/suara", json={"aktif": True}, headers=head).status_code == 400                           # tanpa persetujuan
    assert klien.post("/api/sekolah/suara", json={"aktif": True, "setuju_orang_tua": True}, headers=head).json()["rekam_suara"] is True
    assert klien.post("/api/sekolah/suara", json={"aktif": "ya"}, headers=head).status_code == 400
    assert klien.post("/api/sekolah/suara", json={"aktif": False}).status_code == 401

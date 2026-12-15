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

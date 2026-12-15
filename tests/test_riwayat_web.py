"""Riwayat di web: daftar, pemutar klip, tanda guru, unduh MP4, isolasi antar sekolah, cookie sesi, dan skrip lokal yang dilayani."""
import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from cloud.app import COOKIE_SESI, create_app
from cloud.pemroses import Kapasitas, pasang_kamera
from cloud.riwayat_web import SKRIP_LOKAL, css_riwayat, pasang_riwayat
from cloud.store import Toko
from sahabat.config import Config
from sahabat.engine import Engine
from sahabat.riwayat import Riwayat

UNDANGAN = "undangan-rahasia-sekolah"
SANDI = "sandi-panjang-1"
ORIGIN = {"origin": "http://testserver"}


class PoseKosong:
    def detect(self, frame):
        return []


def engine_tiruan(riwayat, kamera=("", "")):
    return Engine(Config(), None, PoseKosong(), riwayat=riwayat, kamera=kamera)


def jpeg():
    ok, buf = cv2.imencode(".jpg", np.full((90, 160, 3), 80, np.uint8))
    return buf.tobytes()


def buat_klip(folder, kamera="cctv1-0", nama="Kelas 7A", jenis="kekerasan", detik=2.0):
    """Klip versi 2 (bingkai asli + kerangka) di folder Riwayat sekolah, seperti yang ditulis sesi kamera sungguhan."""
    r = Riwayat(folder, keep_clips=True, before_s=1.0, after_s=0.5, background=False, free_bytes=lambda _: 10 ** 12)
    orang = [{"id": 3, "kp": [[40.0 + i, 30.0 + i] for i in range(17)], "conf": [0.9] * 17, "warna": "red", "label": "#3"}]
    ov = {"orang": orang, "skor": {"jatuh": False, "kekerasan": 0.91}, "ukuran": [160, 90], "zona": None}
    rec = None
    for i in range(int(detik * 10)):
        r.frame(i * 0.1, jpeg(), kamera=kamera, overlay=ov)
        if i == 12:
            rec = r.event(i * 0.1, jenis, "full", [3], "model", kamera=kamera, kamera_nama=nama)
    r.close()
    return rec


@pytest.fixture
def lingkungan(tmp_path):
    toko = Toko(tmp_path / "cloud.db")
    app = create_app(toko, kode_daftar=UNDANGAN)
    pasang_kamera(app, toko, tmp_path, buat_engine=engine_tiruan, kapasitas=Kapasitas(2, 2))
    pasang_riwayat(app, toko, app.state.registri)
    with TestClient(app) as c:
        for email, nama in (("a@b.id", "SMP 29"), ("b@b.id", "SMP B")):
            c.post("/api/daftar", json={"sekolah": nama, "email": email, "sandi": SANDI, "undangan": UNDANGAN})
        c.cookies.clear()
        yield c, toko, tmp_path
    toko.tutup()


def masuk(c, email="a@b.id"):
    r = c.post("/api/masuk", json={"email": email, "sandi": SANDI})
    return {"Authorization": "Bearer " + r.json()["token"]}


def test_login_sets_a_strict_httponly_cookie_and_logout_clears_it(lingkungan):
    c, _, _ = lingkungan
    r = c.post("/api/masuk", json={"email": "a@b.id", "sandi": SANDI})
    kuki = r.headers["set-cookie"].lower()
    assert COOKIE_SESI in kuki and "httponly" in kuki and "samesite=strict" in kuki and "secure" not in kuki      # http biasa: tanpa Secure
    assert c.get("/api/riwayat").status_code == 200                                            # cookie dikirim klien otomatis
    c.post("/api/keluar")
    assert c.get("/api/riwayat").status_code == 401


def test_cookie_is_marked_secure_behind_an_https_proxy(tmp_path):
    toko = Toko(tmp_path / "s.db")
    app = create_app(toko, kode_daftar=UNDANGAN, percaya_proxy=True)
    with TestClient(app) as c:
        c.post("/api/daftar", json={"sekolah": "S", "email": "a@b.id", "sandi": SANDI, "undangan": UNDANGAN})
        r = c.post("/api/masuk", json={"email": "a@b.id", "sandi": SANDI}, headers={"x-forwarded-proto": "https"})
        assert "secure" in r.headers["set-cookie"].lower()
    toko.tutup()


def test_the_cookie_does_not_open_endpoints_that_only_take_a_bearer_token(lingkungan):
    c, _, _ = lingkungan
    c.post("/api/masuk", json={"email": "a@b.id", "sandi": SANDI})
    assert c.get("/api/sekolah").status_code == 401                                  # cookie hanya untuk Riwayat


def test_history_lists_the_schools_events_with_clip_flags(lingkungan):
    c, _, tmp = lingkungan
    rec = buat_klip(tmp / "klip" / "1")
    masuk(c)
    d = c.get("/api/riwayat").json()
    assert d["ok"] and [(k["id"], k["jenis"], k["klip"], k["kamera"]) for k in d["kejadian"]] == [(rec.id, "kekerasan", True, "cctv1-0")]
    assert d["ringkasan"]["belum"] == 1
    assert c.get("/api/riwayat?kamera=cctv9-9").json()["kejadian"] == []                 # saringan per kamera
    assert c.get("/api/riwayat/pola").json()["ok"] is True


def test_player_endpoints_give_the_info_and_frames_the_local_player_expects(lingkungan):
    c, _, tmp = lingkungan
    rec = buat_klip(tmp / "klip" / "1")
    masuk(c)
    info = c.get(f"/api/riwayat/{rec.id}/info").json()
    assert info["ok"] and info["jumlah"] == len(info["waktu"]) > 5 and info["versi"] == 2
    assert len(info["tulang"]) == 12 and info["kejadian"]["id"] == rec.id and 0 < info["ambang_kekerasan"] <= 1 and info["lain"] == []
    assert info["overlay"][0]["orang"][0]["warna"] == "red"
    frame = c.get(f"/api/riwayat/{rec.id}/frame/0")
    assert frame.status_code == 200 and frame.headers["content-type"] == "image/jpeg" and frame.content[:2] == b"\xff\xd8"
    assert c.get(f"/api/riwayat/{rec.id}/frame/9999").status_code == 404


def test_download_produces_a_real_mp4(lingkungan):
    c, _, tmp = lingkungan
    rec = buat_klip(tmp / "klip" / "1")
    masuk(c)
    r = c.get(f"/api/riwayat/{rec.id}/unduh")
    assert r.status_code == 200 and r.headers["content-type"] == "video/mp4" and b"ftyp" in r.content[:64]
    assert "attachment" in r.headers["content-disposition"] and "SAHABAT-Kelas-7A" in r.headers["content-disposition"]


def test_marking_a_clip_persists_and_updates_the_summary(lingkungan):
    c, _, tmp = lingkungan
    rec = buat_klip(tmp / "klip" / "1")
    head = masuk(c)
    r = c.post(f"/api/riwayat/{rec.id}/tindak", json={"tanda": "keliru", "catatan": "bercanda"}, headers={**head, **ORIGIN})
    assert r.status_code == 200 and r.json()["kejadian"]["tanda"] == "keliru"
    d = c.get("/api/riwayat", headers=head).json()
    assert d["kejadian"][0]["tanda"] == "keliru" and d["ringkasan"]["keliru"] == 1
    assert c.post(f"/api/riwayat/{rec.id}/tindak", json={"tanda": "mungkin"}, headers={**head, **ORIGIN}).status_code == 400
    assert c.post("/api/riwayat/tidakada/tindak", json={"tanda": "benar"}, headers={**head, **ORIGIN}).status_code == 404


def test_writes_via_cookie_must_come_from_the_same_site(lingkungan):
    c, _, tmp = lingkungan
    rec = buat_klip(tmp / "klip" / "1")
    c.post("/api/masuk", json={"email": "a@b.id", "sandi": SANDI})                    # hanya cookie, tanpa header token
    jalan = f"/api/riwayat/{rec.id}/tindak"
    assert c.post(jalan, json={"tanda": "benar"}, headers={"origin": "https://situs-jahat.example"}).status_code == 403
    assert c.post(jalan, json={"tanda": "benar"}).status_code == 403                  # tanpa Origin dan tanpa Bearer
    assert c.post(jalan, json={"tanda": "benar"}, headers=ORIGIN).status_code == 200


def test_one_school_never_sees_or_plays_anothers_clips(lingkungan):
    c, _, tmp = lingkungan
    rec = buat_klip(tmp / "klip" / "1")
    head_b = masuk(c, "b@b.id")
    assert c.get("/api/riwayat", headers=head_b).json()["kejadian"] == []
    for jalan in (f"/api/riwayat/{rec.id}/info", f"/api/riwayat/{rec.id}/frame/0", f"/api/riwayat/{rec.id}/unduh"):
        assert c.get(jalan, headers=head_b).status_code == 404
    assert c.post(f"/api/riwayat/{rec.id}/tindak", json={"tanda": "benar"}, headers={**head_b, **ORIGIN}).status_code == 404


@pytest.mark.parametrize("jalan", ["/api/riwayat", "/api/riwayat/pola", "/api/riwayat/x/info", "/api/riwayat/x/frame/0", "/api/riwayat/x/unduh"])
def test_everything_needs_a_login(lingkungan, jalan):
    c, _, _ = lingkungan
    assert c.get(jalan).status_code == 401
    assert c.post("/api/riwayat/x/tindak", json={}).status_code == 401


@pytest.mark.parametrize("rid", ["..", "a%2F..%2Fb", "x" * 80])
def test_odd_record_ids_are_refused_not_followed(lingkungan, rid):
    c, _, _ = lingkungan
    head = masuk(c)
    for jalan in (f"/api/riwayat/{rid}/info", f"/api/riwayat/{rid}/frame/0", f"/api/riwayat/{rid}/unduh"):
        assert c.get(jalan, headers=head).status_code in (404, 405)


def test_local_scripts_and_styles_are_served_but_nothing_else_from_the_local_folder(lingkungan):
    c, _, _ = lingkungan
    for nama in SKRIP_LOKAL:
        r = c.get(f"/lokal/{nama}")
        assert r.status_code == 200 and "javascript" in r.headers["content-type"] and len(r.text) > 100
    css = c.get("/lokal/riwayat.css")
    assert css.status_code == 200 and "#history-dialog" in css.text and "#insp-canvas" in css.text
    assert "#bar {" not in css.text                                  # tidak membawa gaya layar utama lokal yang bentrok
    for nama in ("app.js", "style.css", "index.html", "..%2Fserver.py"):
        assert c.get(f"/lokal/{nama}").status_code == 404


def test_the_local_css_markers_still_exist():
    assert css_riwayat().count("/* ----") == 3                    # bila gaya lokal diubah sampai penandanya hilang, tes ini gagal lebih dulu


def test_panel_ai_bentuknya_sama_dengan_lokal_dan_per_sekolah(lingkungan):
    c, _, _ = lingkungan
    assert c.get("/api/ai").status_code == 401
    r = c.get("/api/ai", headers=masuk(c)).json()
    assert r["ok"] and r["aktif"] is False and r["status"] is None                   # AI belum dinyalakan (dan tidak ada kunci di tes)
    assert r["ringkas"]["total"] == 0 and r["batas"] == {"ambang": None, "tunggu_s": None}
    ai_js = c.get("/lokal/ai.js")
    assert ai_js.status_code == 200 and "javascript" in ai_js.headers["content-type"]
    assert "#ai-dialog" in c.get("/lokal/riwayat.css").text                          # gaya panel AI ikut dibawa


def test_clip_saving_toggle_of_the_local_panel_is_refused_in_the_web_version(lingkungan):
    c, _, _ = lingkungan
    head = masuk(c)
    r = c.post("/api/riwayat/klip", json={"on": True}, headers=head)
    assert r.status_code == 403 and "Pengaturan sekolah" in r.json()["error"]

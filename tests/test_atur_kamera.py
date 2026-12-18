"""Pengaturan per kamera di cloud: zona pantau dan posisi kamera (disimpan, berlaku seketika, diingat), dan gambar acuan untuk menggambar zona."""
import pytest
from fastapi.testclient import TestClient

from cloud.app import create_app
from cloud.pemroses import Kapasitas, pasang_kamera
from cloud.store import CloudError, Toko
from tests.test_penghubung import daftar_dan_pasang, engine_tiruan, frame

ZONA = [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]]


@pytest.fixture
def lingkungan(tmp_path):
    toko = Toko(tmp_path / "cloud.db")
    app = create_app(toko, kode_daftar="undangan-rahasia-sekolah")
    mesin = []

    def buat(riwayat, kamera=("", "")):
        e = engine_tiruan(riwayat, kamera)
        mesin.append(e)
        return e
    pasang_kamera(app, toko, tmp_path, buat_engine=buat, kapasitas=Kapasitas(4, 4))
    with TestClient(app) as c:
        guru, dev = daftar_dan_pasang(c)
        h = {"Authorization": "Bearer " + guru}
        pid = c.get("/api/perangkat", headers=h).json()["perangkat"][0]["id"]
        yield c, h, dev, f"cctv:{pid}:0", mesin, toko, f"cctv{pid}-0"
    toko.tutup()


def nyalakan(c, dev):
    ws = c.websocket_connect("/ws/penghubung")
    s = ws.__enter__()
    s.send_json({"token": dev, "kamera": [{"id": 0, "nama": "Kelas 7A"}]})
    assert s.receive_json()["ok"] is True
    return ws, s


def test_toko_menyimpan_hanya_isian_yang_diberikan(tmp_path):
    t = Toko(tmp_path / "x.db")
    t._db.execute("INSERT INTO sekolah (id, nama, dibuat) VALUES (1, 'A', 0), (2, 'B', 0)")
    assert t.atur_kamera(1, "cctv1-0") == {"zona": None, "posisi": "dada", "sensor": [], "hemat": False}
    t.simpan_atur_kamera(1, "cctv1-0", zona=ZONA)
    t.simpan_atur_kamera(1, "cctv1-0", posisi="tinggi")
    assert t.atur_kamera(1, "cctv1-0") == {"zona": ZONA, "posisi": "tinggi", "sensor": [], "hemat": False}
    t.simpan_atur_kamera(1, "cctv1-0", zona=None)
    assert t.atur_kamera(1, "cctv1-0") == {"zona": None, "posisi": "tinggi", "sensor": [], "hemat": False}
    assert t.atur_kamera(2, "cctv1-0")["posisi"] == "dada"                   # sekolah lain tidak terpengaruh
    for salah in ("", "a b", "x" * 65, "../x", None):
        with pytest.raises(CloudError):
            t.simpan_atur_kamera(1, salah, zona=ZONA)
    t._db.close()


def test_butuh_masuk_dan_kamera_harus_menyala(lingkungan):
    c, h, dev, kunci, *_ = lingkungan
    c.cookies.clear()                                                         # cookie dari proses masuk kini juga diterima: kasus "belum masuk" harus tanpa cookie
    assert c.get("/api/kamera/pengaturan", params={"kunci": kunci}).status_code == 401
    assert c.get("/api/kamera/pengaturan", params={"kunci": kunci}, headers=h).status_code == 404
    assert c.post("/api/kamera/pengaturan", json={"kunci": kunci, "posisi": "tinggi"}, headers=h).status_code == 404


def test_zona_berlaku_seketika_diingat_dan_dipasang_di_sesi_berikutnya(lingkungan):
    c, h, dev, kunci, mesin, *_ = lingkungan
    ws, s = nyalakan(c, dev)
    try:
        r = c.get("/api/kamera/pengaturan", params={"kunci": kunci}, headers=h).json()
        assert r["zona"] is None and r["posisi"] == "dada" and [p["id"] for p in r["pilihan_posisi"]] == ["dada", "tinggi", "dekat"]
        r = c.post("/api/kamera/pengaturan", json={"kunci": kunci, "titik": ZONA}, headers=h).json()
        assert r["ok"] and r["zona"] == ZONA
        assert mesin[-1].zone is not None and len(mesin[-1].zone) == 4
    finally:
        ws.__exit__(None, None, None)
    ws2, s2 = nyalakan(c, dev)
    try:
        assert mesin[-1].zone is not None                                   # sesi baru memakai zona yang diingat
        r = c.post("/api/kamera/pengaturan", json={"kunci": kunci, "titik": None}, headers=h).json()
        assert r["zona"] is None and mesin[-1].zone is None
    finally:
        ws2.__exit__(None, None, None)


@pytest.mark.parametrize("isi", [{"titik": [[0, 0], [1, 1]]}, {"titik": "x"}, {"titik": [[2, 2], [0, 0], [1, 0]]}, {"posisi": "melayang"}, {}])
def test_isian_tidak_sah_ditolak(lingkungan, isi):
    c, h, dev, kunci, mesin, *_ = lingkungan
    ws, s = nyalakan(c, dev)
    try:
        assert c.post("/api/kamera/pengaturan", json={"kunci": kunci, **isi}, headers=h).status_code == 400
        assert mesin[-1].zone is None
    finally:
        ws.__exit__(None, None, None)


def test_posisi_diganti_dan_diingat(lingkungan):
    c, h, dev, kunci, mesin, toko, tetap = lingkungan
    ws, s = nyalakan(c, dev)
    try:
        for posisi in ("tinggi", "dekat"):
            r = c.post("/api/kamera/pengaturan", json={"kunci": kunci, "posisi": posisi}, headers=h).json()
            assert r["ok"] and r["posisi"] == posisi
        assert toko.atur_kamera(1, tetap)["posisi"] == "dekat"
        assert c.post("/api/kamera/pengaturan", json={"kunci": kunci, "posisi": "dada"}, headers=h).json()["posisi"] == "dada"
    finally:
        ws.__exit__(None, None, None)


def test_gambar_acuan_baru_ada_setelah_gambar_masuk(lingkungan):
    c, h, dev, kunci, *_ = lingkungan
    ws, s = nyalakan(c, dev)
    try:
        assert c.get("/api/kamera/gambar", params={"kunci": kunci}, headers=h).status_code == 404
        s.send_bytes(frame(0))
        s.receive_json()
        r = c.get("/api/kamera/gambar", params={"kunci": kunci}, headers=h)
        assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.content[:2] == b"\xff\xd8"
        c.cookies.clear()
        assert c.get("/api/kamera/gambar", params={"kunci": kunci}).status_code == 401
    finally:
        ws.__exit__(None, None, None)


def test_bingkai_cctv_membawa_gambar_dan_kerangka_dari_frame_yang_sama_tanpa_membanjiri_status(lingkungan):
    import base64
    c, h, dev, kunci, *_ = lingkungan
    c.cookies.clear()
    assert c.get("/api/kamera/bingkai", params={"kunci": kunci}).status_code == 401
    ws, s = nyalakan(c, dev)
    try:
        assert c.get("/api/kamera/bingkai", params={"kunci": kunci}, headers=h).status_code == 404
        s.send_bytes(frame(0))
        status = s.receive_json()
        assert "orang" not in status and "ukuran" not in status                  # status per frame tetap ringan
        r = c.get("/api/kamera/bingkai", params={"kunci": kunci}, headers=h).json()
        assert r["ok"] and r["ukuran"] == [160, 90] and r["orang"] == [] and r["tulang"]
        assert base64.b64decode(r["jpeg"])[:2] == b"\xff\xd8"
    finally:
        ws.__exit__(None, None, None)


# ------------------------------------------------------------------------ siaran CCTV ke halaman guru
ASAL = {"origin": "http://testserver"}


def test_siaran_mengalirkan_setiap_frame_yang_masuk_beserta_kerangka(lingkungan):
    c, h, dev, kunci, *_ = lingkungan
    token = h["Authorization"][7:]
    ws, s = nyalakan(c, dev)
    try:
        with c.websocket_connect("/ws/siaran", headers=ASAL) as v:
            v.send_json({"token": token, "kunci": kunci})
            sapa = v.receive_json()
            assert sapa["ok"] is True and sapa["tulang"]
            for _ in range(3):
                s.send_bytes(frame(0))
                s.receive_json()
            diterima, kerangka = 0, None
            for _ in range(8):
                pesan = v.receive()
                if pesan.get("bytes"):
                    assert pesan["bytes"][:2] == b"\xff\xd8"
                    diterima += 1
                elif pesan.get("text"):
                    kerangka = pesan["text"]
                if diterima >= 1 and kerangka:
                    break
            assert diterima >= 1 and '"ukuran"' in kerangka
    finally:
        ws.__exit__(None, None, None)


def test_siaran_menolak_tanpa_login_kamera_mati_dan_asal_asing(lingkungan):
    c, h, dev, kunci, *_ = lingkungan
    token = h["Authorization"][7:]
    with c.websocket_connect("/ws/siaran", headers=ASAL) as v:
        v.send_json({"token": "salah", "kunci": kunci})
        assert v.receive_json()["ok"] is False
    with c.websocket_connect("/ws/siaran", headers=ASAL) as v:
        v.send_json({"token": token, "kunci": kunci})                       # kamera belum menyala
        assert v.receive_json()["ok"] is False
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect):
        with c.websocket_connect("/ws/siaran", headers={"origin": "http://situs-asing.example"}) as v:
            v.send_json({"token": token, "kunci": kunci})
            v.receive_json()


def test_siaran_dibatasi_per_sekolah(lingkungan, monkeypatch):
    import cloud.pemroses as pemroses
    monkeypatch.setattr(pemroses, "MAKS_SIARAN_SEKOLAH", 1)
    c, h, dev, kunci, *_ = lingkungan
    token = h["Authorization"][7:]
    ws, s = nyalakan(c, dev)
    try:
        with c.websocket_connect("/ws/siaran", headers=ASAL) as a:
            a.send_json({"token": token, "kunci": kunci})
            assert a.receive_json()["ok"] is True
            with c.websocket_connect("/ws/siaran", headers=ASAL) as b:
                b.send_json({"token": token, "kunci": kunci})
                assert b.receive_json()["ok"] is False
    finally:
        ws.__exit__(None, None, None)

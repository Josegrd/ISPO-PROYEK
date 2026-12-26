"""Pusat Bantuan (/bantuan/): dilayani cloud dan aplikasi lokal tanpa login, patuh CSP situs, empat bahasa selaras, dan ditautkan dari kedua aplikasi."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cloud.app import create_app as buat_cloud
from cloud.pemroses import CSP, Kapasitas, pasang_kamera
from cloud.store import Toko
from sahabat.server import create_app as buat_lokal
from tests.test_pemroses import engine_tiruan
from tests.test_server import StubEngine

ROOT = Path(__file__).resolve().parent.parent
BANTUAN = ROOT / "cloud" / "web" / "bantuan"


@pytest.fixture
def cloud(tmp_path):
    toko = Toko(tmp_path / "cloud.db")
    app = buat_cloud(toko, kode_daftar="undangan-rahasia-sekolah")
    pasang_kamera(app, toko, tmp_path, buat_engine=engine_tiruan, kapasitas=Kapasitas(maks_total=2, maks_sekolah=1))
    with TestClient(app) as c:
        yield c
    toko.tutup()


def test_cloud_menyajikan_bantuan_tanpa_login_dengan_csp_ketat(cloud):
    r = cloud.get("/bantuan/")
    assert r.status_code == 200 and "Pusat Bantuan" in r.text
    assert r.headers["content-security-policy"] == CSP                    # kebijakan yang sama dengan halaman lain
    assert cloud.get("/bantuan", follow_redirects=False).status_code in (301, 307, 308)     # /bantuan -> /bantuan/
    for berkas in ("ikon.js", "LICENSE-lucide.txt", "struktur.js", "bantuan.js", "bantuan.css", "isi-id.js", "isi-en.js", "isi-zh.js", "isi-th.js", "gambar/lokal-utama.jpg"):
        assert cloud.get(f"/bantuan/{berkas}").status_code == 200, berkas
    assert cloud.get("/bantuan/..%2fstruktur.py").status_code == 404                   # tidak bisa keluar dari folder


def test_aplikasi_lokal_juga_menyajikan_bantuan():
    with TestClient(buat_lokal(StubEngine())) as c:
        assert c.get("/bantuan/").status_code == 200
        r = c.get("/bantuan/gambar/lokal-utama.jpg")
        assert r.status_code == 200 and r.headers["cache-control"] == "no-store"          # browser tidak boleh memakai gambar panduan yang sudah diganti
        assert c.get("/bantuan/bantuan.js").status_code == 200


def test_halaman_patuh_csp_tanpa_gaya_atau_skrip_inline():
    html = (BANTUAN / "index.html").read_text(encoding="utf-8")
    assert not re.search(r"\sstyle\s*=", html) and "<style" not in html            # style-src 'self'
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html) and not re.search(r"\son\w+\s*=", html)   # script-src 'self'
    js = "\n".join(b for b in (BANTUAN / "bantuan.js").read_text(encoding="utf-8").splitlines() if not b.lstrip().startswith("//"))   # komentar boleh menyebutnya
    assert "innerHTML" not in js and "eval(" not in js and "document.write" not in js     # teks hanya lewat textContent
    for sumber in re.findall(r'(?:src|href)="(https?:)?//[^"]+"', html):
        raise AssertionError(f"sumber luar tidak boleh dipakai: {sumber}")


def test_ikon_bergaris_menggantikan_emoji_dan_tidak_ada_emoji_tersisa():
    emoji = re.compile("[\U0001F000-\U0001FAFF☀-➿⭐⏰-⏿️]")
    for berkas in BANTUAN.iterdir():
        if berkas.suffix in (".js", ".css", ".html"):
            ada = sorted(set(emoji.findall(berkas.read_text(encoding="utf-8"))))
            assert not ada, f"{berkas.name} memuat emoji: {ada}"
    ikon = (BANTUAN / "ikon.js").read_text(encoding="utf-8")
    nama = set(re.findall(r'^"([a-z0-9-]+)":\[', ikon, flags=re.M))
    assert len(nama) >= 40 and {"camera", "wifi", "check", "circle-help"} <= nama          # circle-help = ikon cadangan
    assert not re.search(r"<script|onload|onerror|javascript:", ikon, flags=re.I)             # data bentuk saja
    assert "ISC License" in (BANTUAN / "LICENSE-lucide.txt").read_text(encoding="utf-8")


def test_semua_gambar_yang_dirujuk_ada_dan_tidak_terlalu_besar():
    struktur = (BANTUAN / "struktur.js").read_text(encoding="utf-8")
    nama = set(re.findall(r'"((?:lokal|cloud)-[a-z-]+)"', struktur))
    assert nama, "tidak ada gambar dirujuk"
    ukuran = {k: (int(w), int(h)) for k, w, h in re.findall(r'"([a-z-]+)": \[(\d+), (\d+)\]', struktur)}
    import cv2
    for n in nama:
        berkas = BANTUAN / "gambar" / f"{n}.jpg"
        assert berkas.exists() and 0 < berkas.stat().st_size < 400_000, n
        gambar = cv2.imread(str(berkas), cv2.IMREAD_GRAYSCALE)
        assert gambar is not None and gambar.mean() > 25 and gambar.std() > 15, f"{n}: gambar kosong atau hitam"      # tangkapan layar yang gagal
        assert ukuran.get(n) == (gambar.shape[1], gambar.shape[0]), f"{n}: ukuran di struktur.js tidak cocok dengan berkas"
        assert gambar.shape[1] >= 480, f"{n}: resolusi terlalu rendah"


@pytest.mark.skipif(shutil.which("node") is None, reason="node tidak terpasang")
def test_empat_bahasa_selaras_dengan_struktur():
    hasil = subprocess.run(["node", str(ROOT / "scripts" / "cek_bantuan.js"), str(BANTUAN)], capture_output=True, text=True, timeout=30)
    assert hasil.returncode == 0, hasil.stdout + hasil.stderr


def test_kedua_aplikasi_menautkan_bantuan():
    cloud_html = (ROOT / "cloud" / "web" / "index.html").read_text(encoding="utf-8")
    assert 'id="btn-bantuan"' in cloud_html and 'href="/bantuan/"' in cloud_html          # menu samping dan layar masuk
    assert '/bantuan/' in (ROOT / "sahabat" / "web" / "menu.js").read_text(encoding="utf-8")                  # menu bersama lokal dan cloud
    lokal_html = (ROOT / "sahabat" / "web" / "index.html").read_text(encoding="utf-8")
    assert 'id="bantuan"' in lokal_html and "/bantuan/" in (ROOT / "sahabat" / "web" / "app.js").read_text(encoding="utf-8")

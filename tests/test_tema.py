"""Tema tampilan: setiap halaman memuat tema.css, dan font Montserrat yang dirujuk tema ada di kedua folder web."""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WEB = {"lokal": ROOT / "sahabat" / "web", "cloud": ROOT / "cloud" / "web"}
HALAMAN = [("lokal", "index.html"), ("cloud", "index.html"), ("cloud", "pasang-papan.html")]


@pytest.mark.parametrize("folder,halaman", HALAMAN)
def test_halaman_memuat_tema_paling_akhir(folder, halaman):
    tautan = re.findall(r'<link rel="stylesheet" href="([^"]+)"', (WEB[folder] / halaman).read_text(encoding="utf-8"))
    assert tautan[-1] == "/static/tema.css"      # dimuat terakhir supaya menimpa style.css


@pytest.mark.parametrize("folder", WEB)
def test_tema_dan_font_ada(folder):
    css = (WEB[folder] / "tema.css").read_text(encoding="utf-8")
    assert "Montserrat" in css
    berkas = re.findall(r'url\(["\']?/static/(fonts/[^"\')]+)', css)
    assert berkas, "tema.css tidak merujuk berkas font"
    for nama in berkas:
        assert (WEB[folder] / nama).is_file(), nama
    assert (WEB[folder] / "fonts" / "OFL-Montserrat.txt").is_file()      # syarat lisensi font


@pytest.mark.parametrize("folder,halaman", HALAMAN)
def test_halaman_punya_ikon_tab(folder, halaman):
    html = (WEB[folder] / halaman).read_text(encoding="utf-8")
    assert '<link rel="icon" type="image/png" href="/static/favicon.png">' in html
    assert 'rel="apple-touch-icon" href="/static/apple-touch-icon.png"' in html


@pytest.mark.parametrize("folder", WEB)
def test_logo_burung_hantu_ada_dan_ringan(folder):
    for nama in ("logo.png", "favicon.png", "apple-touch-icon.png"):
        berkas = WEB[folder] / nama
        assert berkas.is_file(), nama
        assert berkas.stat().st_size < 200_000, f"{nama} terlalu berat untuk dimuat tiap halaman"
    assert 'src="/static/logo.png"' in (WEB[folder] / "index.html").read_text(encoding="utf-8")
    assert "/static/logo.png" in (WEB[folder] / "tema.css").read_text(encoding="utf-8")      # layar awal dan masuk


def test_cloud_tampilkan_sambutan_dulu_setelah_masuk():
    html = (WEB["cloud"] / "index.html").read_text(encoding="utf-8")
    js = (WEB["cloud"] / "app.js").read_text(encoding="utf-8")
    assert html.index('id="masuk"') < html.index('id="sambutan"') < html.index('id="utama"')
    assert 'id="sambutan-mulai"' in html and 'src="/static/logo.png"' in html
    isi = js.split("async function bukaUtama()")[1].split("\n  }\n")[0]
    assert 'layar("sambutan")' in isi and 'layar("utama")' not in isi      # kamera baru tampil setelah tombol Mulai
    assert '$("sambutan-mulai").addEventListener("click", () => layar("utama"))' in js
    assert "#sambutan" in (WEB["cloud"] / "tema.css").read_text(encoding="utf-8")

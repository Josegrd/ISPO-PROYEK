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

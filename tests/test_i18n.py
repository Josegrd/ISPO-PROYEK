"""Multi-bahasa: kamus sumber (scripts/kamus.txt) lengkap untuk en/zh/th, pola sah, nama merek tidak diterjemahkan, berkas hasil sinkron."""
import importlib.util
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BAHASA = ("en", "zh", "th")


def baris_kamus():
    out = []
    for no, b in enumerate((ROOT / "scripts" / "kamus.txt").read_text(encoding="utf-8").splitlines(), 1):
        if b.strip() and not b.startswith("# "):
            out.append((no, [k.strip() for k in b.split("|||")]))
    return out


def muat(b):
    isi = (ROOT / "cloud" / "web" / "i18n" / f"{b}.js").read_text(encoding="utf-8")
    awal = isi.index(f").{b} = ") + len(f").{b} = ")
    return json.loads(isi[awal:].rstrip().rstrip(";"))


def test_setiap_baris_punya_empat_kolom_terisi():
    for no, k in baris_kamus():
        assert len(k) == 4 and all(k), f"kamus.txt baris {no}"


def test_pola_sah_dan_penanda_sama_di_semua_bahasa():
    for no, k in baris_kamus():
        if not k[0].startswith("#P "):
            continue
        pola = re.compile(k[0][3:])
        ada = lambda t: set(re.findall(r"\$(\d)", t))                       # noqa: E731
        for t in k[1:]:
            assert ada(t) <= set(map(str, range(1, pola.groups + 1))), f"baris {no}: $n melebihi jumlah grup"
        assert ada(k[1]) == ada(k[2]) == ada(k[3]), f"baris {no}: penanda $n berbeda antarbahasa"


def test_nama_merek_tidak_diterjemahkan():
    for no, k in baris_kamus():
        if "Sahabat Sekolah" in k[0] and not k[0].startswith("#P "):
            for t in k[1:]:
                assert "Sahabat Sekolah" in t, f"baris {no}: merek harus tetap 'Sahabat Sekolah'"


def test_kamus_tidak_memuat_kata_ai():
    for _, k in baris_kamus():
        for t in k:
            assert not re.search(r"\bAI\b|artificial intelligence|人工智能|ปัญญาประดิษฐ์", t, re.I), t


@pytest.mark.parametrize("b", BAHASA)
def test_berkas_hasil_sinkron_dengan_kamus(b):
    spec = importlib.util.spec_from_file_location("buat_kamus", ROOT / "scripts" / "buat_kamus.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    kamus = {}
    for _, k in baris_kamus():
        if not k[0].startswith("#P "):
            kamus[m.norm(k[0])] = k[1 + BAHASA.index(b)]
    assert muat(b)["kamus"] == kamus, "jalankan python3 scripts/buat_kamus.py"


def test_tiga_bahasa_punya_kunci_yang_sama():
    assert set(muat("en")["kamus"]) == set(muat("zh")["kamus"]) == set(muat("th")["kamus"])


def test_halaman_memuat_mesin_bahasa_dan_default_indonesia():
    html = (ROOT / "cloud" / "web" / "index.html").read_text(encoding="utf-8")
    assert '<html lang="id">' in html and "/static/i18n.js" in html and 'class="pilih-bahasa"' in html
    js = (ROOT / "cloud" / "web" / "i18n.js").read_text(encoding="utf-8")
    assert '|| "id"' in js and all(f'["{b}"' in js for b in ("id", "en", "zh", "th"))

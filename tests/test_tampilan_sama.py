"""Tampilan aplikasi lokal dan situs cloud harus satu pola: bar atas ringkas dengan tombol utama yang sama, sisanya di Menu samping yang sama
(satu berkas menu.js dan menu.css), panel bernama sama, pintasan keyboard sama. Yang memang berbeda (HP / laptop lain, Model, menu sekolah) tidak dibandingkan."""
import re
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
LOKAL = ROOT / "sahabat" / "web" / "index.html"
CLOUD = ROOT / "cloud" / "web" / "index.html"
BAR_ATAS = ["Perangkat", "Kamera", "Riwayat", "Kata kasar", "Menu"]            # tombol yang tampil di bar atas, berurutan, di kedua sisi
DI_MENU = ["Zona", "Balik kiri-kanan", "Bantuan"]                                # tombol bersama yang ada di Menu samping, di kedua sisi


def teks_tombol(html):
    return [re.sub(r"<[^>]+>|\s+", " ", t).strip() for t in re.findall(r"<button\b[^>]*>(.*?)</button>", html, flags=re.S)]


def bar_atas(berkas):
    html = berkas.read_text(encoding="utf-8")
    baris = html[html.index('id="top-row"'):]
    akhir = baris.index('id="petunjuk-menu"') if 'id="petunjuk-menu"' in baris else baris.index('id="remote-chip"')
    return teks_tombol(baris[:akhir])


def isi_menu(berkas):
    html = berkas.read_text(encoding="utf-8")
    aside = html[html.index('id="menu-samping"'):]
    return teks_tombol(aside[:aside.index("</aside>")])


def urut(tombol, nama):
    posisi = []
    for n in nama:
        ada = [i for i, t in enumerate(tombol) if t.startswith(n)]
        assert ada, f"tombol '{n}' tidak ada: {tombol}"
        posisi.append(ada[0])
    return posisi


def test_bar_atas_ringkas_dan_sama_di_lokal_dan_cloud():
    for berkas in (LOKAL, CLOUD):
        tombol = bar_atas(berkas)
        posisi = urut(tombol, BAR_ATAS)
        assert posisi == sorted(posisi), f"{berkas.parent.parent.name}: urutan bar atas berbeda: {tombol}"
        for tidak_boleh in ("Zona", "Balik", "Bantuan", "AI", "Model", "HP"):
            assert not any(t.startswith(tidak_boleh) for t in tombol), f"{berkas.parent.parent.name}: '{tidak_boleh}' harus di Menu, bukan di bar atas"


def test_tombol_bersama_ada_di_menu_samping_kedua_sisi():
    for berkas in (LOKAL, CLOUD):
        tombol = isi_menu(berkas)
        for nama in DI_MENU:
            assert any(t.startswith(nama) for t in tombol), f"{berkas.parent.parent.name}: '{nama}' tidak ada di Menu: {tombol}"


def test_menu_satu_implementasi_untuk_kedua_sisi():
    assert (ROOT / "sahabat" / "web" / "menu.js").exists() and (ROOT / "sahabat" / "web" / "menu.css").exists()
    assert not (ROOT / "cloud" / "web" / "menu.js").exists(), "menu.js tidak boleh ada dua salinan"
    assert "#menu-samping" not in (ROOT / "cloud" / "web" / "kelola.css").read_text(encoding="utf-8"), "gaya menu hanya di sahabat/web/menu.css"
    lokal, cloud = LOKAL.read_text(encoding="utf-8"), CLOUD.read_text(encoding="utf-8")
    assert "/static/menu.js" in lokal and "/static/menu.css" in lokal
    assert "/lokal/menu.js" in cloud and "/lokal/menu.css" in cloud


def test_cloud_menyajikan_menu_bersama(tmp_path):
    from cloud.app import create_app
    from cloud.pemroses import Kapasitas, pasang_kamera
    from cloud.riwayat_web import pasang_riwayat
    from cloud.store import Toko
    from tests.test_pemroses import engine_tiruan
    toko = Toko(tmp_path / "cloud.db")
    app = create_app(toko, kode_daftar="undangan-rahasia-sekolah")
    pasang_kamera(app, toko, tmp_path, buat_engine=engine_tiruan, kapasitas=Kapasitas(maks_total=2, maks_sekolah=1))
    pasang_riwayat(app, toko, app.state.registri)
    with TestClient(app) as c:
        js, css = c.get("/lokal/menu.js"), c.get("/lokal/menu.css")
        assert js.status_code == 200 and "text/javascript" in js.headers["content-type"] and "menu-samping" in js.text
        assert css.status_code == 200 and "text/css" in css.headers["content-type"] and "#menu-samping" in css.text
    toko.tutup()


def test_panel_perangkat_dan_kamera_dipisah_dengan_nama_sama():
    lokal = LOKAL.read_text(encoding="utf-8")
    cloud = CLOUD.read_text(encoding="utf-8")
    assert "Kamera, mikrofon &amp; suara" in lokal and "Kamera, mikrofon &amp; suara" in cloud
    perangkat = cloud[cloud.index('id="dlg-perangkat"'):cloud.index('id="dlg-kamera"')]
    kamera = cloud[cloud.index('id="dlg-kamera"'):cloud.index('id="history-dialog"')]
    for terpisah in ('id="pilih-webcam"', 'id="pilih-mik"', 'id="opsi-volume"', 'id="tes-bunyi"', 'id="opsi-balik"'):
        assert terpisah in perangkat and terpisah not in kamera, f"{terpisah} harus di panel Perangkat saja"
    for cctv in ('id="kelola-cctv"', 'id="paket-penyambung"', 'id="kelola-sensor"'):
        assert cctv in kamera and cctv not in perangkat, f"{cctv} harus di panel Kamera CCTV saja"
    assert '<h2 id="dlg-kamera-judul">Kamera CCTV</h2>' in cloud


def test_pintasan_keyboard_sama():
    cloud_js = (ROOT / "cloud" / "web" / "app.js").read_text(encoding="utf-8")
    lokal_js = (ROOT / "sahabat" / "web" / "app.js").read_text(encoding="utf-8")
    for kode in ("KeyM", "KeyC", "Space"):
        assert kode in cloud_js and kode in lokal_js, f"pintasan {kode} harus ada di kedua sisi"

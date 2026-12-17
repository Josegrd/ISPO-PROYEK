"""Data wajah, cek mutu foto, variasi buatan, pencocokan dengan ambang dan selisih, dan galeri yang tumbuh. Mesin tiruan: "wajah" adalah
kotak berwarna bertekstur; ciri = arah warnanya. Mesin YuNet/SFace sungguhan diuji terpisah bila berkas modelnya ada."""
import os

import cv2
import numpy as np
import pytest

from cloud.store import CloudError, Toko
from cloud.wajah import (AMBANG_KENAL, JEDA_TUMBUH_S, MAKS_FOTO, MAKS_LIVE, LayananWajah, MesinOpenCV, Wajah, cek_mutu, normal,
                         variasi)

SANDI = "sandi-panjang-1"
MERAH, HIJAU, BIRU, KUNING = (40, 40, 200), (40, 200, 40), (200, 40, 40), (40, 200, 200)


class MesinTiruan:
    tersedia = True

    def deteksi(self, gambar):
        abu = (gambar.max(axis=2) > 5).astype(np.uint8)
        n, _, kotak, _ = cv2.connectedComponentsWithStats(abu)
        return [Wajah(tuple(float(v) for v in kotak[i][:4]), np.asarray(kotak[i][:4], np.float32), 0.99)
                for i in range(1, n) if kotak[i][4] >= 64]

    def selaras(self, gambar, w):
        x, y, lw, lh = (int(v) for v in w.kotak)
        return cv2.resize(gambar[y:y + lh, x:x + lw], (112, 112))

    def ciri(self, selaras):
        return normal(selaras.reshape(-1, 3).mean(axis=0) - 110.0)


def wajah(warna, lebar=120, tekstur=True):
    kotak = np.zeros((lebar, lebar, 3), np.uint8)
    kotak[:] = warna
    if tekstur:
        pola = ((np.indices((lebar, lebar)).sum(axis=0) // 4) % 2).astype(np.int16) * 50 - 25
        kotak = np.clip(kotak.astype(np.int16) + pola[..., None], 1, 255).astype(np.uint8)
    return kotak


def foto(*isi, ukuran=(400, 400)):
    """isi: (warna, lebar, x, y). Latar hitam."""
    g = np.zeros((*ukuran, 3), np.uint8)
    for warna, lebar, x, y in isi:
        g[y:y + lebar, x:x + lebar] = wajah(warna, lebar)
    return g


def jpeg(g):
    return cv2.imencode(".jpg", g, [cv2.IMWRITE_JPEG_QUALITY, 95])[1].tobytes()


@pytest.fixture
def layanan(tmp_path):
    toko = Toko(tmp_path / "w.db")
    toko.daftar_sekolah("SMP 29", "a@b.id", SANDI)
    toko.daftar_sekolah("SMP Lain", "c@d.id", SANDI)
    jam = [1000.0]
    lw = LayananWajah(toko, tmp_path / "wajah", MesinTiruan(), clock=lambda: jam[0])
    lw.jam = jam
    yield lw
    toko.tutup()


def daftar(lw, sekolah, nama, kelas, warna):
    o = lw.tambah_orang(sekolah, nama, kelas)
    return lw.tambah_foto(o["id"], jpeg(foto((warna, 160, 100, 100))))


@pytest.mark.parametrize("isi,alasan", [
    (foto(), "tidak ditemukan"),
    (foto((MERAH, 120, 20, 20), (HIJAU, 120, 200, 200)), "lebih dari satu"),
    (foto((MERAH, 120, 50, 100), (HIJAU, 120, 174, 110)), "menyamping"),     # dua kotak berhimpit: telinga foto samping terbaca wajah
    (foto((MERAH, 60, 100, 100)), "terlalu kecil"),
    (foto(((34, 34, 40), 160, 100, 100)), "gelap"),
])
def test_a_photo_that_is_not_one_clear_large_face_is_refused_with_a_reason(layanan, isi, alasan):
    o = layanan.tambah_orang(1, "Budi", "7A")
    with pytest.raises(CloudError, match=alasan):
        layanan.tambah_foto(o["id"], jpeg(isi))
    assert layanan.orang(o["id"])["foto"] == 0


def test_a_blurry_photo_is_refused_and_a_small_face_in_the_background_is_ignored():
    rata = np.zeros((400, 400, 3), np.uint8)
    rata[100:260, 100:260] = MERAH                                             # tanpa tekstur: buram
    w = Wajah((100, 100, 160, 160), np.zeros(4, np.float32), 0.99)
    assert "buram" in cek_mutu(rata, [w])[1]
    tajam = foto((MERAH, 160, 100, 100))
    latar = Wajah((10, 10, 40, 40), np.zeros(4, np.float32), 0.9)
    assert cek_mutu(tajam, [w, latar])[0] is w


def test_one_photo_is_stored_privately_with_its_artificial_variations(layanan, tmp_path):
    o = daftar(layanan, 1, "Budi", "7A", MERAH)
    assert o["foto"] == 1
    with layanan.toko._lock:
        sumber = [r[0] for r in layanan.toko._db.execute("SELECT sumber FROM wajah_ciri WHERE orang_id = ?", (o["id"],))]
    assert sumber.count("foto") == 1 and sumber.count("variasi") == len(variasi(np.zeros((112, 112, 3), np.uint8))) == 5
    berkas = tmp_path / "wajah" / "1" / str(o["id"]) / "1.jpg"
    assert berkas.is_file() and layanan.foto(o["id"], 1) == berkas.read_bytes() and layanan.foto(o["id"], 2) is None
    if os.name != "nt":
        assert berkas.stat().st_mode & 0o777 == 0o600
    for _ in range(MAKS_FOTO - 1):
        layanan.tambah_foto(o["id"], jpeg(foto((MERAH, 160, 100, 100))))
    with pytest.raises(CloudError, match="Paling banyak"):
        layanan.tambah_foto(o["id"], jpeg(foto((MERAH, 160, 100, 100))))


def test_a_registered_face_is_named_in_a_camera_frame_and_a_stranger_is_not(layanan):
    daftar(layanan, 1, "Budi", "7A", MERAH)
    daftar(layanan, 1, "Sari", "7B", HIJAU)
    hasil = layanan.kenali_gambar([1], foto((MERAH, 40, 30, 30), (BIRU, 40, 200, 200)))
    nama = {k.nama for k in hasil}
    assert nama == {"Budi", ""} and all(k.skor < AMBANG_KENAL for k in hasil if not k.nama)
    assert layanan.kenali_gambar([1], foto((MERAH, 20, 30, 30))) == []                 # terlalu kecil untuk dicoba


def test_faces_are_shared_within_a_group_but_never_across_unrelated_accounts(layanan):
    daftar(layanan, 2, "Andi", "8C", MERAH)
    gambar = foto((MERAH, 60, 30, 30))
    assert [k.nama for k in layanan.kenali_gambar([1], gambar)] == []                  # akun 1 tidak punya data wajah sama sekali
    daftar(layanan, 1, "Sari", "7B", HIJAU)
    assert [k.nama for k in layanan.kenali_gambar([1], gambar)] == [""]
    assert [k.nama for k in layanan.kenali_gambar([1, 2], gambar)] == ["Andi"]         # satu grup


def test_two_look_alike_people_are_not_named_because_a_wrong_name_is_worse_than_none(layanan):
    daftar(layanan, 1, "Budi", "7A", MERAH)
    daftar(layanan, 1, "Bayu", "7A", (42, 42, 196))
    assert [k.nama for k in layanan.kenali_gambar([1], foto((MERAH, 60, 30, 30)))] == [""]


def test_very_confident_live_matches_grow_the_gallery_slowly_and_up_to_a_cap(layanan):
    o = daftar(layanan, 1, "Budi", "7A", MERAH)
    daftar(layanan, 1, "Sari", "7B", HIJAU)
    gambar = foto((MERAH, 60, 30, 30))
    for _ in range(3):
        layanan.kenali_gambar([1], gambar)
    assert layanan.orang(o["id"])["live"] == 1                                       # sekali per jam
    for _ in range(MAKS_LIVE + 3):
        layanan.jam[0] += JEDA_TUMBUH_S
        layanan.kenali_gambar([1], gambar)
    assert layanan.orang(o["id"])["live"] == MAKS_LIVE
    layanan.kenali_gambar([1], gambar, tumbuh=False)


def test_deleting_a_person_removes_photos_and_recognition_at_once(layanan, tmp_path):
    o = daftar(layanan, 1, "Budi", "7A", MERAH)
    daftar(layanan, 1, "Sari", "7B", HIJAU)
    assert layanan.kenali_gambar([1], foto((MERAH, 60, 30, 30)))[0].nama == "Budi"
    assert layanan.hapus_orang(o["id"]) and not layanan.hapus_orang(o["id"])
    assert not (tmp_path / "wajah" / "1" / str(o["id"])).exists()
    assert layanan.kenali_gambar([1], foto((MERAH, 60, 30, 30)))[0].nama == ""
    assert [x["nama"] for x in layanan.daftar(1)] == ["Sari"]


def kerangka(cx, cy, kepala=True):
    kp = [[cx, cy], [cx - 8, cy - 4], [cx + 8, cy - 4], [cx - 14, cy], [cx + 14, cy]] + [[cx, cy + 40 + 10 * j] for j in range(12)]
    conf = ([0.9] * 5 if kepala else [0.1] * 5) + [0.9] * 12
    return kp, conf


def test_clicking_a_person_names_the_face_at_their_head(layanan):
    daftar(layanan, 1, "Budi", "7A", MERAH)
    daftar(layanan, 1, "Sari", "7B", HIJAU)
    gambar = jpeg(foto((MERAH, 40, 60, 60), (HIJAU, 40, 250, 60)))
    hasil, alasan = layanan.kenali_orang([1], gambar, *kerangka(270, 80))
    assert (hasil.nama, hasil.kelas, alasan) == ("Sari", "7B", "")
    hasil, alasan = layanan.kenali_orang([1], gambar, *kerangka(270, 80, kepala=False))
    assert hasil is None and "Kepalanya tidak terlihat" in alasan
    hasil, alasan = layanan.kenali_orang([2], gambar, *kerangka(270, 80))
    assert hasil is None and "Belum ada data wajah" in alasan


def test_an_event_lists_the_names_seen_around_it_most_certain_first(layanan):
    daftar(layanan, 1, "Budi", "7A", MERAH)
    daftar(layanan, 1, "Sari", "", HIJAU)
    frames = [jpeg(foto((MERAH, 40, 30, 30)))] * 3 + [jpeg(foto((MERAH, 40, 30, 30), (HIJAU, 40, 200, 200)))]
    assert set(layanan.kenali_kejadian([1], frames)) == {"Budi (7A)", "Sari"}
    assert layanan.kenali_kejadian([2], frames) == []


def test_names_and_classes_are_validated(layanan):
    with pytest.raises(CloudError):
        layanan.tambah_orang(1, "  ", "7A")
    with pytest.raises(CloudError):
        layanan.tambah_orang(1, "<b>x</b>", "7A")
    with pytest.raises(CloudError):
        layanan.tambah_orang(99, "Budi", "7A")
    assert layanan.tambah_orang(1, "  Budi   Santoso ", " 7A ")["nama"] == "Budi Santoso"


def test_without_model_files_the_feature_is_off_and_says_so(tmp_path):
    toko = Toko(tmp_path / "w.db")
    toko.daftar_sekolah("SMP 29", "a@b.id", SANDI)
    lw = LayananWajah(toko, tmp_path / "wajah", MesinOpenCV(tmp_path / "tidak-ada"))
    assert not lw.tersedia
    o = lw.tambah_orang(1, "Budi", "7A")
    with pytest.raises(CloudError, match="belum terpasang"):
        lw.tambah_foto(o["id"], b"x")
    assert lw.kenali_orang([1], b"x", [], [])[1].startswith("Model wajah belum terpasang")
    assert lw.kenali_kejadian([1], [b"x"]) == []
    toko.tutup()


MODEL_ASLI = MesinOpenCV(os.path.join(os.path.dirname(__file__), "..", "models", "wajah"))


@pytest.mark.skipif(not MODEL_ASLI.tersedia, reason="berkas model YuNet/SFace tidak ada (diunduh Dockerfile)")
def test_the_real_opencv_models_load_find_no_face_in_an_empty_frame_and_give_128_unit_features():
    assert MODEL_ASLI.deteksi(np.full((540, 960, 3), 128, np.uint8)) == []
    v = MODEL_ASLI.ciri(np.random.default_rng(1).integers(0, 255, (112, 112, 3), dtype=np.uint8))
    assert v.shape == (128,) and abs(float(np.linalg.norm(v)) - 1.0) < 1e-4

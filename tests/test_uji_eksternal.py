"""Pengunduh XD-Violence dan uji eksternal: pemilihan klip, label, selang keyakinan, AUC, ringkasan (bagian murni; tanpa jaringan dan tanpa YOLO)."""
from latih.uji_eksternal import auc, kumpulkan, ringkas, wilson
from latih.unduh_xd import kode_label, nama_aman, pilih


def berkas(nama, mb=10):
    return {"rfilename": f"data/video/1-1004/{nama}", "size": int(mb * 1e6)}


def test_kode_label_dan_kelas():
    assert kode_label("Film__#00-01_00-02_label_B1-0-0.mp4") == "B1-0-0"
    assert kode_label("Film__#00-01_00-02_label_A.mp4") == "A"
    assert kode_label("tanpa_label.mp4") is None


def test_pilih_hanya_fighting_murni_dan_normal_deterministik_dan_membatasi_ukuran():
    daftar = ([berkas(f"f{i}_label_B1-0-0.mp4") for i in range(10)] + [berkas(f"n{i}_label_A.mp4") for i in range(10)]
              + [berkas("tembak_label_B2-0-0.mp4"), berkas("campur_label_B1-B2-0.mp4"), berkas("rusuh_label_B4-0-0.mp4"),
                 berkas("besar_label_B1-0-0.mp4", mb=500), berkas("nol_label_A.mp4", mb=0)])
    a = pilih(daftar, 4, 3, seed=7)
    assert a == pilih(daftar, 4, 3, seed=7) and a != pilih(daftar, 4, 3, seed=8)
    assert [k for _, k, _ in a].count("kekerasan") == 4 and [k for _, k, _ in a].count("normal") == 3
    nama = [j for j, _, _ in a]
    assert not any(x in j for j in nama for x in ("tembak", "campur", "rusuh", "besar", "nol"))
    assert len(pilih(daftar, 100, 100)) == 20                                   # tidak melebihi yang ada


def test_nama_aman_menghapus_karakter_aneh():
    assert nama_aman("data/video/x/Film #1 (2018)__label_A.mp4") == "Film_1_2018___label_A.mp4"
    assert "/" not in nama_aman("a/b/../../etc/passwd") and nama_aman("a/b/../../etc/passwd") == "passwd"


def test_wilson_dan_auc():
    lo, hi = wilson(8, 10)
    assert 0.4 < lo < 0.8 < hi < 1.0
    assert wilson(0, 0) == (0.0, 0.0) and wilson(10, 10)[1] == 1.0
    assert auc([0.9, 0.8], [0.1, 0.2]) == 1.0 and auc([0.1], [0.9]) == 0.0 and auc([0.5], [0.5]) == 0.5
    assert auc([], [0.1]) is None


def test_ringkas_menghitung_recall_salah_alarm_dan_auc():
    baris = [{"kekerasan": True, "alarm_kekerasan": True, "alarm_jatuh": False, "skor_maks": 0.9},
             {"kekerasan": True, "alarm_kekerasan": False, "alarm_jatuh": False, "skor_maks": 0.0},
             {"kekerasan": False, "alarm_kekerasan": False, "alarm_jatuh": True, "skor_maks": 0.2},
             {"kekerasan": False, "alarm_kekerasan": True, "alarm_jatuh": False, "skor_maks": 0.8},
             {"kekerasan": False, "alarm_kekerasan": False, "alarm_jatuh": False, "skor_maks": 0.1}]
    r = ringkas(baris)
    assert (r["klip_kekerasan"], r["klip_normal"]) == (2, 3)
    assert r["recall"] == 0.5 and r["salah_alarm"] == round(1 / 3, 3)
    assert r["tanpa_pasangan_kekerasan"] == 1 and r["alarm_jatuh_pada_klip_normal"] == 1
    assert 0 < r["auc"] < 1


def test_kumpulkan_membaca_dua_subfolder(tmp_path):
    (tmp_path / "kekerasan").mkdir(); (tmp_path / "normal").mkdir()
    (tmp_path / "kekerasan" / "a.mp4").write_bytes(b"x"); (tmp_path / "normal" / "b.avi").write_bytes(b"x"); (tmp_path / "normal" / "c.txt").write_text("x")
    assert [(p.name, k) for p, k in kumpulkan(tmp_path)] == [("a.mp4", True), ("b.avi", False)]
    assert kumpulkan(tmp_path / "tidak-ada") == []

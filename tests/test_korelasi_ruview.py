"""Alat korelasi kamera dan RuView: AUC, pemasangan waktu, dan ringkasan per fase (bagian murni; tanpa jaringan dan tanpa YOLO)."""
from latih.korelasi_ruview import analisis, auc, pasangkan


def rv(t, fase, energi=1.0, hadir=False, gerak=False, orang=0, skor=None):
    return {"t": t, "fase": fase, "energi": energi, "skor_hadir": energi if skor is None else skor, "hadir": hadir, "gerak": gerak, "orang": orang}


def test_auc_dasar():
    assert auc([3, 4], [1, 2]) == 1.0 and auc([1], [3]) == 0.0 and auc([2], [2]) == 0.5 and auc([], [1]) is None


def test_pasangkan_memakai_paket_terdekat_dan_membuang_yang_terlalu_jauh():
    paket = [rv(10.0, "a"), rv(20.0, "a")]
    kam = [{"t": 10.4, "n": 1}, {"t": 15.0, "n": 0}, {"t": 19.0, "n": 2}]
    hasil = pasangkan(kam, paket)
    assert [(k["n"], p["t"]) for k, p in hasil] == [(1, 10.0), (2, 20.0)]            # 15.0 berjarak 5 dtk dari keduanya: dibuang
    assert pasangkan(kam, []) == []


def test_analisis_membedakan_sinyal_yang_berguna_dari_yang_tidak():
    data = ([rv(t, "kosong", energi=1.0 + (t % 2) * 0.1) for t in range(30)] + [rv(100 + t, "diam", energi=1.1) for t in range(30)]
            + [rv(200 + t, "jalan", energi=9.0 + (t % 3), hadir=True, gerak=True, orang=1) for t in range(30)])
    kam = [{"t": 5.0, "n": 0, "fase": "kosong"}, {"t": 15.0, "n": 0, "fase": "kosong"}, {"t": 205.0, "n": 1, "fase": "jalan"}, {"t": 215.0, "n": 2, "fase": "jalan"}]
    h = analisis(data, kam)
    assert h["auc_menurut_aba_aba"]["jalan_vs_kosong"]["energi"] == 1.0                    # sinyal yang bagus terbaca bagus
    assert h["auc_menurut_aba_aba"]["diam_vs_kosong"]["energi"] < 0.9                      # orang diam hampir tak terlihat
    assert h["per_fase"]["jalan"]["persen_hadir"] == 100.0 and h["per_fase"]["kosong"]["persen_hadir"] == 0.0
    assert h["sampel_kamera_ada_orang"] == 2 and h["sampel_kamera_kosong"] == 2 and h["auc_menurut_kamera"]["energi"] == 1.0
    assert h["korelasi_jumlah_orang_kamera_vs_energi"] > 0.7


def test_analisis_sinyal_acak_hasilnya_sekitar_tebakan_dan_tanpa_variasi_kamera_tidak_meledak():
    import random
    acak = random.Random(1)
    data = [rv(t, f, energi=acak.random() * 10) for f in ("kosong", "jalan") for t in range(60)]
    h = analisis(data, [])
    assert 0.3 < h["auc_menurut_aba_aba"]["jalan_vs_kosong"]["energi"] < 0.7
    assert h["auc_menurut_kamera"] == {} and h["sampel_kamera"] == 0
    # kamera selalu melihat orang: AUC tidak bisa dihitung, dan itu dikatakan, bukan dikarang
    h2 = analisis(data, [{"t": 5.0, "n": 1, "fase": "kosong"}, {"t": 70.0, "n": 1, "fase": "jalan"}])
    assert h2["auc_menurut_kamera"] == {} and "korelasi_jumlah_orang_kamera_vs_energi" not in h2

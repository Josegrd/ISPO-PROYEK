"""Router penyedia AI, AI penentu bertingkat, pindai berkala, alarm dari AI, dan bahan latih."""
import gzip
import json
import time

import cv2
import httpx
import numpy as np
import pytest

from cloud.ai_cloud import AiCloud
from cloud.ai_penentu import Penentu, parse_kerumunan, parse_pindai, ukuran_kerumunan
from cloud.ai_router import Penyedia, Router, SemuaGagal
from cloud.data_latih import DataLatih
from cloud.sesi_kamera import buat_riwayat
from cloud.store import Toko
from sahabat.config import Config
from sahabat.engine import Engine

SANDI = "sandi-panjang-1"
PENGATURAN = {"samarkan_klip": False, "unggah_klip": True, "retensi_hari": 30}


class Palsu:
    """Pengganti ai_penilai.panggil: jawaban per url, bisa berupa daftar (berurutan) atau galat."""

    def __init__(self, per_url):
        self.per_url, self.panggilan = per_url, []

    def __call__(self, model, content, kunci, url, timeout=20.0):
        self.panggilan.append({"url": url, "model": model, "kunci": kunci,
                               "teks": " ".join(c.get("text", "") for c in content if c.get("type") == "text"),
                               "gambar": sum(c.get("type") == "image_url" for c in content),
                               "detail": [c["image_url"].get("detail") for c in content if c.get("type") == "image_url"]})
        isi = self.per_url[url]
        if isinstance(isi, list):
            isi = isi.pop(0) if len(isi) > 1 else isi[0]
        if isinstance(isi, Exception):
            raise isi
        return json.dumps(isi), 100, 20, 0.5


def dua_penyedia(palsu):
    return Router([Penyedia("sumopod", "u-sumo", "k1", "cepat-1"), Penyedia("openai", "u-oa", "k2", "cepat-2", "kuat-2")], panggil=palsu)


# ------------------------------------------------------------------------------------------ router
def test_router_moves_to_the_next_provider_when_one_fails_and_rests_a_failing_provider():
    palsu = Palsu({"u-sumo": httpx.ConnectError("mati"), "u-oa": {"kejadian": "bukan", "keyakinan": 0.9, "alasan": "x"}})
    r = dua_penyedia(palsu)
    for _ in range(3):
        assert r.panggil([{"type": "text", "text": "?"}]).penyedia == "openai"
    st = {x["nama"]: x for x in r.status()}
    assert st["sumopod"]["galat"] == 3 and st["sumopod"]["istirahat_s"] > 0
    palsu.panggilan.clear()
    r.panggil([{"type": "text", "text": "?"}])
    assert [p["url"] for p in palsu.panggilan] == ["u-oa"]                # yang sedang istirahat tidak dicoba
    assert "k1" not in json.dumps(r.status()) and "k2" not in json.dumps(r.status())


def test_router_raises_when_every_provider_fails_or_none_is_configured():
    with pytest.raises(SemuaGagal):
        dua_penyedia(Palsu({"u-sumo": ValueError("x"), "u-oa": httpx.ReadTimeout("x")})).panggil([])
    with pytest.raises(SemuaGagal):
        Router([]).panggil([])


def test_router_reads_providers_and_order_from_the_environment_and_skips_missing_keys():
    r = Router.dari_env({"SAHABAT_AI_KEY": "s", "SAHABAT_OPENAI_KEY": "o", "SAHABAT_QWEN_KEY": " ",
                         "SAHABAT_AI_URUTAN": "openai, sumopod, qwen, entah"})
    assert [p.nama for p in r.penyedia] == ["openai", "sumopod"]
    assert r.penyedia[0].url == "https://api.openai.com/v1" and r.penyedia[0].model("kuat") == "gpt-4.1"
    q = Router.dari_env({"SAHABAT_QWEN_KEY": "q"})
    assert q.penyedia[0].nama == "qwen" and "dashscope" in q.penyedia[0].url
    assert not Router.dari_env({}).ada


def test_ai_cloud_needs_at_least_one_provider_key(tmp_path):
    t = Toko(tmp_path / "a.db")
    assert AiCloud.dari_env(t, {}) is None
    ai = AiCloud.dari_env(t, {"SAHABAT_OPENAI_KEY": "o"})
    assert ai is not None and ai.model == "gpt-4.1-mini"
    t.tutup()


# ------------------------------------------------------------------------------------------ penentu
@pytest.fixture
def sekolah(tmp_path):
    toko = Toko(tmp_path / "ai.db")
    toko.daftar_sekolah("SMP 29", "a@b.id", SANDI)
    toko.atur_ai(1, True)
    riwayat = buat_riwayat(tmp_path / "klip", PENGATURAN)
    yield toko, riwayat, tmp_path
    riwayat.close()
    toko.tutup()


def orang(i, cx, cy=45.0):
    kp = [[cx + (j % 3) * 2.0, cy - 30 + j * 4.0] for j in range(17)]
    return {"id": i, "kp": kp, "conf": [0.9] * 17, "warna": "green", "label": f"#{i}"}


def jpeg():
    gambar = np.zeros((90, 160, 3), np.uint8)
    gambar[:, ::4] = 255
    return cv2.imencode(".jpg", gambar)[1].tobytes()


def isi_cincin(riwayat, t0, n, gerak=True, skor=0.0, jumlah=2):
    for k in range(n):
        dx = 6.0 * k if gerak else 0.0
        o = [orang(1, 40 + dx), orang(2, 110 - dx)][:jumlah]
        riwayat.frame(t0 + k * 0.1, jpeg(), kamera="", overlay={"orang": o, "ukuran": [160, 90], "skor": {"kekerasan": skor}})


def tunggu(fungsi, batas=10.0):
    mulai = time.monotonic()
    while time.monotonic() - mulai < batas:
        hasil = fungsi()
        if hasil:
            return hasil
        time.sleep(0.05)
    return None


def penentu(toko, riwayat, palsu, tmp_path):
    ai = AiCloud(toko, router=dua_penyedia(palsu), data_latih=DataLatih(toko, tmp_path / "latih"))
    return ai.untuk(1, riwayat)


def test_scanning_two_moving_people_lets_the_ai_raise_an_alarm_after_a_second_opinion(sekolah):
    toko, riwayat, tmp_path = sekolah
    palsu = Palsu({"u-sumo": {"kejadian": "kekerasan", "keyakinan": 0.8, "alasan": "memukul"},
                   "u-oa": {"kejadian": "kekerasan", "keyakinan": 0.9, "alasan": "menendang"}})
    v = penentu(toko, riwayat, palsu, tmp_path)
    t0 = time.monotonic() - 4.0
    isi_cincin(riwayat, t0, 30)
    for k in range(10):
        v.amati(t0 + 1.0 + k * 0.1, "", False)
    alarm = tunggu(v.ambil_alarm)
    assert alarm and alarm[0]["jenis"] == "kekerasan" and alarm[0]["keyakinan"] == 0.9 and alarm[0]["model"] == "openai/kuat-2"
    assert [p["url"] for p in palsu.panggilan] == ["u-sumo", "u-oa"]          # cepat dulu, konfirmasi di penyedia lain
    assert all(1 <= p["gambar"] <= 4 and set(p["detail"]) == {"low"} for p in palsu.panggilan)
    baris = tunggu(lambda: toko.ringkasan_ai(0)["jumlah"])
    r = toko.ringkasan_ai(0)
    assert baris == 1 and r["ai_saja"] == 1 and r["per_pemicu"] == {"pindai": 1} and r["token_masuk"] == 200
    berkas = list((tmp_path / "latih" / "1").glob("*.jsonl.gz"))
    data = json.loads(gzip.open(berkas[0], "rt", encoding="utf-8").read().splitlines()[0])
    assert data["ai"] == "kekerasan" and data["kita"] == "bukan" and len(data["pose"]) >= 5
    assert data["pose"][0]["orang"][0]["kp"] and "jpeg" not in json.dumps(data)          # kerangka saja, tanpa gambar
    v.tutup()


def test_a_confident_no_from_the_cheap_model_needs_no_second_call_and_raises_nothing(sekolah):
    toko, riwayat, tmp_path = sekolah
    palsu = Palsu({"u-sumo": {"kejadian": "bukan", "keyakinan": 0.95, "alasan": "bercanda"}, "u-oa": {"kejadian": "kekerasan"}})
    v = penentu(toko, riwayat, palsu, tmp_path)
    t0 = time.monotonic() - 4.0
    isi_cincin(riwayat, t0, 30)
    for k in range(10):
        v.amati(t0 + 1.0 + k * 0.1, "", False)
    assert tunggu(lambda: toko.ringkasan_ai(0)["jumlah"])
    assert v.ambil_alarm() == [] and [p["url"] for p in palsu.panggilan] == ["u-sumo"]
    assert toko.ringkasan_ai(0)["cocok"] == 1
    v.tutup()


@pytest.mark.parametrize("keadaan", ["ragu", "catat", "satu_orang", "diam", "alarm_aktif"])
def test_nothing_is_scanned_outside_full_mode_or_without_two_moving_people(sekolah, keadaan):
    toko, riwayat, tmp_path = sekolah
    palsu = Palsu({"u-sumo": {"kejadian": "kekerasan", "keyakinan": 0.9}, "u-oa": {"kejadian": "kekerasan", "keyakinan": 0.9}})
    if keadaan in ("ragu", "catat"):
        toko.atur_ai_mode(1, keadaan)
    v = penentu(toko, riwayat, palsu, tmp_path)
    t0 = time.monotonic() - 4.0
    isi_cincin(riwayat, t0, 30, gerak=keadaan != "diam", jumlah=1 if keadaan == "satu_orang" else 2)
    for k in range(10):
        v.amati(t0 + 1.0 + k * 0.1, "", keadaan == "alarm_aktif")
    time.sleep(0.5)
    assert palsu.panggilan == [] and v.ambil_alarm() == []
    v.tutup()


def test_a_rising_score_from_our_model_is_scanned_even_when_people_stand_still(sekolah):
    toko, riwayat, tmp_path = sekolah
    palsu = Palsu({"u-sumo": {"kejadian": "bukan", "keyakinan": 0.9}, "u-oa": {"kejadian": "bukan", "keyakinan": 0.9}})
    v = penentu(toko, riwayat, palsu, tmp_path)
    t0 = time.monotonic() - 4.0
    isi_cincin(riwayat, t0, 30, gerak=False, skor=0.45)
    v.amati(t0 + 2.0, "", False)
    assert tunggu(lambda: toko.ringkasan_ai(0)["per_pemicu"]) == {"calon": 1}
    v.tutup()


def test_our_models_alarm_is_held_and_judged_and_every_provider_down_means_it_sounds(sekolah):
    toko, riwayat, tmp_path = sekolah
    v = penentu(toko, riwayat, Palsu({"u-sumo": httpx.ConnectError("x"), "u-oa": httpx.ConnectError("x")}), tmp_path)
    assert v.menahan is True and v.siap_menerima()
    t0 = time.monotonic() - 3.0
    isi_cincin(riwayat, t0 - 1.0, 40)
    assert v.ajukan(7, "", t0)
    hasil = tunggu(v.selesai)
    assert hasil[0].key == 7 and hasil[0].jawaban.kejadian == "galat"      # Engine: galat = alarm tetap berbunyi
    assert toko.ringkasan_ai(0)["jumlah"] == 0                              # tanpa jawaban AI tidak ada bahan latih
    v.tutup()


def test_an_uncertain_cheap_answer_on_our_alarm_is_settled_by_the_strong_model(sekolah):
    toko, riwayat, tmp_path = sekolah
    palsu = Palsu({"u-sumo": {"kejadian": "tidak_yakin", "keyakinan": 0.4}, "u-oa": {"kejadian": "bukan", "keyakinan": 0.92,
                                                                                    "alasan": "tos"}})
    v = penentu(toko, riwayat, palsu, tmp_path)
    t0 = time.monotonic() - 3.0
    isi_cincin(riwayat, t0 - 1.0, 40, skor=0.9)
    assert v.ajukan(1, "", t0)
    hasil = tunggu(v.selesai)
    assert hasil[0].jawaban.kejadian == "bukan" and hasil[0].model == "openai/kuat-2"
    r = toko.ringkasan_ai(0)
    assert r["kita_saja"] == 1 and r["per_pemicu"] == {"alarm_kita": 1}
    v.tutup()


def test_parse_scan_answer_accepts_fall_and_rejects_anything_else():
    assert parse_pindai('{"kejadian": "jatuh", "keyakinan": 2}') == ("jatuh", 1.0, "")
    assert parse_pindai("tidak tahu")[0] == "tidak_yakin"
    assert parse_pindai('{"kejadian": "aman"}')[0] == "tidak_yakin"


# ------------------------------------------------------------------------------------------ alarm dari AI di mesin
class PoseKosong:
    def detect(self, frame):
        return []


def test_an_ai_alarm_sounds_at_once_is_logged_with_its_reason_and_does_not_stack(sekolah):
    toko, riwayat, _ = sekolah
    e = Engine(Config(), None, PoseKosong(), riwayat=riwayat)
    frame = np.zeros((90, 160, 3), np.uint8)
    e.step(1.0, frame)
    assert e.tambah_alarm(1.1, "violence", {"kejadian": "kekerasan", "keyakinan": 0.9, "alasan": "memukul", "model": "openai/x"})
    assert not e.tambah_alarm(1.2, "fall", {"kejadian": "jatuh"})                 # sudah ada alarm yang belum diperiksa
    snap = e.step(1.3, frame)
    assert snap.bar == "kekerasan" and snap.alarm_seq == 1
    item = riwayat.list()[0]
    assert item["jenis"] == "kekerasan" and item["sumber"] == "ai" and item["ai"]["alasan"] == "memukul"
    assert not e.tambah_alarm(1.4, "entah")


# ------------------------------------------------------------------------------------------ panel superadmin
def test_superadmin_sees_providers_without_keys_and_sets_the_ai_mode_per_account(tmp_path):
    from fastapi.testclient import TestClient
    from cloud.app import create_app

    t = Toko(tmp_path / "s.db")
    t.daftar_sekolah("Pusat", "super@b.id", SANDI)
    t.daftar_sekolah("Kelas 7A", "a@b.id", SANDI)
    t.jadikan_superadmin("super@b.id")
    t.catat_penilaian_ai(2, "", time.time(), "pindai", "bukan", 0.1, "kekerasan", 0.9, "openai", "m", 2, 1.5, 100, 10)
    ai = AiCloud(t, router=dua_penyedia(Palsu({})), data_latih=DataLatih(t, tmp_path / "latih"))
    with TestClient(create_app(t, ai_cloud=ai)) as c:
        sup = {"Authorization": "Bearer " + c.post("/api/masuk", json={"email": "super@b.id", "sandi": SANDI}).json()["token"]}
        biasa = {"Authorization": "Bearer " + c.post("/api/masuk", json={"email": "a@b.id", "sandi": SANDI}).json()["token"]}
        d = c.get("/api/super", headers=sup).json()
        assert [p["nama"] for p in d["ai"]["penyedia"]] == ["sumopod", "openai"] and "k1" not in json.dumps(d)
        assert d["ai"]["pekan"]["ai_saja"] == 1 and d["akun"][1]["ai_mode"] == "penuh"
        assert c.post("/api/super/akun/2/ai", json={"mode": "ragu"}, headers=biasa).status_code == 403
        assert c.post("/api/super/akun/2/ai", json={"mode": "entah"}, headers=sup).status_code == 400
        assert c.post("/api/super/akun/2/ai", json={"mode": "ragu"}, headers=sup).json()["akun"][1]["ai_mode"] == "ragu"
        assert t.ai_mode(2) == "ragu"
    t.tutup()


def test_a_camera_session_feeds_the_decider_each_frame_and_sounds_and_stores_its_alarm(sekolah):
    from cloud.sesi_kamera import SesiKamera

    toko, riwayat, _ = sekolah

    class AiTiruan:
        menahan = False

        def __init__(self):
            self.diamati, self.alarm = [], [{"jenis": "jatuh", "kejadian": "jatuh", "keyakinan": 0.9, "alasan": "terbaring",
                                            "model": "openai/x"}]

        def amati(self, t, kamera, alarm_aktif):
            self.diamati.append((t, kamera, alarm_aktif))

        def ambil_alarm(self):
            out, self.alarm = self.alarm, []
            return out

        def siap_menerima(self):
            return False

        def ajukan(self, *a):
            return False

        def selesai(self):
            return []

    jam = [100.0]
    mesin = Engine(Config(), None, PoseKosong(), riwayat=riwayat)
    mesin.ai = AiTiruan()
    sesi = SesiKamera(mesin, riwayat, toko, toko.perangkat_browser(1), clock=lambda: jam[0])
    sesi.proses(jpeg())
    jam[0] += 0.5
    st = sesi.proses(jpeg())
    assert len(mesin.ai.diamati) == 2 and mesin.ai.diamati[1][2] is True        # alarm dari AI sudah aktif: tidak dipindai lagi
    assert st["bar"] == "jatuh"
    kejadian = toko.daftar_kejadian(1)
    assert riwayat.list()[0]["sumber"] == "ai"
    assert kejadian[0]["jenis"] == "jatuh" and kejadian[0]["sumber"] == "ai"         # masuk tabel kejadian (dan WhatsApp)


# ------------------------------------------------------------------------------------------ kerumunan
class Segera:
    """Pengganti kolam pekerja: pindai dijalankan langsung, supaya urutan pindai bisa diuji tanpa menunggu."""

    def submit(self, f, *a):
        f(*a)

    def shutdown(self, *a, **k):
        pass


def kumpul(riwayat, v, t0, detik, xs, langkah=0.5):
    """Orang berdiri diam di posisi xs selama `detik`; tiap frame masuk Riwayat lalu diamati penentu."""
    k = 0
    while k * langkah < detik:
        t = t0 + k * langkah
        riwayat.frame(t, jpeg(), kamera="", overlay={"orang": [orang(i + 1, x) for i, x in enumerate(xs)], "ukuran": [160, 90],
                                                     "skor": {"kekerasan": 0.0}})
        v.amati(t, "", False)
        k += 1
    return t0 + k * langkah


RAPAT = [40, 55, 70, 85]                     # tinggi badan 64: semua dalam satu tinggi badan dari orang kedua
TERSEBAR = [10, 120, 250, 380]


def test_crowd_size_counts_people_around_one_person_of_similar_size():
    assert ukuran_kerumunan([(x, 45, 64) for x in RAPAT]) == 4
    assert ukuran_kerumunan([(x, 45, 64) for x in TERSEBAR]) == 1
    assert ukuran_kerumunan([(50, 45, 64), (60, 45, 64), (70, 45, 64), (55, 40, 20), (65, 40, 20)]) == 3   # orang jauh di belakang
    assert ukuran_kerumunan([]) == 0


def test_four_people_staying_together_are_asked_the_crowd_question_and_can_sound_a_crowd_alarm(sekolah):
    toko, riwayat, tmp_path = sekolah
    palsu = Palsu({"u-sumo": {"kejadian": "kerumunan", "keyakinan": 0.8, "alasan": "dikepung"},
                   "u-oa": {"kejadian": "kerumunan", "keyakinan": 0.85, "alasan": "satu siswa dipojokkan"}})
    v = penentu(toko, riwayat, palsu, tmp_path)
    v._pool = Segera()
    t0 = time.monotonic() - 30.0
    kumpul(riwayat, v, t0, 3.5, RAPAT)
    assert palsu.panggilan == []                                                 # belum 4 detik
    kumpul(riwayat, v, t0 + 3.5, 1.0, RAPAT)
    alarm = v.ambil_alarm()
    assert [a["jenis"] for a in alarm] == ["kerumunan"] and alarm[0]["pemicu"] == "kerumunan" and alarm[0]["keyakinan"] == 0.85
    assert "PERUNDUNGAN BERKELOMPOK" in palsu.panggilan[0]["teks"] and len(palsu.panggilan) == 2
    r = toko.ringkasan_ai(0)
    assert r["kerumunan"] == {"kerumunan": 1} and r["tegas"] == 0 and r["ai_saja"] == 0     # bukan pertanyaan model kita
    v.tutup()


def test_a_crowd_that_stays_is_scanned_less_and_less_until_it_breaks_up(sekolah):
    toko, riwayat, tmp_path = sekolah
    palsu = Palsu({"u-sumo": {"kejadian": "bukan", "keyakinan": 0.9, "alasan": "belajar kelompok"}, "u-oa": {"kejadian": "bukan"}})
    v = penentu(toko, riwayat, palsu, tmp_path)
    v._pool = Segera()
    t0 = time.monotonic() - 1000.0
    def kerumunan():
        return sum("PERUNDUNGAN BERKELOMPOK" in p["teks"] for p in palsu.panggilan)

    t = kumpul(riwayat, v, t0, 300.0, RAPAT)                                    # dipindai pada detik 4, 64, dan 184
    assert kerumunan() == 3 == len(palsu.panggilan)
    t = kumpul(riwayat, v, t, 12.0, TERSEBAR)                                   # bubar (perpindahannya memicu pindai gerak biasa)
    kumpul(riwayat, v, t, 5.0, RAPAT)                                           # berkumpul lagi: jeda kembali pendek
    assert kerumunan() == 4 and v.ambil_alarm() == []
    assert toko.ringkasan_ai(0)["kerumunan"] == {"bukan": 4}
    v.tutup()


@pytest.mark.parametrize("keadaan", ["ragu", "tersebar", "tiga_orang"])
def test_no_crowd_scan_outside_full_mode_or_without_four_people_together(sekolah, keadaan):
    toko, riwayat, tmp_path = sekolah
    palsu = Palsu({"u-sumo": {"kejadian": "kerumunan", "keyakinan": 0.9}, "u-oa": {"kejadian": "kerumunan", "keyakinan": 0.9}})
    if keadaan == "ragu":
        toko.atur_ai_mode(1, "ragu")
    v = penentu(toko, riwayat, palsu, tmp_path)
    v._pool = Segera()
    xs = {"tersebar": TERSEBAR, "tiga_orang": RAPAT[:3]}.get(keadaan, RAPAT)
    kumpul(riwayat, v, time.monotonic() - 30.0, 10.0, xs)
    assert palsu.panggilan == [] and v.ambil_alarm() == []
    v.tutup()


def test_parse_crowd_answer_accepts_crowd_and_the_scan_labels():
    assert parse_kerumunan('{"kejadian": "kerumunan", "keyakinan": 0.7, "alasan": "dikepung"}') == ("kerumunan", 0.7, "dikepung")
    assert parse_kerumunan('{"kejadian": "kekerasan", "keyakinan": 0.7}')[0] == "kekerasan"
    assert parse_pindai('{"kejadian": "kerumunan"}')[0] == "tidak_yakin"         # pindai biasa tidak mengenal kerumunan


def test_a_crowd_alarm_shows_its_own_text_is_stored_as_a_crowd_and_reaches_whatsapp_as_one(sekolah):
    from cloud.hub import Hub
    from cloud.sesi_kamera import TEKS_KERUMUNAN, SesiKamera

    toko, riwayat, _ = sekolah

    class AiTiruan:
        menahan = False

        def siap_menerima(self):
            return False

        def ajukan(self, *a):
            return False

        def selesai(self):
            return []

        def __init__(self):
            self.alarm = [{"jenis": "kerumunan", "kejadian": "kerumunan", "keyakinan": 0.8, "alasan": "dipojokkan",
                           "model": "sumopod/x", "pemicu": "kerumunan"}]

        def amati(self, t, kamera, alarm_aktif):
            pass

        def ambil_alarm(self):
            out, self.alarm = self.alarm, []
            return out

    jam = [100.0]
    mesin = Engine(Config(), None, PoseKosong(), riwayat=riwayat)
    mesin.ai = AiTiruan()
    sesi = SesiKamera(mesin, riwayat, toko, toko.perangkat_browser(1), clock=lambda: jam[0])
    sesi.proses(jpeg())
    jam[0] += 0.5
    st = sesi.proses(jpeg())
    assert (st["bar"], st["text"], st["jenis_alarm"]) == ("kekerasan", TEKS_KERUMUNAN, "kerumunan")
    assert riwayat.list()[0]["jenis"] == "kerumunan" and toko.daftar_kejadian(1)[0]["jenis"] == "kerumunan"
    wa = []
    hub = Hub(pada_alarm=lambda sid, jenis, nama, t: wa.append(jenis))
    hub.kamera_muncul(1, "k", "Kelas 7A", "browser")
    hub.status(1, "k", st)
    assert wa == ["kerumunan"]

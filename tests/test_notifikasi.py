"""Notifikasi WhatsApp (Fonnte): nomor, jeda per kamera, isi pesan tanpa data pribadi, hak admin, dan alarm dari Hub. Tanpa internet."""
import pytest
from fastapi.testclient import TestClient

from cloud.app import create_app
from cloud.hub import Hub
from cloud.notifikasi import Pemberi
from cloud.store import Toko, normalkan_nomor

UNDANGAN = "undangan-rahasia-sekolah"
SANDI = "sandi-panjang-1"


class Pengirim:
    def __init__(self, hasil=(True, "")):
        self.panggilan, self.hasil = [], hasil

    def __call__(self, token, nomor, pesan):
        self.panggilan.append((token, list(nomor), pesan))
        return self.hasil


class Jam:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def toko(tmp_path):
    t = Toko(tmp_path / "wa.db")
    t.daftar_sekolah("SMP 29", "a@b.id", SANDI)
    t.atur_wa(1, ["081234567890"], True)
    yield t
    t.tutup()


def pemberi(toko, pengirim, jam=None, token="rahasia-token"):
    return Pemberi(toko, token, "https://ispo.osaosi.id", kirim=pengirim, clock=jam or Jam(), jeda_s=60.0, log=lambda *_: None)


@pytest.mark.parametrize("masuk,keluar", [("081234567890", "6281234567890"), ("+62 812-3456-7890", "6281234567890"),
                                          ("8123456789012", "628123456789012"), ("6281234567890", "6281234567890")])
def test_indonesian_phone_numbers_are_normalised(masuk, keluar):
    assert normalkan_nomor(masuk) == keluar


@pytest.mark.parametrize("buruk", ["021123456", "abc", "0812 34", None, 123, "0812345678901234567890", "0812;DROP TABLE"])
def test_things_that_are_not_mobile_numbers_are_refused(buruk):
    assert normalkan_nomor(buruk) is None


def test_numbers_are_saved_normalised_deduplicated_and_capped(toko):
    assert toko.atur_wa(1, ["0812-3456-7890", "+6281234567890", "085511112222"])["nomor"] == ["6281234567890", "6285511112222"]
    from cloud.store import CloudError
    with pytest.raises(CloudError):
        toko.atur_wa(1, ["081234567890"] * 6)
    with pytest.raises(CloudError):
        toko.atur_wa(1, ["bukan nomor"])
    assert toko.wa(1)["nomor"] == ["6281234567890", "6285511112222"]                 # gagal tidak mengubah yang tersimpan


def test_an_old_database_without_the_wa_columns_is_migrated(tmp_path):
    import sqlite3
    jalur = tmp_path / "lama.db"
    db = sqlite3.connect(jalur)
    db.execute("CREATE TABLE sekolah (id INTEGER PRIMARY KEY, nama TEXT NOT NULL, dibuat REAL NOT NULL, unggah_klip INTEGER NOT NULL DEFAULT 0, "
               "samarkan_klip INTEGER NOT NULL DEFAULT 1, retensi_hari INTEGER NOT NULL DEFAULT 30)")
    db.execute("INSERT INTO sekolah (id, nama, dibuat) VALUES (1, 'Lama', 0)")
    db.commit(); db.close()
    t = Toko(jalur)
    assert t.wa(1) == {"nomor": [], "aktif": True}
    t.tutup()


def test_an_alarm_sends_one_message_with_only_the_kind_camera_and_time(toko):
    kirim = Pengirim()
    p = pemberi(toko, kirim)
    assert p.beritahu(1, "kekerasan", "Kelas 7A", 1_700_000_000.0)
    p.tunggu_selesai()
    token, nomor, pesan = kirim.panggilan[0]
    assert token == "rahasia-token" and nomor == ["6281234567890"]
    assert "INDIKASI KEKERASAN" in pesan and "Kelas 7A" in pesan and "WIB" in pesan and "https://ispo.osaosi.id" in pesan
    assert "rahasia-token" not in pesan


def test_the_same_camera_and_kind_is_quiet_for_a_minute_but_other_kinds_still_ring(toko):
    kirim, jam = Pengirim(), Jam()
    p = pemberi(toko, kirim, jam)
    assert p.beritahu(1, "jatuh", "Lorong", 1.0)
    assert not p.beritahu(1, "jatuh", "Lorong", 2.0)                       # satu kejadian panjang tidak menyepam
    assert p.beritahu(1, "kekerasan", "Lorong", 2.0)                       # jenis lain tetap diberi tahu
    assert p.beritahu(1, "jatuh", "Kantin", 2.0)                           # kamera lain tetap diberi tahu
    jam.t += 61
    assert p.beritahu(1, "jatuh", "Lorong", 70.0)                          # setelah jeda, boleh lagi
    p.tunggu_selesai()


def test_nothing_is_sent_without_a_token_numbers_or_when_switched_off(toko):
    kirim = Pengirim()
    assert not pemberi(toko, kirim, token="").beritahu(1, "jatuh", "K", 1.0)
    toko.atur_wa(1, aktif=False)
    assert not pemberi(toko, kirim).beritahu(1, "jatuh", "K", 1.0)
    toko.atur_wa(1, [], True)
    assert not pemberi(toko, kirim).beritahu(1, "jatuh", "K", 1.0)
    assert not pemberi(toko, kirim).beritahu(1, "aman", "K", 1.0)           # hanya jatuh dan kekerasan
    assert kirim.panggilan == []


def test_a_school_only_hears_about_its_own_cameras(tmp_path):
    t = Toko(tmp_path / "dua.db")
    t.daftar_sekolah("A", "a@b.id", SANDI)
    t.daftar_sekolah("B", "b@b.id", SANDI)
    t.atur_wa(1, ["081111111111"])
    t.atur_wa(2, ["082222222222"])
    kirim = Pengirim()
    p = pemberi(t, kirim)
    p.beritahu(2, "jatuh", "Kamera B", 1.0)
    p.tunggu_selesai()
    assert [n for _, n, _ in kirim.panggilan] == [["6282222222222"]]
    t.tutup()


def test_a_failing_gateway_never_breaks_the_alarm_and_is_counted(toko):
    def meledak(*_):
        raise RuntimeError("internet putus")
    p = pemberi(toko, meledak)
    assert p.beritahu(1, "jatuh", "K", 1.0)                                # tetap tidak melempar galat
    p.tunggu_selesai()
    assert p.gagal == 1 and p.terkirim == 0
    gagal = pemberi(toko, Pengirim((False, "token invalid")))
    gagal.beritahu(1, "jatuh", "K", 1.0)
    gagal.tunggu_selesai()
    assert gagal.gagal == 1


def test_the_hub_rings_on_a_new_alarm_only_once_per_alarm():
    bunyi = []
    hub = Hub(pada_alarm=lambda *a: bunyi.append(a[:3]))
    hub.kamera_muncul(1, "k", "Kelas 7A", "browser")
    aman = {"ok": True, "bar": "aman", "text": "", "alarm_seq": 0}
    alarm = {"ok": True, "bar": "kekerasan", "text": "", "alarm_seq": 1}
    hub.status(1, "k", aman)
    hub.status(1, "k", alarm)
    hub.status(1, "k", alarm)                                              # bingkai berikutnya, alarm yang sama
    assert bunyi == [(1, "kekerasan", "Kelas 7A")]


def test_a_broken_listener_cannot_stop_the_hub():
    def rusak(*_):
        raise RuntimeError("x")
    hub = Hub(pada_alarm=rusak)
    hub.kamera_muncul(1, "k", "K", "browser")
    hub.status(1, "k", {"ok": True, "bar": "jatuh", "text": "", "alarm_seq": 1})      # tidak melempar


# ------------------------------------------------------------------------------------------ endpoint admin
@pytest.fixture
def klien(tmp_path):
    t = Toko(tmp_path / "api.db")
    kirim = Pengirim()
    app = create_app(t, kode_daftar=UNDANGAN, pemberi=pemberi(t, kirim))
    with TestClient(app) as c:
        c.post("/api/daftar", json={"sekolah": "SMP 29", "email": "a@b.id", "sandi": SANDI, "undangan": UNDANGAN})
        token = c.post("/api/masuk", json={"email": "a@b.id", "sandi": SANDI}).json()["token"]
        yield c, {"Authorization": "Bearer " + token}, kirim
    t.tutup()


def test_admin_saves_numbers_and_sends_a_test(klien):
    c, head, kirim = klien
    r = c.post("/api/sekolah/wa", json={"nomor": ["0812-1111-2222"], "aktif": True}, headers=head).json()
    assert r["ok"] and r["nomor"] == ["6281211112222"] and r["tersedia"] is True
    assert c.get("/api/sekolah/wa", headers=head).json()["nomor"] == ["6281211112222"]
    tes = c.post("/api/sekolah/wa/tes", headers=head).json()
    assert tes["ok"] and tes["terkirim"] is True and kirim.panggilan[-1][1] == ["6281211112222"]


def test_bad_numbers_are_rejected_with_a_clear_message(klien):
    c, head, _ = klien
    r = c.post("/api/sekolah/wa", json={"nomor": ["bukan nomor"]}, headers=head)
    assert r.status_code == 400 and "tidak valid" in r.json()["error"]


def test_test_messages_are_rate_limited_and_need_numbers_first(klien):
    c, head, _ = klien
    assert c.post("/api/sekolah/wa/tes", headers=head).json()["terkirim"] is False        # belum ada nomor
    c.post("/api/sekolah/wa", json={"nomor": ["081211112222"]}, headers=head)
    codes = [c.post("/api/sekolah/wa/tes", headers=head).status_code for _ in range(4)]
    assert codes[-1] == 429


def test_everything_needs_a_login_and_without_the_gateway_it_says_so(tmp_path):
    t = Toko(tmp_path / "x.db")
    with TestClient(create_app(t, kode_daftar=UNDANGAN)) as c:                  # tanpa Pemberi
        assert c.get("/api/sekolah/wa").status_code == 401
        assert c.post("/api/sekolah/wa", json={}).status_code == 401
        assert c.post("/api/sekolah/wa/tes").status_code == 401
        c.post("/api/daftar", json={"sekolah": "S", "email": "a@b.id", "sandi": SANDI, "undangan": UNDANGAN})
        head = {"Authorization": "Bearer " + c.post("/api/masuk", json={"email": "a@b.id", "sandi": SANDI}).json()["token"]}
        assert c.get("/api/sekolah/wa", headers=head).json()["tersedia"] is False
        assert c.post("/api/sekolah/wa/tes", headers=head).status_code == 503
    t.tutup()


# ------------------------------------------------------------------------------------------ kata kasar
def test_a_swear_word_alert_goes_to_the_teachers_without_the_word_itself_and_with_a_longer_quiet_period(toko):
    kirim, jam = Pengirim(), Jam()
    p = pemberi(toko, kirim, jam)
    assert p.beritahu(1, "kata_kasar", "Kelas 7A", 1_700_000_000.0)
    p.tunggu_selesai()
    pesan = kirim.panggilan[0][2]
    assert "KATA KASAR terdengar" in pesan and "Sumber: Kelas 7A" in pesan and "WIB" in pesan
    jam.t += 61
    assert not p.beritahu(1, "kata_kasar", "Kelas 7A", 2.0)                 # kata kasar: jeda 2 menit
    jam.t += 60
    assert p.beritahu(1, "kata_kasar", "Kelas 7A", 3.0)
    p.tunggu_selesai()


def test_cctv_audio_words_reach_the_notifier_through_the_hub():
    bunyi = []
    hub = Hub(pada_alarm=lambda *a: bunyi.append(a[:3]))
    hub.kamera_muncul(1, "cctv:1:0", "Kelas 7A", "cctv")
    hub.kata(1, "cctv:1:0", "Kelas 7A", "KATA KASAR TERDENGAR: a*u")
    hub.kata(1, "cctv:9:9", "Hantu", "x")                                   # kamera yang tidak ada: tidak ada notifikasi
    assert bunyi == [(1, "kata_kasar", "Kelas 7A")]


def test_browser_microphone_words_reach_the_notifier(tmp_path):
    import time as waktu
    from starlette.websockets import WebSocketDisconnect
    from cloud.pemroses import Kapasitas
    from cloud.suara import pasang_suara
    from .test_suara_cloud import ORIGIN, UCAPAN, PengenalTiruan, siap, terima_sampai, umpan
    kata = tmp_path / "kata.txt"
    kata.write_text("asu\n", encoding="utf-8")
    t = Toko(tmp_path / "mik.db")
    kirim = Pengirim()
    app = create_app(t, kode_daftar=UNDANGAN, pemberi=pemberi(t, kirim))
    pasang_suara(app, t, buat_pengenal=lambda: PengenalTiruan(), kapasitas=Kapasitas(2, 1), words_path=kata)
    with TestClient(app) as c:
        c.post("/api/daftar", json={"sekolah": "S", "email": "a@b.id", "sandi": SANDI, "undangan": UNDANGAN})
        token = c.post("/api/masuk", json={"email": "a@b.id", "sandi": SANDI}).json()["token"]
        t.atur_wa(1, ["081234567890"], True)
        with c.websocket_connect("/ws/suara", headers=ORIGIN) as ws:
            ws.send_json({"token": token})
            siap(ws, ws.receive_json())
            umpan(ws, UCAPAN)
            terima_sampai(ws, "kata")
    mulai = waktu.monotonic()
    while not kirim.panggilan and waktu.monotonic() - mulai < 5:
        waktu.sleep(0.05)
    assert kirim.panggilan and "KATA KASAR terdengar" in kirim.panggilan[0][2] and "Mikrofon browser" in kirim.panggilan[0][2]
    assert "asu" not in kirim.panggilan[0][2].lower().replace("sumber", "")
    t.tutup()

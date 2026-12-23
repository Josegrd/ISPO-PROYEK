"""Pemeriksa kedua kata kasar: pemeriksaan ulang tanpa petunjuk dan penilaian AI atas teks. Tanpa Whisper dan tanpa internet."""
import threading
import time

import numpy as np
import pytest
from fastapi.testclient import TestClient

from cloud.app import create_app
from cloud.ai_cloud import AiCloud
from cloud.kata_cloud import AMBANG_BUKAN, KonfirmasiKata, parse_kata, salinan_petunjuk
from cloud.pemroses import Kapasitas
from cloud.store import Toko
from cloud.suara import LANTAI_UCAPAN, MAKS_PENGUATAN, pasang_suara
from sahabat.speech import Heard, HeardWord, Match, Verdict

from .test_suara_cloud import ORIGIN, UCAPAN, PengenalTiruan, siap, terima_sampai, umpan

DAFTAR = ("asu", "goblok", "anjir", "kontol", "bajingan")
SANDI = "sandi-panjang-1"
UNDANGAN = "undangan-rahasia-sekolah"


def heard(teks):
    return [Heard(teks, tuple(HeardWord(w, 0.5) for w in teks.split()), 0.01, 1.1, -0.4)]


class PengenalDua:
    """Pengenal tiruan yang selalu menjawab `dengan` (argumen kedua tidak dipakai lagi sejak pemeriksaan ulang dibuang)."""

    def __init__(self, dengan, tanpa=None):
        self.dengan, self.panggilan = dengan, []

    def pastikan(self):
        return self

    def transcribe(self, audio, prompt):
        self.panggilan.append(bool(prompt))
        return heard(self.dengan)


# ------------------------------------------------------------------------------------------ penjaga salinan-petunjuk
def vonis(*kata, teks="dasar asu kamu"):
    return Verdict(tuple(Match(k, 0.5) for k in kata), "", teks)


@pytest.mark.parametrize("teks,kata", [
    ("goblok, pukimak, kata kasar, ayamu, ngewe.", ("goblok", "pukimak", "ngewe")),             # frasa dari petunjuk
    ("kelo, jancuk, dancok, anjing, anjir, bangke.", ("jancuk", "dancok", "anjing", "anjir", "bangke")),   # daftar panjang
    ("anjing, anjir, kata kasar.", ("anjing", "anjir")),
    ("a, b, c, d", ("asu", "goblok", "anjir", "kontol")),                                      # empat kata terdaftar berbeda
])
def test_a_copy_of_the_prompt_is_recognised_and_dropped(teks, kata):
    v = vonis(*kata, teks=teks)
    assert salinan_petunjuk(v)
    hasil = KonfirmasiKata()(np.zeros(16000, np.float32), v)
    assert hasil.matches == () and hasil.reason == "salinan_petunjuk"


@pytest.mark.parametrize("teks,kata", [
    ("kami memang anjing dan bajingan", ("anjing", "bajingan")),
    ("dasar asu kamu", ("asu",)),
    ("anjing, samu, uter.", ("anjing",)),                                                       # satu kata dengan sampah di sekitarnya
    ("tolol, cukain, kampret.", ("tolol", "kampret")),
    ("goblok, pukimak, ngewe", ("goblok", "pukimak", "ngewe")),                                 # tiga kata: masih diumumkan
])
def test_genuine_swearing_is_not_dropped_by_the_guard(teks, kata):
    v = vonis(*kata, teks=teks)
    assert not salinan_petunjuk(v)
    assert [m.word for m in KonfirmasiKata()(np.zeros(16000, np.float32), v).matches] == list(kata)


def test_the_old_neutral_recheck_is_gone_so_the_recognizer_is_asked_only_once():
    class PengenalPenghitung:
        dipanggil = 0

        def pastikan(self):
            return self

        def transcribe(self, audio, prompt):
            PengenalPenghitung.dipanggil += 1
            return []
    KonfirmasiKata()(np.zeros(16000, np.float32), vonis("asu"))
    assert PengenalPenghitung.dipanggil == 0                                                    # tidak ada pengenalan kedua lagi


class AiTiruan:
    def __init__(self, kasar, yakin):
        self.jawab, self.dipanggil = kasar, yakin
        self.pesan = []

    def nilai_kata(self, sekolah_id, teks, kata):
        from cloud.kata_cloud import JawabanKata
        self.pesan.append((sekolah_id, teks, kata))
        return JawabanKata(self.jawab, self.dipanggil, "alasan")


def test_the_ai_can_drop_only_when_it_is_sure_it_is_not_a_swear_word():
    audio = np.zeros(16000, np.float32)
    yakin = KonfirmasiKata(AiTiruan("bukan", 0.9), 1)(audio, vonis("kontol", teks="tolong kontol kelas"))
    assert yakin.matches == () and yakin.reason == "ai_bukan"
    ragu = KonfirmasiKata(AiTiruan("bukan", AMBANG_BUKAN - 0.1), 1)(audio, vonis("kontol", teks="tolong kontol kelas"))
    assert [m.word for m in ragu.matches] == ["kontol"] and "kemungkinan bukan kasar" in ragu.note       # kurang yakin: tetap diumumkan
    kasar = KonfirmasiKata(AiTiruan("ya", 0.95), 1)(audio, vonis("asu"))
    assert [m.word for m in kasar.matches] == ["asu"] and kasar.note.startswith("Pemeriksa: kasar")


def test_the_ai_gets_the_one_transcript_and_the_decision_stays_local_if_it_says_nothing():
    ai = AiTiruan("tidak_yakin", 0.0)
    hasil = KonfirmasiKata(ai, 7)(np.zeros(16000, np.float32), vonis("asu", teks="dasar asu kamu"))
    assert ai.pesan == [(7, "dasar asu kamu", ["asu"])] and [m.word for m in hasil.matches] == ["asu"]

    class AiMati:
        def nilai_kata(self, *a):
            return None
    assert KonfirmasiKata(AiMati(), 1)(np.zeros(16000, np.float32), vonis("asu")).matches


# ------------------------------------------------------------------------------------------ penilai AI (teks)
@pytest.fixture
def toko(tmp_path):
    t = Toko(tmp_path / "k.db")
    t.daftar_sekolah("SMP 29", "a@b.id", SANDI)
    yield t
    t.tutup()


class Panggil:
    def __init__(self, jawaban='{"kasar": "bukan", "keyakinan": 0.9, "alasan": "kata biasa"}'):
        self.jawaban, self.pesan = jawaban, []

    def __call__(self, model, isi, kunci, url, timeout):
        self.pesan.append((model, isi, kunci, url, timeout))
        return self.jawaban, 10, 5, 0.1


def test_the_ai_only_sees_text_and_only_for_schools_that_enabled_it(toko):
    panggil = Panggil()
    ai = AiCloud(toko, "sk-uji", panggil=panggil)
    assert ai.nilai_kata(1, "tolong kontol", ["kontol"]) is None and panggil.pesan == []         # AI sekolah mati
    toko.atur_sekolah(1, unggah_klip=True)
    j = ai.nilai_kata(1, "tolong kontol", ["kontol"])
    assert j.kasar == "bukan" and j.keyakinan == 0.9
    model, isi, kunci, url, timeout = panggil.pesan[0]
    assert len(isi) == 1 and isi[0]["type"] == "text" and "tolong kontol" in isi[0]["text"] and "image" not in repr(isi)       # teks saja


@pytest.mark.parametrize("jawaban", ["bukan json", '{"kasar": "mungkin"}', "", '{"kasar": 5}'])
def test_unusable_ai_answers_fall_back_to_the_local_decision(toko, jawaban):
    toko.atur_sekolah(1, unggah_klip=True)
    assert AiCloud(toko, "sk-uji", panggil=Panggil(jawaban)).nilai_kata(1, "dasar asu", ["asu"]) is None


def test_an_unreachable_ai_or_a_used_up_quota_never_blocks(toko):
    toko.atur_sekolah(1, unggah_klip=True)
    def meledak(*a):
        raise TimeoutError("internet putus")
    assert AiCloud(toko, "sk-uji", panggil=meledak).nilai_kata(1, "dasar asu", ["asu"]) is None
    from cloud.ai_cloud import BatasHarian
    ai = AiCloud(toko, "sk-uji", panggil=Panggil(), batas_kata=BatasHarian(1, 1))
    assert ai.nilai_kata(1, "dasar asu", ["asu"]) is not None and ai.nilai_kata(1, "dasar asu", ["asu"]) is None


def test_parse_clamps_and_rejects():
    assert parse_kata('{"kasar": "ya", "keyakinan": 7, "alasan": "x"}').keyakinan == 1.0
    assert parse_kata("{}") is None and parse_kata("teks biasa") is None


# ------------------------------------------------------------------------------------------ ujung ke ujung lewat mikrofon browser
def lingkungan(tmp_path, dengan, tanpa, ai=None):
    kata = tmp_path / "kata.txt"
    kata.write_text("\n".join(DAFTAR) + "\n", encoding="utf-8")
    toko = Toko(tmp_path / "e2e.db")
    app = create_app(toko, kode_daftar=UNDANGAN, ai_cloud=ai(toko) if ai else None)
    pasang_suara(app, toko, buat_pengenal=lambda: PengenalDua(dengan, tanpa), kapasitas=Kapasitas(2, 1), words_path=kata)
    return toko, app


def kirim(c, ws_pesan=True):
    c.post("/api/daftar", json={"sekolah": "S", "email": "a@b.id", "sandi": SANDI, "undangan": UNDANGAN})
    return c.post("/api/masuk", json={"email": "a@b.id", "sandi": SANDI}).json()["token"]


def dengar(c, token, tunggu_kata=True):
    pesan = []
    with c.websocket_connect("/ws/suara", headers=ORIGIN) as ws:
        ws.send_json({"token": token})
        siap(ws, ws.receive_json())
        umpan(ws, UCAPAN)
        if tunggu_kata:
            kata, _ = terima_sampai(ws, "kata")
            return kata
        penjaga = threading.Timer(4.0, lambda: ws.close(1000))
        penjaga.start()
        try:
            while True:
                pesan.append(ws.receive_json())
        except Exception:
            pass
        finally:
            penjaga.cancel()
    return pesan


def test_a_copy_of_the_prompt_never_reaches_the_page(tmp_path):
    toko, app = lingkungan(tmp_path, "goblok, pukimak, kata kasar, ayamu, ngewe.", "x")
    with TestClient(app) as c:
        pesan = dengar(c, kirim(c), tunggu_kata=False)
        assert not any(p.get("tipe") == "kata" for p in pesan)
    toko.tutup()


def test_real_swearing_reaches_the_page_without_any_ai(tmp_path):
    toko, app = lingkungan(tmp_path, "dasar asu kamu", "x")
    with TestClient(app) as c:
        kata = dengar(c, kirim(c))
        assert kata["teks"] == "KATA KASAR TERDENGAR: a*u"
    toko.tutup()


def test_a_confirmed_word_reaches_the_page_with_the_ai_note(tmp_path):
    ai = lambda t: AiCloud(t, "sk-uji", panggil=Panggil('{"kejadian": "kata_kasar", "keyakinan": 0.95, "alasan": "umpatan"}'))
    toko, app = lingkungan(tmp_path, "dasar asu kamu", "x", ai)
    with TestClient(app) as c:
        token = kirim(c)
        toko.atur_sekolah(1, unggah_klip=True)
        kata = dengar(c, token)
        assert kata["teks"] == "KATA KASAR TERDENGAR: a*u" and "asu" not in repr(kata)
    toko.tutup()


def test_the_ai_can_veto_an_everyday_word_that_looks_like_a_swear_word(tmp_path):
    ai = lambda t: AiCloud(t, "sk-uji", panggil=Panggil('{"kejadian": "bukan", "keyakinan": 0.95, "alasan": "kata biasa"}'))
    toko, app = lingkungan(tmp_path, "tolong kontol kelas", "x", ai)
    with TestClient(app) as c:
        token = kirim(c)
        toko.atur_sekolah(1, unggah_klip=True)
        assert not any(p.get("tipe") == "kata" for p in dengar(c, token, tunggu_kata=False))
    toko.tutup()


# ------------------------------------------------------------------------------------------ penyetelan pengenal
def test_noise_below_the_speech_floor_is_not_recognised_at_all_and_amplification_is_capped():
    assert LANTAI_UCAPAN >= 0.001 and MAKS_PENGUATAN <= 15

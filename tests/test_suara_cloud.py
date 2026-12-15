"""Mikrofon dari browser: suara -> Listener lokal -> pita kuning bersensor. Pengenal ucapan diganti tiruan; tidak ada Whisper nyata."""
import threading
import time

import numpy as np
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from cloud.app import create_app
from cloud.pemroses import KODE_BELUM_MASUK, KODE_DITOLAK, KODE_PENUH, Kapasitas
from cloud.store import Toko
from cloud.suara import BLOK, MAKS_PESAN_BYTE, MikBrowser, PengenalBersama, SumberSuara, pasang_suara
from sahabat.speech import Heard, HeardWord

from .test_utterance import hiss, tone

ORIGIN = {"origin": "http://testserver"}
UNDANGAN = "undangan-rahasia-sekolah"
SANDI = "sandi-panjang-1"
UCAPAN = np.concatenate([hiss(0.6), tone(0.8), hiss(0.9)]).astype(np.int16)       # satu "ucapan" untuk pemotong


class PengenalTiruan:
    def __init__(self, teks="dasar asu kamu"):
        self.teks, self.dipanggil = teks, 0

    def transcribe(self, audio, prompt):
        self.dipanggil += 1
        return [Heard(self.teks, tuple(HeardWord(w, 0.5) for w in self.teks.split()), 0.01, 1.1, -0.4)]


# ------------------------------------------------------------------------------------------ MikBrowser
def pcm(n, nilai=1):
    return (np.ones(n, dtype="<i2") * nilai).tobytes()


def test_incoming_bytes_are_regrouped_into_100ms_blocks_and_odd_bytes_are_dropped():
    mik = MikBrowser()
    mik.masuk(pcm(1000))                                  # belum cukup satu blok
    assert mik.read() is None
    mik.masuk(pcm(700) + b"\x01")                         # 1700 sampel ditambah satu byte ganjil
    blok = mik.read()
    assert blok.dtype == np.int16 and len(blok) == BLOK
    assert mik.read() is None                             # sisa 100 sampel menunggu blok berikutnya
    mik.masuk(pcm(BLOK))
    assert len(mik.read()) == BLOK


def test_slow_reader_loses_the_oldest_blocks_not_memory():
    mik = MikBrowser()
    for i in range(150):
        mik.masuk(pcm(BLOK, nilai=i + 1))
    pertama = mik.read()
    assert pertama[0] == 51                               # 100 blok terbaru bertahan (51..150)


def test_closed_microphone_raises_so_the_listener_lets_go():
    mik = MikBrowser()
    mik.close()
    with pytest.raises(OSError):
        mik.read()
    mik.masuk(b"")
    mik.masuk(b"\x01")                                    # sampah tidak membuat galat


def test_source_hands_data_to_the_active_microphone_and_refuses_after_it_is_closed():
    sumber = SumberSuara()
    sumber.masuk(pcm(BLOK))                               # belum ada mikrofon aktif: dibuang diam-diam
    mik = sumber.buka(None)
    sumber.masuk(pcm(BLOK))
    assert len(mik.read()) == BLOK
    baru = sumber.buka(None)                              # Listener membuka ulang: data menuju yang baru
    sumber.masuk(pcm(BLOK))
    assert len(baru.read()) == BLOK and mik.read() is None
    sumber.tutup()
    with pytest.raises(OSError):
        sumber.buka(None)


def test_shared_recognizer_loads_once_and_runs_one_utterance_at_a_time():
    dimuat, serentak, puncak, kunci = [], [0], [0], threading.Lock()

    class Lambat:
        def transcribe(self, audio, prompt):
            with kunci:
                serentak[0] += 1
                puncak[0] = max(puncak[0], serentak[0])
            time.sleep(0.05)
            with kunci:
                serentak[0] -= 1
            return []

    def buat():
        dimuat.append(1)
        return Lambat()

    bersama = PengenalBersama(buat)
    threads = [threading.Thread(target=lambda: bersama.pastikan().transcribe(None, "")) for _ in range(5)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(dimuat) == 1 and puncak[0] == 1


# ------------------------------------------------------------------------------------------ WebSocket
@pytest.fixture
def lingkungan(tmp_path):
    kata = tmp_path / "kata.txt"
    kata.write_text("asu\nanjir\nkontol\n", encoding="utf-8")
    toko = Toko(tmp_path / "cloud.db")
    app = create_app(toko, kode_daftar=UNDANGAN)
    pengenal = PengenalTiruan()
    kapasitas = pasang_suara(app, toko, buat_pengenal=lambda: pengenal, kapasitas=Kapasitas(2, 1), words_path=kata)
    with TestClient(app) as c:
        c.post("/api/daftar", json={"sekolah": "SMP 29", "email": "a@b.id", "sandi": SANDI, "undangan": UNDANGAN})
        token = c.post("/api/masuk", json={"email": "a@b.id", "sandi": SANDI}).json()["token"]
        yield c, token, kapasitas, pengenal, tmp_path
    toko.tutup()


def kosong(kapasitas, batas_s=4.0):
    mulai = time.monotonic()
    while kapasitas.aktif() and time.monotonic() - mulai < batas_s:
        time.sleep(0.02)
    return kapasitas.aktif() == 0


def umpan(ws, audio, jeda=0.003):
    data = audio.astype("<i2").tobytes()
    for i in range(0, len(data), 3200):
        ws.send_bytes(data[i:i + 3200])
        time.sleep(jeda)


def terima_sampai(ws, tipe, batas_s=15.0):
    """Membaca pesan sampai ada yang bertipe `tipe`; sambungan ditutup bila terlalu lama supaya tes tidak menggantung."""
    penjaga = threading.Timer(batas_s, lambda: ws.close(1000))
    penjaga.start()
    semua = []
    try:
        while True:
            pesan = ws.receive_json()
            semua.append(pesan)
            if pesan.get("tipe") == tipe:
                return pesan, semua
    except WebSocketDisconnect:
        pytest.fail(f"tidak ada pesan '{tipe}' dalam {batas_s} detik; yang diterima: {semua}")
    finally:
        penjaga.cancel()


def siap(ws, hello):
    """Selama model ucapan dimuat (status 'memuat') suara yang masuk memang dibuang; tunggu sampai 'hidup'."""
    if hello.get("status") == "hidup":
        return
    while True:
        pesan, _ = terima_sampai(ws, "status")
        if pesan["status"] == "hidup":
            return


def test_a_swear_word_in_the_audio_reaches_the_page_censored(lingkungan):
    c, token, _, pengenal, _ = lingkungan
    with c.websocket_connect("/ws/suara", headers=ORIGIN) as ws:
        ws.send_json({"token": token})
        hello = ws.receive_json()
        assert hello["ok"] is True and hello["status"] in ("memuat", "hidup", "tanpa_mikrofon")
        siap(ws, hello)
        umpan(ws, UCAPAN)
        kata, semua = terima_sampai(ws, "kata")
        assert kata["teks"] == "KATA KASAR TERDENGAR: a*u" and kata["seq"] >= 1
        assert "asu" not in repr(semua)                     # kata aslinya tidak pernah meninggalkan server
        assert pengenal.dipanggil >= 1


def test_clean_speech_gives_no_warning(tmp_path):
    kata = tmp_path / "kata.txt"
    kata.write_text("asu\n", encoding="utf-8")
    toko = Toko(tmp_path / "bersih.db")
    app = create_app(toko, kode_daftar=UNDANGAN)
    pasang_suara(app, toko, buat_pengenal=lambda: PengenalTiruan("selamat pagi bu guru"), kapasitas=Kapasitas(2, 1), words_path=kata)
    with TestClient(app) as c:
        c.post("/api/daftar", json={"sekolah": "S", "email": "a@b.id", "sandi": SANDI, "undangan": UNDANGAN})
        token = c.post("/api/masuk", json={"email": "a@b.id", "sandi": SANDI}).json()["token"]
        with c.websocket_connect("/ws/suara", headers=ORIGIN) as ws:
            ws.send_json({"token": token})
            siap(ws, ws.receive_json())
            umpan(ws, UCAPAN)
            pesan = []
            penjaga = threading.Timer(4.0, lambda: ws.close(1000))
            penjaga.start()
            try:
                while True:
                    pesan.append(ws.receive_json())
            except WebSocketDisconnect:
                pass
            finally:
                penjaga.cancel()
            assert not any(p.get("tipe") == "kata" for p in pesan)
    toko.tutup()


def test_nothing_is_written_to_disk_while_listening(lingkungan):
    c, token, _, _, tmp = lingkungan
    sebelum = {p for p in tmp.rglob("*") if p.is_file() and p.name != "cloud.db" and not p.name.startswith("cloud.db-")}
    with c.websocket_connect("/ws/suara", headers=ORIGIN) as ws:
        ws.send_json({"token": token})
        siap(ws, ws.receive_json())
        umpan(ws, UCAPAN)
        terima_sampai(ws, "kata")
    sesudah = {p for p in tmp.rglob("*") if p.is_file() and p.name != "cloud.db" and not p.name.startswith("cloud.db-")}
    assert sesudah == sebelum                                  # tanpa rekaman .wav, tanpa log kata, tanpa teks ucapan


def test_connection_rules_origin_token_and_capacity(lingkungan):
    c, token, kapasitas, _, _ = lingkungan
    for headers in ({}, {"origin": "https://situs-lain.example"}):
        with pytest.raises(WebSocketDisconnect) as exc:
            with c.websocket_connect("/ws/suara", headers=headers):
                pass
        assert exc.value.code == KODE_DITOLAK
    with c.websocket_connect("/ws/suara", headers=ORIGIN) as ws:
        ws.send_json({"token": "ngawur"})
        assert ws.receive_json()["ok"] is False
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == KODE_BELUM_MASUK
    with c.websocket_connect("/ws/suara", headers=ORIGIN) as satu:
        satu.send_json({"token": token})
        assert satu.receive_json()["ok"] is True
        with c.websocket_connect("/ws/suara", headers=ORIGIN) as dua:            # satu sekolah paling banyak satu pendengar
            dua.send_json({"token": token})
            penuh = dua.receive_json()
            assert penuh["ok"] is False and "penuh" in penuh["error"]
            with pytest.raises(WebSocketDisconnect) as exc:
                dua.receive_json()
            assert exc.value.code == KODE_PENUH
    assert kosong(kapasitas)


def test_listener_threads_and_capacity_are_released_after_disconnect(lingkungan):
    c, token, kapasitas, _, _ = lingkungan
    with c.websocket_connect("/ws/suara", headers=ORIGIN) as ws:
        ws.send_json({"token": token})
        ws.receive_json()
        umpan(ws, UCAPAN[:8000])
    assert kosong(kapasitas)
    mulai = time.monotonic()
    while time.monotonic() - mulai < 8:
        if not [t for t in threading.enumerate() if t.name in ("mikrofon", "pengenal-ucapan")]:
            break
        time.sleep(0.1)
    assert not [t for t in threading.enumerate() if t.name in ("mikrofon", "pengenal-ucapan")]      # tidak ada utas yatim


def test_oversized_and_garbage_messages_do_not_break_the_session(lingkungan):
    c, token, _, _, _ = lingkungan
    with c.websocket_connect("/ws/suara", headers=ORIGIN) as ws:
        ws.send_json({"token": token})
        siap(ws, ws.receive_json())
        ws.send_bytes(b"\x00" * (MAKS_PESAN_BYTE + 1))                  # terlalu besar: diabaikan
        ws.send_bytes(b"")
        ws.send_text("bukan audio")
        umpan(ws, UCAPAN)
        kata, _ = terima_sampai(ws, "kata")                             # sesi tetap hidup dan masih mengenali kata
        assert "KATA KASAR" in kata["teks"]


def test_a_relay_device_token_cannot_open_a_microphone_session(lingkungan):
    c, token, _, _, _ = lingkungan
    m = c.post("/api/pairing/mulai", json={"nama": "P"}).json()
    c.post("/api/pairing/klaim", json={"kode": m["kode"]}, headers={"Authorization": "Bearer " + token})
    dev = c.post("/api/pairing/cek", json={"kode": m["kode"], "rahasia": m["rahasia"]}).json()["token"]
    with c.websocket_connect("/ws/suara", headers=ORIGIN) as ws:
        ws.send_json({"token": dev})
        assert ws.receive_json()["ok"] is False


# ------------------------------------------------------------------------------------------ pengenal untuk pembicara jauh
def test_quiet_speech_is_amplified_to_a_comfortable_level_but_never_more_than_the_cap():
    from cloud.suara import MAKS_PENGUATAN, TARGET_PUNCAK, normalkan
    pelan = (np.sin(np.linspace(0, 400, 16000)) * 0.02).astype(np.float32)
    keras = normalkan(pelan)
    assert abs(np.percentile(np.abs(keras), 99) - TARGET_PUNCAK) < 0.02 and keras.dtype == np.float32
    sangat_pelan = (np.sin(np.linspace(0, 400, 16000)) * 0.0005).astype(np.float32)
    assert np.abs(normalkan(sangat_pelan)).max() <= 0.0005 * MAKS_PENGUATAN + 1e-6            # derau tidak dikeraskan tanpa batas


def test_loud_speech_hardly_changes_and_silence_stays_silent():
    from cloud.suara import normalkan
    keras = (np.sin(np.linspace(0, 400, 16000)) * 0.5).astype(np.float32)
    assert np.allclose(normalkan(keras), keras, atol=0.05)
    assert not np.any(normalkan(np.zeros(8000, np.float32))) and len(normalkan(np.zeros(0, np.float32))) == 0


@pytest.mark.parametrize("buruk", ["../rahasia", "base/../../x", "small model"])
def test_the_whisper_model_name_from_the_environment_is_validated_before_anything_loads(monkeypatch, buruk):
    from cloud.suara import whisper_nyata
    monkeypatch.setenv("SAHABAT_WHISPER_MODEL", buruk)
    with pytest.raises(ValueError):
        whisper_nyata()

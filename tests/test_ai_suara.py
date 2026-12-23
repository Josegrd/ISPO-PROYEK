"""AI pendengar: router tingkat suara, pemicu (kata, kata darurat, bunyi keras, teks berkala), keputusan, dan sambungannya."""
import base64
import io
import json
import wave

import httpx
import numpy as np
import pytest

from cloud.ai_router import Penyedia, Router, SemuaGagal


class Palsu:
    """Pengganti ai_penilai.panggil: jawaban per (url, model) atau per url; mencatat isi tiap panggilan."""

    def __init__(self, per):
        self.per, self.panggilan = per, []

    def __call__(self, model, content, kunci, url, timeout=20.0):
        jenis = [c.get("type") for c in content]
        self.panggilan.append({"url": url, "model": model, "audio": jenis.count("input_audio"), "gambar": jenis.count("image_url"),
                               "teks": " ".join(c.get("text", "") for c in content if c.get("type") == "text")})
        isi = self.per.get((url, model), self.per.get(url))
        if isinstance(isi, list):
            isi = isi.pop(0) if len(isi) > 1 else isi[0]
        if isinstance(isi, Exception):
            raise isi
        return json.dumps(isi), 80, 20, 0.4


# ------------------------------------------------------------------------------------------ router
def test_listening_goes_only_to_providers_with_an_audio_model():
    palsu = Palsu({"u-oa": {"kejadian": "bukan"}, "u-sumo": {"kejadian": "tangis", "keyakinan": 0.9}})
    r = Router([Penyedia("openai", "u-oa", "k2", "gpt-4.1-mini"),
                Penyedia("sumopod", "u-sumo", "k1", "haiku", model_suara="gemini-dengar")], panggil=palsu)
    b = r.panggil([{"type": "text", "text": "?"}], "suara")
    assert (b.penyedia, b.model) == ("sumopod", "gemini-dengar") and [p["url"] for p in palsu.panggilan] == ["u-sumo"]
    assert r.bisa_mendengar
    tuli = Router([Penyedia("openai", "u-oa", "k2", "gpt-4.1-mini")], panggil=palsu)
    assert not tuli.bisa_mendengar
    with pytest.raises(SemuaGagal):
        tuli.panggil([], "suara")


def test_audio_model_comes_from_the_environment_with_gemini_as_sumopods_default():
    r = Router.dari_env({"SAHABAT_AI_KEY": "s", "SAHABAT_OPENAI_KEY": "o"})
    st = {p["nama"]: p for p in r.status()}
    assert st["sumopod"]["model_suara"] == "gemini/gemini-3.5-flash" and st["openai"]["model_suara"] == ""
    r2 = Router.dari_env({"SAHABAT_AI_KEY": "s", "SAHABAT_AI_MODEL_SUARA": "gemini/gemini-3.1-flash-lite",
                          "SAHABAT_OPENAI_KEY": "o", "SAHABAT_OPENAI_MODEL_SUARA": "gpt-4o-audio-preview"})
    assert [p.model("suara") for p in r2.penyedia] == ["gemini/gemini-3.1-flash-lite", "gpt-4o-audio-preview"]


# ------------------------------------------------------------------------------------------ pendengar AI
from cloud.ai_suara import KATEGORI, PendengarAI, parse_dengar   # noqa: E402
from sahabat.speech import Match, Verdict                       # noqa: E402

DENGAR, CEPAT = ("u-sumo", "gemini-dengar"), ("u-sumo", "haiku")


class Jam:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


class Kamera:
    def __init__(self, gambar=(b"\xff\xd8g1", b"\xff\xd8g2")):
        self._gambar, self.alarm_masuk, self.minta = list(gambar), [], []

    def gambar(self, t0, t1):
        self.minta.append((t0, t1))
        return list(self._gambar)

    def alarm(self, info):
        self.alarm_masuk.append(info)


def ucapan(detik=1.0, keras=0.1):
    return (np.sin(np.arange(int(16000 * detik)) / 7.0) * keras * 32767).astype(np.int16)


def buat(per, mode="penuh", aktif=True, kamera=None, **kw):
    palsu, jam = Palsu(per), Jam()
    r = Router([Penyedia("sumopod", "u-sumo", "k", "haiku", model_suara="gemini-dengar")], panggil=palsu)
    umum, catat = [], []
    p = PendengarAI(r, aktif=lambda: aktif, mode=lambda: mode, kuota=lambda: True, catat=catat.append,
                    umumkan=lambda teks, note="", jenis="kata_kasar": umum.append((teks, note, jenis)) or True,
                    kamera=(lambda: kamera), sumber="Kelas 7A", clock=jam, jalankan=lambda f, prioritas=0: f(), **kw)
    return p, palsu, jam, umum, catat


def kasar(teks="dasar anjir", kata=("anjir",)):
    return Verdict(tuple(Match(k, 0.6) for k in kata), "", teks)


def bersih(teks):
    return Verdict((), "", teks)


def test_a_matched_word_is_judged_by_listening_and_dropped_only_when_the_ai_is_sure_it_is_not_rude():
    p, palsu, jam, umum, catat = buat({DENGAR: {"kejadian": "bukan", "keyakinan": 0.9, "alasan": "menyebut merek laptop"}})
    v = p.konfirmasi(ucapan().astype(np.float32) / 32768, kasar("laptop asus baru", ("asu",)))
    assert v.matches == () and v.reason == "ai_bukan"
    assert palsu.panggilan[0]["audio"] == 1 and palsu.panggilan[0]["model"] == "gemini-dengar"
    assert catat[-1]["pemicu"] == "suara_kata" and catat[-1]["ai"] == "bukan" and catat[-1]["kita"] == "kata_kasar"
    assert catat[-1]["teks"] == "laptop asus baru"
    p2, *_ = buat({DENGAR: {"kejadian": "ejekan", "keyakinan": 0.8, "alasan": "menghina fisik"}})
    v2 = p2.konfirmasi(ucapan().astype(np.float32) / 32768, kasar())
    assert v2.matches and v2.note.startswith("Pemeriksa: ejekan (0.8)")


def test_a_matched_word_still_sounds_when_the_ai_fails_doubts_or_only_annotates():
    for per, mode in (({DENGAR: httpx.ConnectError("x"), CEPAT: httpx.ConnectError("x")}, "penuh"),
                      ({DENGAR: {"kejadian": "tidak_yakin", "keyakinan": 0.9}}, "penuh"),
                      ({DENGAR: {"kejadian": "bukan", "keyakinan": 0.95}}, "catat")):
        p, *_ = buat(per, mode=mode)
        assert p.konfirmasi(ucapan().astype(np.float32) / 32768, kasar()).matches
    p, palsu, *_ = buat({DENGAR: {"kejadian": "bukan", "keyakinan": 0.95}}, aktif=False)
    assert p.konfirmasi(ucapan().astype(np.float32) / 32768, kasar()).matches and palsu.panggilan == []
    p, palsu, *_ = buat({})
    v = p.konfirmasi(ucapan().astype(np.float32) / 32768, kasar("anjir asu goblok kontol", ("anjir", "asu", "goblok", "kontol")))
    assert v.reason == "salinan_petunjuk" and palsu.panggilan == []           # penjaga lama tetap jalan, tanpa biaya


def test_ordinary_talk_is_read_by_the_ai_every_fifteen_seconds_and_a_threat_is_confirmed_by_listening():
    p, palsu, jam, umum, catat = buat({CEPAT: {"kejadian": "ancaman", "keyakinan": 0.7, "alasan": "mengancam memukul"},
                                       DENGAR: {"kejadian": "ancaman", "keyakinan": 0.85, "alasan": "nada mengancam"}})
    for i in range(12):                                         # 12 detik suara masuk ke penyangga
        p.penyadap(ucapan(0.1)); jam.t += 0.1
    p.dengar(ucapan(), bersih("awas kamu nanti pulang sekolah"))
    assert palsu.panggilan == []                                # belum 15 detik sejak penilaian terakhir
    for i in range(150):                                        # 15 detik berikutnya: penyangga terus terisi
        p.penyadap(ucapan(0.1)); jam.t += 0.1
    p.dengar(ucapan(), bersih("aku tunggu di gerbang"))
    assert [x["model"] for x in palsu.panggilan] == ["haiku", "gemini-dengar"] and palsu.panggilan[0]["audio"] == 0
    assert "awas kamu nanti pulang sekolah" in palsu.panggilan[0]["teks"]
    assert umum == [("BULLYING VERBAL: ancaman", "Pemeriksa: ancaman (0.8) · nada mengancam", "kata_kasar")]
    assert catat[-1]["pemicu"] == "suara_teks" and catat[-1]["ai"] == "ancaman" and len(catat[-1]["tingkat"]) == 2


def test_calm_talk_costs_one_cheap_text_call_and_nothing_outside_full_mode():
    p, palsu, jam, umum, _ = buat({CEPAT: {"kejadian": "bukan", "keyakinan": 0.9}})
    jam.t += 20
    p.dengar(ucapan(), bersih("baik anak anak buka halaman sepuluh"))
    assert [x["model"] for x in palsu.panggilan] == ["haiku"] and umum == []
    for mode in ("ragu", "catat"):
        q, palsu2, jam2, umum2, _ = buat({CEPAT: {"kejadian": "ancaman", "keyakinan": 0.9}}, mode=mode)
        jam2.t += 20
        q.dengar(ucapan(), bersih("awas kamu nanti"))
        q.dengar(ucapan(), bersih("tolong tolong"))
        assert palsu2.panggilan == [] and umum2 == []


def test_a_cry_for_help_is_heard_with_the_camera_and_a_visible_fight_also_sounds_the_camera_alarm():
    kam = Kamera()
    p, palsu, jam, umum, catat = buat({DENGAR: {"kejadian": "minta_tolong", "keyakinan": 0.9, "terlihat": "kekerasan",
                                                "alasan": "berteriak minta tolong sambil didorong"}}, kamera=kam)
    p.dengar(ucapan(), bersih("tolong lepasin"))
    c = palsu.panggilan[0]
    assert (c["model"], c["audio"], c["gambar"]) == ("gemini-dengar", 1, 2)
    assert umum == [("SUARA DARURAT: teriakan minta tolong", "Pemeriksa: minta tolong (0.9) · berteriak minta tolong sambil didorong",
                     "suara_darurat")]
    assert kam.alarm_masuk[0]["jenis"] == "kekerasan" and kam.alarm_masuk[0]["pemicu"] == "suara"
    assert catat[-1]["pemicu"] == "suara_darurat"
    p.dengar(ucapan(), bersih("tolong"))                        # masih dalam jeda 20 detik: tidak diumumkan dua kali
    assert len(umum) == 1


def test_a_sudden_loud_sound_is_judged_two_seconds_later_and_laughter_is_ignored():
    p, palsu, jam, umum, catat = buat({DENGAR: [{"kejadian": "bukan", "keyakinan": 0.9, "alasan": "tertawa"},
                                                {"kejadian": "teriak", "keyakinan": 0.8, "terlihat": "tanpa_gambar",
                                                 "alasan": "jeritan kesakitan"}]})

    def detik(n, keras):
        for _ in range(int(n * 10)):
            p.penyadap(ucapan(0.1, keras)); jam.t += 0.1
    detik(5, 0.003)                                             # ruang tenang: dasar kebisingan
    detik(0.5, 0.6)                                             # tawa keras
    assert palsu.panggilan == []                                # menunggu 2 detik sesudahnya dulu
    detik(2.1, 0.003)
    assert len(palsu.panggilan) == 1 and palsu.panggilan[0]["audio"] == 1 and umum == []
    detik(3, 0.6)                                               # masih dalam jeda 8 detik: tidak dinilai lagi
    detik(2.5, 0.003)
    assert len(palsu.panggilan) == 1
    detik(5, 0.003)
    detik(0.5, 0.6)
    detik(2.1, 0.003)
    assert len(palsu.panggilan) == 2 and umum[0][0] == "SUARA DARURAT: jeritan" and umum[0][2] == "suara_darurat"
    assert catat[-1]["pemicu"] == "suara_keras"


def test_parse_listening_answer_accepts_only_known_events():
    assert parse_dengar('x {"kejadian": "tangis", "keyakinan": 2, "terlihat": "jatuh", "alasan": "menangis"}') == \
        ("tangis", 1.0, "jatuh", "menangis")
    for buruk in ("", "{rusak", '{"kejadian": "marah"}', None):
        assert parse_dengar(buruk)[0] == "tidak_yakin"
    assert "kata_kasar" in KATEGORI and "bukan" in KATEGORI


# ------------------------------------------------------------------------------------------ sambungan
def test_a_cry_for_help_from_the_browser_mic_reaches_the_page_as_an_emergency_and_is_kept_as_training_text(tmp_path):
    from fastapi.testclient import TestClient

    from cloud.ai_cloud import AiCloud
    from cloud.data_latih import DataLatih

    from .test_kata_cloud import dengar, kirim, lingkungan

    palsu = Palsu({DENGAR: {"kejadian": "minta_tolong", "keyakinan": 0.9, "terlihat": "tanpa_gambar", "alasan": "berteriak minta tolong"}})
    latih = tmp_path / "latih"

    def ai(toko):
        r = Router([Penyedia("sumopod", "u-sumo", "k", "haiku", model_suara="gemini-dengar")], panggil=palsu)
        return AiCloud(toko, router=r, data_latih=DataLatih(toko, latih))

    toko, app = lingkungan(tmp_path, "tolong lepasin aku", "x", ai)
    with TestClient(app) as c:
        token = kirim(c)
        toko.atur_sekolah(1, unggah_klip=True)
        kata = dengar(c, token)
    assert (kata["teks"], kata["jenis"]) == ("SUARA DARURAT: teriakan minta tolong", "suara_darurat")
    assert palsu.panggilan[0]["audio"] == 1 and "tolong lepasin aku" in palsu.panggilan[0]["teks"]
    r = toko.ringkasan_ai(0)
    assert r["suara"] == {"minta_tolong": 1} and r["tegas"] == 0                 # suara tidak ikut kecocokan model kamera
    import gzip
    baris = [json.loads(x) for f in latih.glob("*/*.jsonl.gz") for x in gzip.open(f, "rt", encoding="utf-8")]
    assert baris[0]["pemicu"] == "suara_darurat" and baris[0]["teks"] == "tolong lepasin aku"
    toko.tutup()


def test_an_ai_listener_alarm_sounds_on_the_cameras_next_frame_with_ai_as_its_source(tmp_path):
    from cloud.sesi_kamera import SesiKamera, buat_riwayat, catat_kata_kasar
    from cloud.store import Toko
    from sahabat.config import Config
    from sahabat.engine import Engine

    from .test_ai_penentu import PENGATURAN, SANDI, PoseKosong, jpeg

    toko = Toko(tmp_path / "s.db")
    toko.daftar_sekolah("SMP 29", "a@b.id", SANDI)
    riwayat = buat_riwayat(tmp_path / "klip", PENGATURAN)
    jam = [100.0]
    sesi = SesiKamera(Engine(Config(), None, PoseKosong(), riwayat=riwayat), riwayat, toko, toko.perangkat_browser(1),
                      clock=lambda: jam[0])
    sesi.proses(jpeg())
    sesi.alarm({"jenis": "kekerasan", "kejadian": "kekerasan", "keyakinan": 0.9, "alasan": "minta tolong sambil didorong",
                "model": "sumopod/gemini", "pemicu": "suara"})
    jam[0] += 0.5
    assert sesi.proses(jpeg())["bar"] == "kekerasan"
    assert riwayat.list()[0]["sumber"] == "ai"
    rec = catat_kata_kasar(riwayat, jam[0], "", "Mikrofon", "SUARA DARURAT: jeritan", "Pemeriksa: teriak (0.8)", "suara_darurat")
    assert rec.jenis == "suara_darurat"
    riwayat.close()
    toko.tutup()


def test_talk_with_short_pauses_is_not_a_sudden_loud_sound_but_a_scream_over_it_is():
    from cloud.ai_suara import DetektorKeras

    d, pemicu = DetektorKeras(), 0
    for _ in range(20):                                         # 30 detik: 1 detik bicara, 0,5 detik hening
        for _ in range(10):
            pemicu += d.masuk(ucapan(0.1, 0.05))
        for _ in range(5):
            pemicu += d.masuk(ucapan(0.1, 0.0005))
    assert pemicu == 0
    assert sum(d.masuk(ucapan(0.1, 0.9)) for _ in range(5)) == 1

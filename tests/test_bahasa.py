"""Multi-bahasa di sisi server: kata kasar Inggris/Mandarin/Thai, bahasa ucapan, bahasa dan zona waktu sekolah, nomor luar negeri, pesan WhatsApp."""
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from cloud.app import create_app
from cloud.notifikasi import Pemberi
from cloud.store import CloudError, Toko, normalkan_nomor_dunia, zona_sah
from sahabat.config import Config
from sahabat.speech import Heard, HeardWord, judge
from sahabat.words import build_prompt, find_listed_lang, load_words, tokens_lang

ROOT = Path(__file__).resolve().parent.parent


def daftar(b):
    return load_words(ROOT / f"kata-kasar-{b}.txt", b)


def dengar(teks, prob=0.9):
    return [Heard(teks, tuple(HeardWord(t, prob) for t in teks.split()), 0.01, 1.0, -0.2)]


def test_tiga_daftar_terisi_dan_empat_puluh_pertama_adalah_inti():
    for b in ("en", "zh", "th"):
        assert len(daftar(b)) > 80, b
    assert daftar("en")[0] == "fuck" and daftar("zh")[0] == "他妈的" and daftar("th")[0] == "ไอ้เหี้ย"


def test_inggris_cocok_persis_atau_huruf_dipanjangkan_dan_tidak_menyalahkan_kata_biasa():
    en = daftar("en")
    assert find_listed_lang("fuuuck", en, "en") == "fuck" and find_listed_lang("assss", en, "en") == "ass"
    for biasa in ("as", "pass", "class", "assess", "assistant", "bass", "glass", "hello", "analysis", "cockpit", "peacock", "dickens", "scunthorpe"):
        assert find_listed_lang(biasa, en, "en") is None, biasa


def test_judge_inggris_mengenali_kata_kasar():
    v = judge(dengar("you are a stupid bitch"), daftar("en"), Config(), lang="en")
    assert [m.word for m in v.matches] == ["bitch"]
    assert judge(dengar("the class passed the assessment"), daftar("en"), Config(), lang="en").matches == ()


def test_judge_mandarin_mencari_potongan_teks_dan_tidak_menyalahkan_kata_biasa():
    zh = daftar("zh")
    assert [m.word for m in judge(dengar("你 是 个 傻逼 吧"), zh, Config(), lang="zh").matches] == ["傻逼"]
    assert [m.word for m in judge(dengar("你是个傻逼吧"), zh, Config(), lang="zh").matches] == ["傻逼"]            # tanpa spasi
    for biasa in ("滚动条在右边", "垃圾分类很重要", "我们去看电影", "老师好"):
        assert judge(dengar(biasa), zh, Config(), lang="zh").matches == (), biasa


def test_judge_thai_mencari_potongan_teks_dan_tidak_menyalahkan_kata_biasa():
    th = daftar("th")
    assert [m.word for m in judge(dengar("ไอ้เหี้ยมึงทำอะไร"), th, Config(), lang="th").matches][:1] == ["ไอ้เหี้ย"]
    for biasa in ("ห่างไกลมาก", "กะหรี่ปั๊บอร่อย", "เชี่ยวชาญภาษาอังกฤษ", "หีบสมบัติ", "สัตว์เลี้ยงน่ารัก", "สวัสดีครับคุณครู"):
        assert judge(dengar(biasa), th, Config(), lang="th").matches == (), biasa


def test_thai_dan_mandarin_tidak_terkena_batas_kata_per_detik():
    # tulisan tanpa spasi tidak boleh dihitung "terlalu cepat": satu ucapan panjang tetap dinilai
    panjang = "ไอ้เหี้ย" + "ครับ" * 5
    assert judge(dengar(panjang), daftar("th"), Config(), seconds=1.0, lang="th").reason == ""


def test_tokens_thai_menjaga_tanda_nada_dan_vokal():
    assert tokens_lang("ไอ้เหี้ย, มึงนี่ 操你妈! hello", "th") == ["ไอ้เหี้ย", "มึงนี่", "操你妈", "hello"]


def test_petunjuk_pengenal_per_bahasa():
    assert build_prompt(("fuck", "shit"), 40, "en").startswith("Schoolchildren")
    assert "脏话" in build_prompt(("他妈的",), 40, "zh") and "คำหยาบ" in build_prompt(("เหี้ย",), 40, "th")
    assert build_prompt(("asu",), 40).startswith("Percakapan anak sekolah")                        # bawaan Indonesia tidak berubah


def test_listener_memberi_tahu_pengenal_bahasa_selain_indonesia():
    from sahabat.listener import Listener

    class Pengenal:
        def __init__(self):
            self.bahasa = []

        def transcribe(self, audio, prompt, language="id"):
            self.bahasa.append(language)
            return dengar("你是傻逼")

    class Mik:
        def read(self, *a, **k):
            return b""

        def close(self):
            pass

    p = Pengenal()
    ls = Listener(Config(), ROOT / "kata-kasar-zh.txt", lambda: p, lambda *_: Mik(), language="zh")
    assert ls.language == "zh" and ls.words and "脏话" in ls.prompt
    v = ls.hear(np.zeros(16000, np.int16))
    assert p.bahasa == ["zh"] and [m.word for m in v.matches] == ["傻逼"]
    assert Listener(Config(), ROOT / "kata-kasar.txt", lambda: p, lambda *_: Mik(), language="xx").language == "id"       # tak dikenal -> Indonesia


# ---- bahasa dan zona waktu sekolah ----
@pytest.fixture()
def toko(tmp_path):
    t = Toko(tmp_path / "c.db")
    t.daftar_sekolah("SMP 1", "admin1@x.id", "sandi-panjang-123")
    return t


def test_bahasa_dan_zona_waktu_sekolah(toko):
    s = toko.sekolah(1)
    assert s["bahasa"] == "id" and s["zona_waktu"] == "Asia/Jakarta" and toko.bahasa(1) == "id"
    assert toko.atur_regional(1, "th", "Asia/Bangkok")["bahasa"] == "th" and toko.bahasa(1) == "th"
    assert toko.atur_regional(1, zona_waktu="Asia/Shanghai")["bahasa"] == "th"                      # hanya yang diberikan yang berubah
    for buruk in ({"bahasa": "xx"}, {"zona_waktu": "Bukan/Zona"}, {"zona_waktu": "../etc/passwd"}, {"zona_waktu": ""}):
        with pytest.raises(CloudError):
            toko.atur_regional(1, **buruk)
    assert zona_sah("Asia/Bangkok") and not zona_sah("x" * 80) and not zona_sah(None)


def test_endpoint_regional_hanya_admin(toko):
    toko.kelola.tambah_pengguna(1, "guru@x.id", "Guru", "sandi-panjang-123", "guru")
    c = TestClient(create_app(toko, kode_daftar="k"))
    h = lambda e: {"authorization": "Bearer " + c.post("/api/masuk", json={"email": e, "sandi": "sandi-panjang-123"}).json()["token"]}   # noqa: E731
    assert c.post("/api/sekolah/regional", json={"bahasa": "en"}, headers=h("guru@x.id")).status_code == 403
    r = c.post("/api/sekolah/regional", json={"bahasa": "en", "zona_waktu": "Europe/London"}, headers=h("admin1@x.id")).json()
    assert r["ok"] and r["bahasa"] == "en" and c.get("/api/sekolah", headers=h("admin1@x.id")).json()["zona_waktu"] == "Europe/London"
    assert c.post("/api/sekolah/regional", json={"bahasa": "zz"}, headers=h("admin1@x.id")).status_code == 400


# ---- nomor luar negeri ----
@pytest.mark.parametrize("masuk,keluar", [("0812-3456-7890", "6281234567890"), ("+66 81 234 5678", "66812345678"),
                                          ("+86 138 0013 8000", "8613800138000"), ("+1 (415) 555-2671", "14155552671")])
def test_nomor_dunia_diterima(masuk, keluar):
    assert normalkan_nomor_dunia(masuk) == keluar


@pytest.mark.parametrize("buruk", ["66812345678", "+0123456789", "+12", "abc", None, "+66 81; DROP", "+" + "1" * 20])
def test_nomor_dunia_ditolak(buruk):
    assert normalkan_nomor_dunia(buruk) is None


def test_nomor_luar_negeri_tersimpan_di_pengaturan_wa(toko):
    assert toko.atur_wa(1, ["+66 81 234 5678", "081234567890"])["nomor"] == ["66812345678", "6281234567890"]


# ---- pesan WhatsApp per bahasa dan zona waktu ----
def test_pesan_whatsapp_per_bahasa_dan_zona():
    t = 1_798_000_000.0                                    # 2026-12-23 04:26:40 UTC
    id_ = Pemberi.pesan("jatuh", "Lorong", t, "https://x.id")
    assert "JATUH terdeteksi" in id_ and "Kamera: Lorong" in id_ and "WIB" in id_ and "Segera periksa: https://x.id" in id_
    en = Pemberi.pesan("kata_kasar", "Mic", t, "https://x.id", ("Budi",), "en", "Europe/London")
    assert "BAD WORDS heard" in en and "Source: Mic" in en and "Seen: Budi" in en and "Time: 04:26:40, 23-12-2026 GMT" in en and "Check now: https://x.id" in en
    zh = Pemberi.pesan("kekerasan", "走廊", t, "", (), "zh", "Asia/Shanghai")
    assert "检测到暴力迹象" in zh and "摄像头: 走廊" in zh and "12:26:40" in zh and "Sahabat Sekolah" in zh
    th = Pemberi.pesan("kerumunan", "ทางเดิน", t, "https://x.id", (), "th", "Asia/Bangkok")
    assert "กลุ่มคนน่าสงสัย" in th and "11:26:40" in th and "โปรดตรวจสอบทันที" in th
    assert "Time: " in Pemberi.pesan("jatuh", "x", t, "", (), "en", "Zona/Rusak")                          # zona rusak: pesan tetap terkirim


def test_pemberi_memakai_bahasa_sekolah(toko):
    toko.atur_wa(1, ["081234567890"])
    toko.atur_regional(1, "en", "Asia/Singapore")
    terkirim = []
    p = Pemberi(toko, "tok", "https://x.id", kirim=lambda tok, nomor, pesan: (terkirim.append(pesan) or (True, "")), jeda_s=0.0, log=lambda *_: None)
    assert p.beritahu(1, "jatuh", "Hall", 1_798_000_000.0)
    p.tunggu_selesai()
    assert terkirim and "FALL detected" in terkirim[0] and "12:26:40" in terkirim[0]
    p.tes(1)
    assert "notification test" in terkirim[-1]

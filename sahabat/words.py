"""Daftar kata kasar: membaca berkasnya, memecah teks jadi kata, menyensor, dan membuat petunjuk untuk pengenal.

Pencocokan sengaja ketat: "kontrol" dan "kontol" hanya beda satu huruf, jadi tidak ada pencocokan "mirip".
Yang diterima selain kata persis hanya dua hal yang memang terjadi saat orang mengumpat (uji 15 November 2026):
huruf yang dipanjangkan ("anjiiir", "asuuu") dan akhiran pendek ("kontoli", "gobloknya", "asune").
"""
from __future__ import annotations

import functools
import re
import unicodedata
from pathlib import Path
from typing import Collection, Sequence

_WORD = re.compile(r"[a-z]+")
LANG_BEBAS_SPASI = ("zh", "th")          # Mandarin dan Thai tidak memakai spasi antarkata: dicocokkan sebagai potongan teks
BAHASA_KATA = ("id", "en", "zh", "th")
_RUN3 = re.compile(r"(.)\1{2,}")           # tiga huruf sama atau lebih berturut-turut: "fuuuck", "assss"
_BOM = bytes((0xEF, 0xBB, 0xBF))        # tanda awal berkas yang ditambahkan Notepad
PROMPT_LEAD = "Percakapan anak sekolah dengan kata kasar: "
PROMPT_LEAD_BAHASA = {"id": PROMPT_LEAD, "en": "Schoolchildren talking, including bad words: ", "zh": "学生之间的对话，包含脏话：",
                      "th": "บทสนทนาของนักเรียนที่มีคำหยาบ: "}
_RUN = re.compile(r"(.)\1+")            # satu huruf yang diulang berturut-turut
# Akhiran yang boleh menempel di kata terdaftar, yang terpanjang dulu: -nya, -lah, -ne (Jawa), -mu, -ku, -an,
# dan -i / -e yang sering hanya intonasi ("jancokiii"). Sengaja tidak ada -s dan -h: "asus" dan "asuh" kata biasa.
SUFFIXES = ("nya", "lah", "ne", "mu", "ku", "an", "i", "e")
MIN_STEM = 3


def load_words(path: Path, lang: str = "id") -> tuple[str, ...]:
    """Kata-kata dari berkas, menurut urutan baris. Berkas hilang, rusak, atau kosong menghasilkan ().

    Indonesia dan Inggris: hanya baris yang seluruhnya huruf a-z setelah dipangkas dan dijadikan huruf kecil.
    Mandarin dan Thai: huruf apa pun (spasi di dalam baris dibuang, karena ucapannya tidak berspasi).
    Baris berawalan # adalah catatan. Kata dobel diambil sekali.
    """
    bebas = lang in LANG_BEBAS_SPASI
    try:
        raw = Path(path).read_bytes()
    except OSError:
        return ()
    words: list[str] = []
    for line in raw.removeprefix(_BOM).splitlines():
        try:
            word = line.decode("utf-8").strip().lower()
        except UnicodeDecodeError:              # baris berisi byte rusak: lewati barisnya, jangan menebak katanya
            continue
        if bebas:
            word = "".join(word.split())
            ok = bool(word) and not word.startswith("#") and all(_huruf(c) for c in word)
        else:
            ok = bool(word) and not word.startswith("#") and bool(_WORD.fullmatch(word))
        if ok and word not in words:
            words.append(word)
    return tuple(words)


def tokens(text: str) -> list[str]:
    """Kata-kata dalam teks: deretan huruf a-z, huruf kecil."""
    return _WORD.findall(text.lower())


def _huruf(c: str) -> bool:
    """Huruf atau tanda gabung (tanda nada dan vokal Thai termasuk kategori M, bukan huruf)."""
    return unicodedata.category(c)[0] in "LM"


def tokens_lang(text: str, lang: str = "id") -> list[str]:
    """Potongan teks menurut bahasa: a-z untuk Indonesia/Inggris; Mandarin dan Thai dipecah di tanda baca dan spasi saja."""
    if lang in LANG_BEBAS_SPASI:
        potongan, sekarang = [], []
        for c in text.casefold():
            if unicodedata.category(c)[0] in "LMN":      # huruf, tanda gabung (nada dan vokal Thai), angka
                sekarang.append(c)
            elif sekarang:
                potongan.append("".join(sekarang)); sekarang = []
        if sekarang:
            potongan.append("".join(sekarang))
        return potongan
    return tokens(text)


def find_listed_lang(token: str, words: Collection[str], lang: str = "id") -> str | None:
    """Seperti find_listed, menurut bahasa. Inggris: persis, atau setelah huruf yang dipanjangkan (3+ kali) dirapatkan; sengaja tanpa
    perapatan huruf ganda dan tanpa akhiran ("ass" tidak boleh cocok dengan "as"). Mandarin/Thai: lihat find_in_text."""
    if lang == "en":
        if token in words:
            return token
        for kandidat in (_RUN3.sub(r"\1\1", token), _RUN3.sub(r"\1", token)):
            if kandidat in words:
                return kandidat
        return None
    if lang in LANG_BEBAS_SPASI:
        return find_in_text(token, words)
    return find_listed(token, words)


def find_in_text(text: str, words: Collection[str]) -> str | None:
    """Kata terdaftar pertama yang menjadi potongan `text` (untuk bahasa tanpa spasi), atau None."""
    for w in words:
        if w and w in text:
            return w
    return None


def _squeeze(word: str) -> str:
    """Huruf berulang dirapatkan: anjiiir -> anjir, assshole -> ashole."""
    return _RUN.sub(r"\1", word)


@functools.lru_cache(maxsize=8)
def _index(words: tuple[str, ...]) -> dict[str, str]:
    """Bentuk rapat -> kata terdaftar; bila dua kata rapatnya sama, yang lebih atas di daftar yang dipakai."""
    return {_squeeze(w): w for w in reversed(words)}


def find_listed(token: str, words: Collection[str]) -> str | None:
    """Kata terdaftar yang dimaksud `token` (huruf kecil), atau None.

    Urutannya: sama persis; sama setelah huruf berulang dirapatkan; lalu kata terdaftar + satu akhiran pendek.
    """
    if token in words:
        return token
    index = _index(tuple(words))
    squeezed = _squeeze(token)
    if squeezed in index:
        return index[squeezed]
    for suffix in SUFFIXES:
        stem = squeezed[:-len(suffix)]
        if squeezed.endswith(suffix) and len(stem) >= MIN_STEM and stem in index:
            return index[stem]
    return None


def censor(word: str) -> str:
    """Huruf pertama dan terakhir, sisanya bintang: anjir -> a***r."""
    if len(word) <= 2:
        return word[:1] + "*"
    return word[0] + "*" * (len(word) - 2) + word[-1]


def build_prompt(words: Sequence[str], limit: int, lang: str = "id") -> str:
    """Petunjuk kata untuk pengenal ucapan; tanpa itu ia menulis "go blog" dan "kancuk"."""
    chosen = list(words)[:limit]
    sambung, titik = ("、", "。") if lang == "zh" else (", ", ".")
    return PROMPT_LEAD_BAHASA.get(lang, PROMPT_LEAD) + sambung.join(chosen) + titik if chosen else ""

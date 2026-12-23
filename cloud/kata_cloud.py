"""Pemeriksa kedua untuk peringatan kata kasar di cloud: mengurangi salah-alarm TANPA mengorbankan kata kasar yang benar.

Penyebab utama salah-alarm: pengenal ucapan diberi "petunjuk" berisi daftar kata kasar (supaya menulis "goblok", bukan "go blog"), dan
saat suara tidak jelas ia kadang MENYALIN petunjuk itu: daftar kata terdaftar dipisah koma, sering dengan frasa "kata kasar" dari petunjuk
dan keyakinan per kata hampir nol, padahal yang diucapkan kalimat biasa. Dua lapis pemeriksaan:

1. Penjaga salinan-petunjuk (lokal, tanpa biaya): ucapan dibuang bila memuat >= 4 kata terdaftar berbeda atau frasa "kata kasar".
   Diukur 15 Desember 2026 (suara sintetis, derau dan gema, 96 kata kasar dan 36 ucapan bersih): 73 dari 96 kata kasar tetap terdeteksi
   (tanpa penjaga: 75; aplikasi lokal lama: 65) dan salah-alarm turun dari 6 ke 3.
   PERNAH DICOBA DAN DIBUANG: mengenali ulang ucapan TANPA petunjuk dan mewajibkan kata muncul di sana. Itu menurunkan kata kasar yang
   terdeteksi dari 75 ke 29 (gema: hampir nol), karena tanpa petunjuk Whisper kecil tidak bisa mengeja kata kasar. Jangan diulang.
2. Penilaian pemeriksa atas TEKS (bukan suara, bukan gambar), hanya bila admin sekolah menyalakan pemeriksa. Peringatan dibuang HANYA bila pemeriksa yakin
   (>= 0,7) ini bukan kata kasar (mis. "kontrol", "asus", "asuh"). Ragu, gagal, atau kuota habis = peringatan tetap diumumkan.
   Di server cloud yang punya pemeriksa, lapis kedua ini digantikan pemeriksa pendengar (cloud/ai_suara.py), yang mendengar suaranya juga; kelas ini
   tetap dipakai bila server tidak punya kunci layanan pemeriksa (hanya penjaga salinan-petunjuk yang berlaku).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Callable

from sahabat import ai_penilai
from sahabat.speech import Verdict
from sahabat.words import tokens

AMBANG_BUKAN = 0.7                  # pemeriksa harus yakin sebesar ini bahwa itu BUKAN kata kasar agar peringatan dibuang
MAKS_TEKS = 300
TIMEOUT_S = 8.0

PROMPT = (
    "Anda membantu guru SMP memeriksa peringatan kata kasar. Teks berikut adalah hasil pengenalan suara otomatis dari ruang kelas. "
    "Pengenal diberi petunjuk daftar kata kasar sehingga kadang menulis kata kasar yang sebenarnya tidak diucapkan, dan bisa salah dengar. "
    "Kata yang dicurigai: {kata}.\n"
    "Teks: \"{teks}\"\n"
    "Pertanyaan: apakah ucapan ini benar-benar mengandung umpatan atau kata kasar? BUKAN kata kasar: kata biasa yang mirip "
    "(mis. kontrol, asus, asuh), nama orang atau tempat, kutipan pelajaran, atau salah dengar karena derau. Jangan menebak identitas "
    "siapa pun. Jawab HANYA satu objek JSON: {{\"kasar\": \"ya\" | \"bukan\" | \"tidak_yakin\", \"keyakinan\": angka 0 sampai 1, "
    "\"alasan\": paling banyak 15 kata bahasa Indonesia, jangan mengutip kata kasarnya}}. Bila ragu, jawab \"tidak_yakin\"."
)


@dataclass
class JawabanKata:
    kasar: str                      # ya | bukan | tidak_yakin
    keyakinan: float = 0.0
    alasan: str = ""


def parse_kata(teks: str) -> JawabanKata | None:
    cocok = re.search(r"\{.*\}", teks or "", re.DOTALL)
    try:
        d = json.loads(cocok.group(0)) if cocok else None
    except ValueError:
        return None
    if not isinstance(d, dict) or d.get("kasar") not in ("ya", "bukan", "tidak_yakin"):
        return None
    try:
        yakin = min(1.0, max(0.0, float(d.get("keyakinan", 0.0))))
    except (TypeError, ValueError):
        yakin = 0.0
    return JawabanKata(d["kasar"], yakin, str(d.get("alasan", ""))[:200])


MAKS_KATA_SALINAN = 4


def salinan_petunjuk(verdict: Verdict) -> bool:
    """Ucapan yang tampaknya salinan petunjuk pengenal, bukan ucapan sungguhan: banyak kata terdaftar berbeda sekaligus, atau frasa
    'kata kasar' (kata pembuka petunjuk) muncul di teks."""
    if len(verdict.matches) >= MAKS_KATA_SALINAN:
        return True
    toks = tokens(verdict.text)
    return any(a == "kata" and b == "kasar" for a, b in zip(toks, toks[1:]))


class KonfirmasiKata:
    """Dipasang ke Listener (parameter `konfirmasi`). Dipanggil hanya untuk ucapan yang sudah memuat kata terdaftar."""

    def __init__(self, ai=None, sekolah_id: int = 0) -> None:
        self.ai, self.sekolah_id = ai, sekolah_id

    def __call__(self, audio, verdict: Verdict) -> Verdict:
        if salinan_petunjuk(verdict):
            return Verdict((), "salinan_petunjuk", verdict.text)
        note = ""
        if self.ai is not None:
            j = self.ai.nilai_kata(self.sekolah_id, verdict.text, [m.word for m in verdict.matches])
            if j is not None:
                if j.kasar == "bukan" and j.keyakinan >= AMBANG_BUKAN:
                    return Verdict((), "ai_bukan", verdict.text)
                note = "Pemeriksa: " + {"ya": "kasar", "bukan": "kemungkinan bukan kasar", "tidak_yakin": "ragu"}[j.kasar] + (
                    f" ({j.keyakinan:.1f})" if j.keyakinan else "")
        return Verdict(verdict.matches, "", verdict.text, note)


def tanya_kata(panggil: Callable, model: str, kunci: str, url: str, teks: str, kata: list[str]) -> JawabanKata | None:
    """Satu pertanyaan ke pemeriksa (teks saja). None bila gagal apa pun sebabnya."""
    isi = PROMPT.format(kata=", ".join(kata), teks=teks[:MAKS_TEKS].replace('"', "'"))
    try:
        jawab, *_ = panggil(model, [{"type": "text", "text": isi}], kunci, url, TIMEOUT_S)
    except Exception:
        return None
    return parse_kata(jawab)

"""Pemeriksa kedua untuk peringatan kata kasar di cloud: mengurangi salah-alarm.

Penyebab utama salah-alarm: pengenal ucapan diberi "petunjuk" berisi daftar kata kasar (supaya menulis "goblok", bukan "go blog"),
dan saat suara tidak jelas ia kadang MENULIS kata dari petunjuk itu. Dua lapis pemeriksaan sebelum guru diperingatkan:

1. Pemeriksaan ulang tanpa petunjuk. Ucapan yang sama dikenali sekali lagi tanpa daftar kata kasar. Kata yang diumumkan harus ikut
   terdengar di sini (sama, mirip satu huruf, atau gabungan dua kata seperti "go blog"). Bila tidak, itu karangan pengenal: dibuang.
2. Penilaian AI atas TEKS (bukan suara dan bukan gambar), hanya bila admin sekolah menyalakan AI. Teks hasil pengenalan dikirim sebentar
   untuk ditanya: apakah ini benar-benar umpatan, atau kata biasa yang mirip ("kontrol", "asus", "asuh"). Peringatan dibuang HANYA
   bila AI yakin ini bukan kata kasar; ragu, gagal, atau kuota habis = peringatan tetap diumumkan. Teks tidak disimpan di mana pun.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Callable

from sahabat import ai_penilai
from sahabat.speech import Verdict
from sahabat.words import _squeeze, find_listed, tokens

AMBANG_BUKAN = 0.7                  # AI harus yakin sebesar ini bahwa itu BUKAN kata kasar agar peringatan dibuang
MAKS_TEKS = 300
TIMEOUT_S = 8.0

PROMPT = (
    "Anda membantu guru SMP memeriksa peringatan kata kasar. Teks berikut adalah hasil pengenalan suara otomatis dari ruang kelas "
    "dan bisa salah dengar. Kata yang dicurigai: {kata}.\n"
    "Teks A (dikenali tanpa petunjuk, lebih dapat dipercaya): \"{netral}\"\n"
    "Teks B (dikenali dengan petunjuk daftar kata kasar, bisa memuat kata yang sebenarnya tidak diucapkan): \"{petunjuk}\"\n"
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


def _beda_satu(a: str, b: str) -> bool:
    """Jarak sunting paling banyak 1 (ganti, tambah, atau hapus satu huruf)."""
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) == 1
    pendek, panjang = (a, b) if len(a) < len(b) else (b, a)
    return any(panjang[:i] + panjang[i + 1:] == pendek for i in range(len(panjang)))


def ada_di_teks(kata: str, teks: str, daftar: tuple[str, ...]) -> bool:
    """Apakah `kata` (atau kata terdaftar lain) benar-benar terdengar di `teks` hasil pengenalan tanpa petunjuk."""
    toks = tokens(teks)
    calon = toks + [toks[i] + toks[i + 1] for i in range(len(toks) - 1)]          # "go blog" -> "goblog"
    for c in calon:
        if find_listed(c, daftar) is not None:                                      # kata terdaftar mana pun sudah cukup
            return True
        if len(kata) >= 5 and len(c) >= 4 and _beda_satu(_squeeze(c), _squeeze(kata)):
            return True
    return False


class KonfirmasiKata:
    """Dipasang ke Listener (parameter `konfirmasi`). Dipanggil hanya untuk ucapan yang sudah memuat kata terdaftar."""

    def __init__(self, pengenal, daftar: tuple[str, ...], ai=None, sekolah_id: int = 0) -> None:
        self.pengenal, self.daftar, self.ai, self.sekolah_id = pengenal, tuple(daftar), ai, sekolah_id

    def __call__(self, audio, verdict: Verdict) -> Verdict:
        netral = " ".join(h.text for h in self.pengenal.pastikan().transcribe(audio, ""))      # tanpa petunjuk kata kasar
        tersisa = tuple(m for m in verdict.matches if ada_di_teks(m.word, netral, self.daftar))
        if not tersisa:
            return Verdict((), "tidak_terkonfirmasi", verdict.text)
        note = ""
        if self.ai is not None:
            j = self.ai.nilai_kata(self.sekolah_id, netral, verdict.text, [m.word for m in tersisa])
            if j is not None:
                if j.kasar == "bukan" and j.keyakinan >= AMBANG_BUKAN:
                    return Verdict((), "ai_bukan", verdict.text)
                note = "AI: " + {"ya": "kasar", "bukan": "kemungkinan bukan kasar", "tidak_yakin": "ragu"}[j.kasar] + (
                    f" ({j.keyakinan:.1f})" if j.keyakinan else "")
        return Verdict(tersisa, "", verdict.text, note)


def tanya_kata(panggil: Callable, model: str, kunci: str, url: str, netral: str, petunjuk: str, kata: list[str]) -> JawabanKata | None:
    """Satu pertanyaan ke AI (teks saja). None bila gagal apa pun sebabnya."""
    isi = PROMPT.format(kata=", ".join(kata), netral=netral[:MAKS_TEKS].replace('"', "'"), petunjuk=petunjuk[:MAKS_TEKS].replace('"', "'"))
    try:
        teks, *_ = panggil(model, [{"type": "text", "text": isi}], kunci, url, TIMEOUT_S)
    except Exception:
        return None
    return parse_kata(teks)

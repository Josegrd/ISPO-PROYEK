"""Pendapat kedua dari model AI (VLM cloud) atas gambar yang SUDAH disamarkan: apakah ini indikasi kekerasan fisik?

Memakai format OpenAI Chat Completions (gerbang seperti SumoPod, atau penyedia lain yang kompatibel). Tidak menambah
paket baru: hanya httpx. Kunci API dibaca dari berkas (bawaan ~/.config/sahabat/ai.key, atau SAHABAT_AI_KEY_FILE),
tidak pernah dari kode, tidak pernah dicetak, dan tidak pernah dicatat.

Aturan keputusan (lihat `keputusan`): alarm hanya BOLEH diredam bila AI menjawab "bukan" dengan keyakinan di atas ambang.
Semua keadaan lain (ragu, galat, terlambat, jawaban tak sah) membunyikan alarm: bila ragu, bunyikan.
"""
from __future__ import annotations

import base64
import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

URL_BAWAAN = "https://ai.sumopod.com/v1"
KUNCI_BAWAAN = Path.home() / ".config" / "sahabat" / "ai.key"
TIMEOUT_S = 20.0
KEJADIAN = ("kekerasan", "bukan", "tidak_yakin")
MAX_ALASAN = 300
AMBANG_REDAM = 0.8

PROMPT = (
    "Anda membantu guru memeriksa peringatan dini dari kamera kelas. Gambar-gambar berikut berurutan dari satu kamera; "
    "wajah sengaja dipikselkan. Pertanyaan: apakah ada indikasi kekerasan fisik (memukul, menendang, mendorong keras, "
    "mencekik) antara orang-orang di gambar? Gerakan ramah (tos, rangkul, pelukan, bercanda ringan, berlari, olahraga, "
    "menjatuhkan barang) BUKAN kekerasan. Jangan menebak identitas siapa pun. Jawab HANYA satu objek JSON: "
    '{"kejadian": "kekerasan" | "bukan" | "tidak_yakin", "keyakinan": angka 0 sampai 1, '
    '"alasan": paling banyak 20 kata bahasa Indonesia berdasarkan gerakan yang terlihat}. '
    'Bila gambar kurang jelas atau Anda ragu, jawab "tidak_yakin".'
)


@dataclass
class Jawaban:
    kejadian: str            # kekerasan | bukan | tidak_yakin | galat
    keyakinan: float = 0.0
    alasan: str = ""
    token_masuk: int = 0
    token_keluar: int = 0
    detik: float = 0.0
    galat: str = ""


def baca_kunci(path: Path | None = None, env=os.environ) -> str | None:
    """Kunci dari berkas; None bila tidak ada atau kosong."""
    target = Path(path or env.get("SAHABAT_AI_KEY_FILE") or KUNCI_BAWAAN)
    try:
        key = target.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return key or None


def parse_jawaban(teks: str) -> tuple[str, float, str]:
    """(kejadian, keyakinan, alasan) dari teks jawaban model; jawaban tak sah menjadi tidak_yakin."""
    match = re.search(r"\{.*\}", teks or "", re.DOTALL)
    try:
        data = json.loads(match.group(0)) if match else None
    except ValueError:
        data = None
    if not isinstance(data, dict) or data.get("kejadian") not in KEJADIAN:
        return "tidak_yakin", 0.0, "jawaban model tidak sah"
    try:
        confidence = min(1.0, max(0.0, float(data.get("keyakinan", 0.0))))
    except (TypeError, ValueError):
        confidence = 0.0
    return data["kejadian"], confidence, str(data.get("alasan", ""))[:MAX_ALASAN]


def keputusan(j: Jawaban, ambang: float = AMBANG_REDAM) -> str:
    """"redam" hanya bila AI yakin ini BUKAN kekerasan; selain itu "bunyi" (bila ragu, bunyikan)."""
    return "redam" if j.kejadian == "bukan" and j.keyakinan >= ambang else "bunyi"


def isi_gambar(frames: list[bytes], teks: str = PROMPT) -> list[dict]:
    content: list[dict] = [{"type": "text", "text": teks}]
    for data in frames:
        content.append({"type": "image_url",
                        "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(data).decode()}})
    return content


_CARA: dict[tuple[str, str], int] = {}   # (url, model) -> bentuk permintaan yang terakhir diterima


def panggil(model: str, content: list[dict], kunci: str, url: str = URL_BAWAAN, timeout: float = TIMEOUT_S,
            client: httpx.Client | None = None) -> tuple[str, int, int, float]:
    """Satu panggilan chat: (teks, token_masuk, token_keluar, detik). httpx.HTTPError atau ValueError bila gagal.

    Mode "berpikir" dimatikan dulu (reasoning_effort none): tanpa itu sebagian model menghabiskan seluruh jatah token
    untuk berpikir dan jawabannya kosong. Model yang menolak parameter itu (400) dicoba dengan bentuk berikutnya;
    bentuk yang diterima diingat per model supaya tidak ada penolakan berulang."""
    own = client is None
    http = client or httpx.Client(timeout=timeout)
    base = {"model": model, "messages": [{"role": "user", "content": content}]}
    attempts = ({**base, "temperature": 0, "max_tokens": 500, "reasoning_effort": "none"},
                {**base, "temperature": 0, "max_tokens": 500},
                {**base, "max_completion_tokens": 900})          # beberapa model menolak temperature atau max_tokens
    kunci_cara = (url, model)
    started = time.monotonic()
    try:
        for i in range(_CARA.get(kunci_cara, 0), len(attempts)):
            response = http.post(url.rstrip("/") + "/chat/completions", json=attempts[i],
                                 headers={"Authorization": "Bearer " + kunci})
            if response.status_code == 400 and i < len(attempts) - 1:
                continue
            response.raise_for_status()
            _CARA[kunci_cara] = i
            body = response.json()
            choice = body["choices"][0]
            text = choice["message"].get("content") or ""
            if not text.strip() and choice.get("finish_reason") == "length":
                raise ValueError("jawaban terpotong batas token")
            usage = body.get("usage") or {}
            return text, int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0)), time.monotonic() - started
        raise ValueError("permintaan ditolak (400)")
    finally:
        if own:
            http.close()


def tanya(frames: list[bytes], model: str, kunci: str, url: str = URL_BAWAAN, timeout: float = TIMEOUT_S,
          client: httpx.Client | None = None) -> Jawaban:
    """Pendapat kedua atas gambar tersamarkan. Tidak pernah melempar galat: kegagalan menjadi kejadian "galat"."""
    started = time.monotonic()
    try:
        text, tin, tout, secs = panggil(model, isi_gambar(frames), kunci, url, timeout, client)
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as exc:
        return Jawaban("galat", detik=time.monotonic() - started, galat=type(exc).__name__)
    kejadian, keyakinan, alasan = parse_jawaban(text)
    return Jawaban(kejadian, keyakinan, alasan, tin, tout, secs)

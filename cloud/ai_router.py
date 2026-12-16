"""Router penyedia AI: SumoPod, OpenAI, dan Qwen (DashScope) dengan format OpenAI Chat Completions yang sama.

- Urutan dicoba sesuai SAHABAT_AI_URUTAN (bawaan sumopod,openai,qwen); penyedia tanpa kunci dilewati.
- Galat atau kelambatan di satu penyedia: langsung pindah ke penyedia berikutnya pada panggilan yang sama.
- Pemutus per penyedia: setelah beberapa galat beruntun, penyedia itu diistirahatkan sebentar lalu dicoba lagi.
- Dua tingkat model per penyedia: "cepat" (murah, untuk penyaringan) dan "kuat" (untuk konfirmasi). Konfirmasi boleh meminta
  penyedia LAIN dari penilai pertama (pendapat yang benar-benar kedua).
- Tingkat "suara": hanya penyedia yang punya model pendengar (menerima input_audio). Bawaan hanya SumoPod (Gemini); penyedia
  lain bisa diberi lewat env *_MODEL_SUARA. Haiku dan GPT-4.1 tidak bisa mendengar.
- Kunci hanya dari env (atau berkas yang disebut env); tidak pernah dicetak, dicatat, atau dikirim ke halaman.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Callable

import httpx

from sahabat import ai_penilai

GALAT_BERUNTUN_MAKS = 3
ISTIRAHAT_S = 120.0

# nama -> (env kunci, env url, url bawaan, env model cepat, model cepat bawaan, env model kuat, model kuat bawaan,
#          env model suara, model suara bawaan)
PENYEDIA = {
    "sumopod": ("SAHABAT_AI_KEY", "SAHABAT_AI_URL", ai_penilai.URL_BAWAAN,
                "SAHABAT_AI_MODEL", "claude-haiku-5-5", "SAHABAT_AI_MODEL_KUAT", "gemini/gemini-3.5-flash",
                "SAHABAT_AI_MODEL_SUARA", "gemini/gemini-3.5-flash"),
    "openai": ("SAHABAT_OPENAI_KEY", "SAHABAT_OPENAI_URL", "https://api.openai.com/v1",
               "SAHABAT_OPENAI_MODEL", "gpt-4.1-mini", "SAHABAT_OPENAI_MODEL_KUAT", "gpt-4.1",
               "SAHABAT_OPENAI_MODEL_SUARA", ""),
    "qwen": ("SAHABAT_QWEN_KEY", "SAHABAT_QWEN_URL", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
             "SAHABAT_QWEN_MODEL", "qwen-vl-plus", "SAHABAT_QWEN_MODEL_KUAT", "qwen-vl-max",
             "SAHABAT_QWEN_MODEL_SUARA", ""),
}
URUTAN_BAWAAN = "sumopod,openai,qwen"


@dataclass
class Penyedia:
    nama: str
    url: str
    kunci: str = field(repr=False)
    model_cepat: str
    model_kuat: str = ""                       # kosong = sama dengan model cepat
    model_suara: str = ""                      # kosong = penyedia ini tidak dipakai untuk mendengar

    def model(self, tingkat: str) -> str:
        if tingkat == "suara":
            return self.model_suara
        return self.model_kuat if tingkat == "kuat" and self.model_kuat else self.model_cepat


@dataclass
class Balasan:
    teks: str
    penyedia: str
    model: str
    token_masuk: int = 0
    token_keluar: int = 0
    detik: float = 0.0


class SemuaGagal(Exception):
    """Tidak ada penyedia yang menjawab (semua galat, diistirahatkan, atau tidak ada kunci)."""


class Router:
    def __init__(self, penyedia: list[Penyedia], panggil: Callable = ai_penilai.panggil,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.penyedia = [p for p in penyedia if p.kunci]
        self._panggil, self._clock = panggil, clock
        self._kunci = threading.Lock()
        self._galat: dict[str, int] = {p.nama: 0 for p in self.penyedia}
        self._istirahat: dict[str, float] = {p.nama: float("-inf") for p in self.penyedia}
        self._statistik: dict[str, dict] = {p.nama: {"panggilan": 0, "galat": 0, "detik": 0.0, "token_masuk": 0, "token_keluar": 0,
                                                     "galat_terakhir": ""} for p in self.penyedia}

    @property
    def ada(self) -> bool:
        return bool(self.penyedia)

    @property
    def bisa_mendengar(self) -> bool:
        return any(p.model_suara for p in self.penyedia)

    @property
    def model_utama(self) -> str:
        return self.penyedia[0].model_cepat if self.penyedia else ""

    @classmethod
    def dari_env(cls, env, **kw) -> "Router":
        urutan = [n.strip().lower() for n in (env.get("SAHABAT_AI_URUTAN") or URUTAN_BAWAAN).split(",") if n.strip()]
        daftar = []
        for nama in dict.fromkeys(urutan):
            if nama not in PENYEDIA:
                continue
            e_kunci, e_url, url, e_cepat, cepat, e_kuat, kuat, e_suara, suara = PENYEDIA[nama]
            kunci = (env.get(e_kunci) or "").strip()
            if not kunci and nama == "sumopod" and env.get("SAHABAT_AI_KEY_FILE"):
                kunci = ai_penilai.baca_kunci(env=env) or ""
            if kunci:
                daftar.append(Penyedia(nama, (env.get(e_url) or url).strip(), kunci, (env.get(e_cepat) or cepat).strip(),
                                       (env.get(e_kuat) or kuat).strip(), (env.get(e_suara) or suara).strip()))
        return cls(daftar, **kw)

    def _urutan(self, hindari: str | None) -> list[Penyedia]:
        """Penyedia yang tidak sedang istirahat, yang dihindari ditaruh paling belakang (tetap dipakai bila hanya itu yang ada)."""
        now = self._clock()
        with self._kunci:
            hidup = [p for p in self.penyedia if now >= self._istirahat[p.nama]]
        return [p for p in hidup if p.nama != hindari] + [p for p in hidup if p.nama == hindari]

    def panggil(self, content: list[dict], tingkat: str = "cepat", hindari: str | None = None,
                timeout: float = ai_penilai.TIMEOUT_S, batas_waktu: float | None = None) -> Balasan:
        """Satu pertanyaan; dicoba ke penyedia berikutnya bila gagal. SemuaGagal bila tidak ada yang menjawab.
        batas_waktu (detik monotonic): jangan memulai percobaan baru bila sisa waktunya kurang dari 2 detik."""
        urutan = [p for p in self._urutan(hindari) if p.model(tingkat)]
        if not urutan:
            raise SemuaGagal("tidak ada penyedia yang siap")
        for p in urutan:
            sisa = timeout if batas_waktu is None else min(timeout, batas_waktu - self._clock())
            if sisa < 2.0:
                break
            model = p.model(tingkat)
            mulai = self._clock()
            try:
                teks, tin, tout, detik = self._panggil(model, content, p.kunci, p.url, sisa)
            except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, OSError) as exc:
                self._gagal(p.nama, type(exc).__name__)
                continue
            self._berhasil(p.nama, tin, tout, self._clock() - mulai)
            return Balasan(teks, p.nama, model, tin, tout, detik)
        raise SemuaGagal("semua penyedia gagal")

    def bisa_konfirmasi(self, b: Balasan) -> bool:
        """Ada pendapat lain yang berbeda dari balasan pertama: penyedia lain yang siap, atau model kuat yang berbeda di penyedia yang sama."""
        for p in self._urutan(None):
            if p.nama != b.penyedia or p.model("kuat") != b.model:
                return True
        return False

    def _gagal(self, nama: str, sebab: str) -> None:
        with self._kunci:
            st = self._statistik[nama]
            st["panggilan"] += 1
            st["galat"] += 1
            st["galat_terakhir"] = sebab
            self._galat[nama] += 1
            if self._galat[nama] >= GALAT_BERUNTUN_MAKS:
                self._istirahat[nama] = self._clock() + ISTIRAHAT_S
                self._galat[nama] = 0

    def _berhasil(self, nama: str, tin: int, tout: int, detik: float) -> None:
        with self._kunci:
            st = self._statistik[nama]
            st["panggilan"] += 1
            st["detik"] += detik
            st["token_masuk"] += int(tin)
            st["token_keluar"] += int(tout)
            self._galat[nama] = 0

    def status(self) -> list[dict]:
        """Untuk panel superadmin (tanpa kunci)."""
        now = self._clock()
        with self._kunci:
            out = []
            for p in self.penyedia:
                st = self._statistik[p.nama]
                berhasil = st["panggilan"] - st["galat"]
                out.append({"nama": p.nama, "model_cepat": p.model_cepat, "model_kuat": p.model("kuat"), "model_suara": p.model_suara,
                            "istirahat_s": max(0, round(self._istirahat[p.nama] - now)) if now < self._istirahat[p.nama] else 0,
                            "panggilan": st["panggilan"], "galat": st["galat"], "galat_terakhir": st["galat_terakhir"],
                            "rata_detik": round(st["detik"] / berhasil, 1) if berhasil else None,
                            "token_masuk": st["token_masuk"], "token_keluar": st["token_keluar"]})
            return out

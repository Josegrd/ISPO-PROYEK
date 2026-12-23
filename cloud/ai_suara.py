"""pemeriksa pendengar: bullying verbal dan suara darurat dinilai pemeriksa yang MENDENGAR potongan suara (Gemini lewat router, tingkat "suara").

Pemicu murah tetap berjalan di server, dan pemeriksa hanya dipanggil saat ada pemicu:
1. Kata terdaftar (kata-kasar.txt) dikenali Whisper -> pemeriksa mendengar ucapan itu (+ teks 30 detik terakhir). Peringatan hanya dibuang
   bila pemeriksa yakin >= 0,7 itu BUKAN kata kasar; pemeriksa galat, ragu, atau mode "catat" = peringatan tetap diumumkan (bila ragu, bunyikan).
2. Kata minta tolong ("tolong", "ampun", "lepasin", ...) -> pemeriksa mendengar potongan suara, ditambah gambar kamera saat itu bila ada.
3. Bunyi keras mendadak (>= 15 dB di atas median kebisingan 10 detik terakhir, selama >= 0,3 detik) -> 2 detik kemudian pemeriksa mendengar 5 detik terakhir
   (+ gambar). Tertawa, sorak, dan suara benda dijawab "bukan" oleh pemeriksa dan tidak diumumkan.
4. Percakapan biasa: tiap 15 detik (bila ada >= 4 kata baru) TEKS 30 detik terakhir dibaca model murah untuk ejekan, ancaman, dan
   pengucilan yang tidak memakai kata terdaftar. Yang dicurigai dikonfirmasi dengan mendengar suaranya.
Pemicu 2-4 hanya pada mode pemeriksa "penuh" (diatur superadmin per akun). Semua hanya untuk akun yang menyalakan pemeriksa (butuh Simpan klip).

Yang dikirim ke pemeriksa: potongan suara asli (WAV 16 kHz, paling lama 10 detik), teks pengenal, dan gambar kamera dengan kepala dipikselkan.
Yang disimpan (bahan latih, hanya saat pemeriksa aktif): teks pengenal 30 detik, label pemeriksa, keyakinan, dan pemicu. Suara tidak disimpan di sini
(rekaman suara di sekitar kejadian tetap diatur pilihan sekolah sendiri).
"""
from __future__ import annotations

import base64
import io
import json
import math
import re
import threading
import time
import wave
from collections import deque
from typing import Callable

import numpy as np

from sahabat.speech import Verdict
from sahabat.words import tokens

from .ai_penentu import isi_gambar
from .ai_router import Balasan, Router, SemuaGagal
from .kata_cloud import salinan_petunjuk

RATE = 16000
KATEGORI_VERBAL = ("kata_kasar", "ejekan", "ancaman", "pengucilan")
KATEGORI_DARURAT = ("minta_tolong", "teriak", "tangis")
KATEGORI = KATEGORI_VERBAL + KATEGORI_DARURAT + ("bukan", "tidak_yakin")
LABEL = {"kata_kasar": "kata kasar", "ejekan": "ejekan", "ancaman": "ancaman", "pengucilan": "pengucilan",
         "minta_tolong": "teriakan minta tolong", "teriak": "jeritan", "tangis": "tangisan"}
KATA_DARURAT = frozenset({"tolong", "toloong", "tolongg", "tulung", "ampun", "ampuun", "lepasin", "lepaskan", "help"})

AMBANG_BUKAN = 0.7          # kata terdaftar dibuang hanya bila pemeriksa seyakin ini bahwa itu bukan kata kasar
AMBANG_UMUM = 0.6           # temuan pemeriksa sendiri (tanpa kata terdaftar) diumumkan bila seyakin ini
AMBANG_TEKS_SAJA = 0.75     # temuan dari teks saja (Pemeriksa tidak bisa mendengar) harus lebih yakin
KONTEKS_S = 30.0
JEDA_TEKS_S = 15.0
MIN_KATA_TEKS = 4
JEDA_UMUM_S = 20.0          # satu jenis peringatan dari pemeriksa paling banyak sekali per 20 detik per sumber suara
PENYANGGA_S = 12.0
KLIP_S = 5.0
KLIP_MAKS_S = 10.0
NAIK_DB = 15.0
LANTAI_DB = -32.0
BLOK_KERAS = 3
TUNDA_KERAS_S = 2.0
JEDA_KERAS_S = 8.0
PEMANASAN_BLOK = 20
JENDELA_DASAR = 100           # 10 detik blok 0,1 detik
TENGGAT_S = 12.0
TENGGAT_KONFIRMASI_S = 8.0
MAKS_KONTEKS_HURUF = 700

_DAFTAR = ("kata_kasar (umpatan atau makian), ejekan (menghina fisik, nama, keluarga, atau merendahkan), ancaman (akan menyakiti, "
           "memalak, menakut-nakuti), pengucilan (mengusir, melarang ikut bergabung), minta_tolong (berteriak minta tolong atau ampun), "
           "teriak (jeritan ketakutan atau kesakitan), tangis (menangis)")
_BUKAN = ("BUKAN kejadian: tertawa, sorak saat olahraga atau bermain, bercanda yang jelas akrab, guru mengajar atau menegur, "
          "nyanyian, musik, suara benda, atau kata biasa yang mirip kata kasar (mis. asus, kontrol, asuh).")
_JSON = ('Jangan menebak identitas siapa pun dan jangan mengutip kata kasarnya. Jawab HANYA satu objek JSON: '
         '{{"kejadian": "kata_kasar" | "ejekan" | "ancaman" | "pengucilan" | "minta_tolong" | "teriak" | "tangis" | "bukan" | '
         '"tidak_yakin", "keyakinan": angka 0 sampai 1, "terlihat": "kekerasan" | "jatuh" | "tidak" | "tanpa_gambar", '
         '"alasan": paling banyak 20 kata bahasa Indonesia}}. Bila ragu, jawab "tidak_yakin".')
PROMPT_DENGAR = ("Anda membantu guru SMP memantau suara di sekolah. Dengarkan potongan suara dari {sumber} (sekitar {detik} detik). "
                 "Pemicu: {pemicu}. Teks pengenal ucapan otomatis 30 detik terakhir (bisa salah dengar): \"{konteks}\". {gambar}"
                 "Apakah terdengar salah satu dari: " + _DAFTAR + "? " + _BUKAN + " " + _JSON)
PROMPT_TEKS = ("Anda membantu guru SMP memantau percakapan di sekolah. Teks berikut hasil pengenal ucapan otomatis dari {sumber} selama "
               "30 detik terakhir (bisa salah dengar, tanpa tanda siapa yang bicara): \"{konteks}\". Apakah ada bullying verbal: "
               "kata_kasar, ejekan, ancaman, atau pengucilan, atau minta_tolong? " + _BUKAN + " Isi \"terlihat\" dengan \"tanpa_gambar\". "
               + _JSON)
PEMICU_TEKS = {"suara_kata": "pengenal ucapan menangkap kata yang terdaftar sebagai kata kasar",
               "suara_darurat": "terdengar kata minta tolong",
               "suara_keras": "bunyi keras mendadak",
               "suara_teks": "teks percakapan dicurigai bullying verbal"}


def parse_dengar(teks: str | None) -> tuple[str, float, str, str]:
    """(kejadian, keyakinan, terlihat, alasan). Jawaban yang tidak sah = tidak_yakin."""
    cocok = re.search(r"\{.*\}", teks or "", re.DOTALL)
    try:
        d = json.loads(cocok.group(0)) if cocok else None
    except ValueError:
        d = None
    if not isinstance(d, dict) or d.get("kejadian") not in KATEGORI:
        return "tidak_yakin", 0.0, "tanpa_gambar", "jawaban model tidak sah"
    try:
        yakin = min(1.0, max(0.0, float(d.get("keyakinan", 0.0))))
    except (TypeError, ValueError):
        yakin = 0.0
    terlihat = d.get("terlihat") if d.get("terlihat") in ("kekerasan", "jatuh", "tidak", "tanpa_gambar") else "tanpa_gambar"
    return d["kejadian"], yakin, terlihat, str(d.get("alasan", ""))[:200]


def wav_base64(pcm: np.ndarray, rate: int = RATE) -> str:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(np.asarray(pcm, dtype="<i2").tobytes())
    return base64.b64encode(buf.getvalue()).decode()


def db_blok(blok: np.ndarray) -> float:
    x = np.asarray(blok, dtype=np.float32) / 32768.0
    rms = math.sqrt(float(np.mean(x * x))) if x.size else 0.0
    return 20.0 * math.log10(rms + 1e-9)


class DetektorKeras:
    """Bunyi keras mendadak dibanding kebisingan ruangan. Dasarnya median 10 detik terakhir (tanpa bunyi keras itu sendiri), jadi jeda
    hening sesaat di antara musik atau ucapan tidak membuat bunyi berikutnya dianggap mendadak (diukur: 0 pemicu pada 60 detik musik)."""

    def __init__(self) -> None:
        self._riwayat: deque[float] = deque(maxlen=JENDELA_DASAR)
        self._beruntun = 0

    @property
    def dasar(self) -> float | None:
        return float(np.median(self._riwayat)) if len(self._riwayat) >= PEMANASAN_BLOK else None

    def masuk(self, blok: np.ndarray) -> bool:
        db = db_blok(blok)
        dasar = self.dasar
        keras = dasar is not None and db > max(dasar + NAIK_DB, LANTAI_DB)
        if keras:
            self._beruntun += 1
        else:
            self._beruntun = 0
            self._riwayat.append(db)
        return keras and self._beruntun == BLOK_KERAS


class Pekerja:
    """Satu utas untuk panggilan pemeriksa pendengar. Bila masih sibuk, hanya tugas terbaru (prioritas tertinggi) yang menunggu."""

    def __init__(self) -> None:
        self._kunci = threading.Lock()
        self._antre: tuple[int, Callable] | None = None
        self._jalan = False

    def __call__(self, tugas: Callable, prioritas: int = 0) -> None:
        with self._kunci:
            if self._antre is None or prioritas >= self._antre[0]:
                self._antre = (prioritas, tugas)
            if self._jalan:
                return
            self._jalan = True
        threading.Thread(target=self._putar, name="ai-pendengar", daemon=True).start()

    def _putar(self) -> None:
        while True:
            with self._kunci:
                if self._antre is None:
                    self._jalan = False
                    return
                _, tugas = self._antre
                self._antre = None
            try:
                tugas()
            except Exception:
                pass


class PendengarAI:
    """Satu per sumber suara (mikrofon browser atau audio satu CCTV). Dipasang ke Listener: `konfirmasi`, `pendengar` (= dengar),
    dan penyadap blok (= penyadap). `kamera()` mengembalikan objek dengan gambar(t0, t1) -> [JPEG tersamarkan] dan alarm(info),
    atau None bila tidak ada kamera yang terkait."""

    def __init__(self, router: Router, *, aktif: Callable[[], bool], mode: Callable[[], str], kuota: Callable[[], bool],
                 catat: Callable[[dict], object] | None = None, umumkan: Callable[..., bool] | None = None,
                 kamera: Callable[[], object | None] | None = None, sumber: str = "Mikrofon", kunci_sumber: str = "",
                 clock: Callable[[], float] = time.monotonic, jalankan: Callable | None = None, detail: str = "low") -> None:
        self._router, self._aktif, self._mode, self._kuota = router, aktif, mode, kuota
        self._catat, self._umumkan, self._kamera = catat, umumkan, kamera or (lambda: None)
        self.sumber, self.kunci_sumber, self._clock, self._detail = sumber, kunci_sumber, clock, detail
        self._jalankan = jalankan or Pekerja()
        self._kunci = threading.Lock()
        self._penyangga: deque[tuple[float, np.ndarray]] = deque(maxlen=int(PENYANGGA_S * 10) + 5)
        self._konteks: deque[tuple[float, str]] = deque()
        self._keras = DetektorKeras()
        self._keras_tunda: float | None = None
        self._keras_terakhir = float("-inf")
        self._teks_terakhir = clock()
        self._kata_baru = 0
        self._umum_terakhir: dict[str, float] = {}

    # ---------------------------------------------------------------- keadaan
    def _boleh(self) -> bool:
        try:
            return bool(self._aktif())
        except Exception:
            return False

    def _mode_ini(self) -> str:
        try:
            return self._mode()
        except Exception:
            return "catat"

    def _konteks_teks(self, tambahan: str = "") -> str:
        sekarang = self._clock()
        with self._kunci:
            while self._konteks and self._konteks[0][0] < sekarang - KONTEKS_S:
                self._konteks.popleft()
            bagian = [t for _, t in self._konteks]
        if tambahan:
            bagian.append(tambahan)
        return " ".join(bagian)[-MAKS_KONTEKS_HURUF:]

    def _klip(self, detik: float) -> np.ndarray:
        batas = self._clock() - detik
        with self._kunci:
            blok = [b for t, b in self._penyangga if t >= batas]
        return np.concatenate(blok) if blok else np.zeros(0, dtype=np.int16)

    # ---------------------------------------------------------------- masukan dari Listener
    def penyadap(self, blok: np.ndarray) -> None:
        """Tiap blok mikrofon (0,1 detik int16): penyangga suara + pemicu bunyi keras."""
        sekarang = self._clock()
        blok = np.asarray(blok, dtype=np.int16)
        with self._kunci:
            self._penyangga.append((sekarang, blok.copy()))
        if self._keras.masuk(blok) and sekarang - self._keras_terakhir >= JEDA_KERAS_S:
            self._keras_terakhir = sekarang
            self._keras_tunda = sekarang + TUNDA_KERAS_S
        if self._keras_tunda is not None and sekarang >= self._keras_tunda:
            self._keras_tunda = None
            if self._boleh() and self._mode_ini() == "penuh" and not self._dalam_jeda("suara_darurat"):
                klip = self._klip(KLIP_S)
                self._jalankan(lambda: self._nilai_dengar("suara_keras", klip, dengan_gambar=True), 2)

    def konfirmasi(self, audio: np.ndarray, verdict: Verdict) -> Verdict:
        """Ucapan yang memuat kata terdaftar (dipanggil Listener, menunggu jawaban paling lama ±8 detik)."""
        if salinan_petunjuk(verdict):
            return Verdict((), "salinan_petunjuk", verdict.text)
        if not self._boleh() or not self._kuota_ada():
            return verdict
        pcm = (np.clip(np.asarray(audio, dtype=np.float32), -1, 1) * 32767).astype(np.int16)[-int(KLIP_MAKS_S * RATE):]
        konteks = self._konteks_teks(verdict.text)
        hasil = self._tanya_dengar("suara_kata", pcm, konteks, [], TENGGAT_KONFIRMASI_S)
        if hasil is None:
            return verdict
        kejadian, yakin, _, alasan, tingkat = hasil
        self._simpan("suara_kata", "kata_kasar", kejadian, yakin, alasan, tingkat, konteks)
        if self._mode_ini() != "catat" and kejadian == "bukan" and yakin >= AMBANG_BUKAN:
            return Verdict((), "ai_bukan", verdict.text)
        return Verdict(verdict.matches, verdict.reason, verdict.text, self._catatan(kejadian, yakin, alasan))

    def dengar(self, pcm: np.ndarray, verdict: Verdict) -> None:
        """Setiap ucapan yang dikenali: masuk konteks, lalu pemicu kata darurat atau penilaian teks berkala."""
        teks = (verdict.text or "").strip()
        if not teks or verdict.reason not in ("", "ai_bukan"):
            return
        sekarang = self._clock()
        with self._kunci:
            self._konteks.append((sekarang, teks))
        if verdict.matches or not self._boleh() or self._mode_ini() != "penuh":
            return
        kata = tokens(teks)
        if KATA_DARURAT.intersection(kata):
            if not self._dalam_jeda("suara_darurat"):
                klip = self._klip(KLIP_S)
                if klip.size < len(pcm):
                    klip = np.asarray(pcm, dtype=np.int16)
                self._jalankan(lambda: self._nilai_dengar("suara_darurat", klip, dengan_gambar=True), 3)
            return
        self._kata_baru += len(kata)
        if sekarang - self._teks_terakhir >= JEDA_TEKS_S and self._kata_baru >= MIN_KATA_TEKS:
            self._teks_terakhir, self._kata_baru = sekarang, 0
            self._jalankan(self._nilai_teks, 1)

    # ---------------------------------------------------------------- penilaian
    def _kuota_ada(self) -> bool:
        try:
            return bool(self._kuota())
        except Exception:
            return False

    def _dalam_jeda(self, jenis: str) -> bool:
        return self._clock() - self._umum_terakhir.get(jenis, float("-inf")) < JEDA_UMUM_S

    def _gambar(self, t: float) -> tuple[object | None, list[bytes]]:
        try:
            kam = self._kamera()
            return (kam, list(kam.gambar(t - 3.0, t + 0.5) or [])) if kam is not None else (None, [])
        except Exception:
            return None, []

    def _isi(self, prompt: str, pcm: np.ndarray | None, gambar: list[bytes]) -> list[dict]:
        isi = isi_gambar(gambar, prompt, self._detail) if gambar else [{"type": "text", "text": prompt}]
        if pcm is not None and pcm.size:
            isi.insert(1, {"type": "input_audio", "input_audio": {"data": wav_base64(pcm), "format": "wav"}})
        return isi

    def _panggil(self, isi: list[dict], tingkat: str, tenggat: float) -> Balasan | None:
        if not self._kuota_ada():
            return None
        try:
            return self._router.panggil(isi, tingkat, timeout=tenggat, batas_waktu=self._clock_nyata() + tenggat)
        except SemuaGagal:
            return None

    @staticmethod
    def _clock_nyata() -> float:
        return time.monotonic()                     # batas waktu router selalu memakai jam monotonic sungguhan

    def _tanya_dengar(self, pemicu: str, pcm: np.ndarray, konteks: str, gambar: list[bytes], tenggat: float = TENGGAT_S):
        """Mendengar dulu; bila tidak ada model pendengar yang menjawab, membaca teksnya saja (bila ada teks)."""
        catatan_gambar = ("Gambar-gambar terlampir dari kamera di tempat yang sama saat itu (wajah dipikselkan); isi \"terlihat\" "
                          "dengan apa yang tampak. " if gambar else "Tidak ada gambar kamera; isi \"terlihat\" dengan \"tanpa_gambar\". ")
        prompt = PROMPT_DENGAR.format(sumber=self.sumber, detik=max(1, round(len(pcm) / RATE)), pemicu=PEMICU_TEKS[pemicu],
                                      konteks=konteks.replace('"', "'") or "-", gambar=catatan_gambar)
        b = self._panggil(self._isi(prompt, pcm, gambar), "suara", tenggat) if self._router.bisa_mendengar else None
        tingkat = "suara"
        if b is None and konteks:
            b = self._panggil(self._isi(PROMPT_TEKS.format(sumber=self.sumber, konteks=konteks.replace('"', "'")), None, []),
                              "cepat", tenggat)
            tingkat = "teks"
        if b is None:
            return None
        kejadian, yakin, terlihat, alasan = parse_dengar(b.teks)
        return kejadian, yakin, terlihat, alasan, [self._ringkas(b, kejadian, yakin, tingkat)]

    def _nilai_dengar(self, pemicu: str, pcm: np.ndarray, dengan_gambar: bool) -> None:
        t = self._clock()
        kam, gambar = self._gambar(t) if dengan_gambar else (None, [])
        konteks = self._konteks_teks()
        hasil = self._tanya_dengar(pemicu, pcm, konteks, gambar)
        if hasil is None:
            return
        kejadian, yakin, terlihat, alasan, tingkat = hasil
        self._simpan(pemicu, "bukan", kejadian, yakin, alasan, tingkat, konteks)
        ambang = AMBANG_UMUM if tingkat[-1]["tingkat"] == "suara" else AMBANG_TEKS_SAJA
        self._putuskan(kejadian, yakin, terlihat, alasan, ambang, kam, pemicu, tingkat)

    def _nilai_teks(self) -> None:
        konteks = self._konteks_teks()
        if not konteks:
            return
        b = self._panggil(self._isi(PROMPT_TEKS.format(sumber=self.sumber, konteks=konteks.replace('"', "'")), None, []),
                          "cepat", TENGGAT_S)
        if b is None:
            return
        kejadian, yakin, terlihat, alasan = parse_dengar(b.teks)
        tingkat = [self._ringkas(b, kejadian, yakin, "teks")]
        ambang = AMBANG_TEKS_SAJA
        curiga = kejadian in KATEGORI_VERBAL + ("minta_tolong",) and yakin >= AMBANG_UMUM
        klip = self._klip(KLIP_MAKS_S) if curiga else np.zeros(0, dtype=np.int16)
        if curiga and klip.size and self._router.bisa_mendengar:
            prompt = PROMPT_DENGAR.format(sumber=self.sumber, detik=max(1, round(len(klip) / RATE)), pemicu=PEMICU_TEKS["suara_teks"],
                                          konteks=konteks.replace('"', "'"), gambar="Tidak ada gambar kamera; isi \"terlihat\" dengan "
                                          "\"tanpa_gambar\". ")
            b2 = self._panggil(self._isi(prompt, klip, []), "suara", TENGGAT_S)
            if b2 is not None:
                kejadian, yakin, terlihat, alasan = parse_dengar(b2.teks)
                tingkat.append(self._ringkas(b2, kejadian, yakin, "suara"))
                ambang = AMBANG_UMUM
        self._simpan("suara_teks", "bukan", kejadian, yakin, alasan, tingkat, konteks)
        self._putuskan(kejadian, yakin, terlihat, alasan, ambang, None, "suara_teks", tingkat)

    def _putuskan(self, kejadian, yakin, terlihat, alasan, ambang, kam, pemicu, tingkat) -> None:
        if kejadian in KATEGORI_VERBAL:
            jenis, teks = "kata_kasar", "BULLYING VERBAL: " + LABEL[kejadian]
        elif kejadian in KATEGORI_DARURAT:
            jenis, teks = "suara_darurat", "SUARA DARURAT: " + LABEL[kejadian]
        else:
            return
        if yakin < ambang or self._dalam_jeda(jenis):
            return
        self._umum_terakhir[jenis] = self._clock()
        if self._umumkan is not None:
            try:
                self._umumkan(teks, self._catatan(kejadian, yakin, alasan), jenis)
            except Exception:
                pass
        if kam is not None and terlihat in ("kekerasan", "jatuh"):
            try:
                kam.alarm({"jenis": terlihat, "kejadian": terlihat, "keyakinan": round(yakin, 2), "alasan": alasan,
                           "model": f"{tingkat[-1]['penyedia']}/{tingkat[-1]['model']}", "pemicu": "suara"})
            except Exception:
                pass

    @staticmethod
    def _catatan(kejadian: str, yakin: float, alasan: str) -> str:
        label = {"bukan": "kemungkinan bukan bullying", "tidak_yakin": "ragu"}.get(kejadian, kejadian.replace("_", " "))
        return (f"Pemeriksa: {label} ({yakin:.1f})" + (f" · {alasan[:80]}" if alasan else ""))[:160]

    @staticmethod
    def _ringkas(b: Balasan, kejadian: str, yakin: float, tingkat: str) -> dict:
        return {"tingkat": tingkat, "penyedia": b.penyedia, "model": b.model, "kejadian": kejadian, "keyakinan": round(yakin, 2),
                "detik": round(b.detik, 2), "token_masuk": b.token_masuk, "token_keluar": b.token_keluar}

    def _simpan(self, pemicu, kita, kejadian, yakin, alasan, tingkat, konteks) -> None:
        if self._catat is None:
            return
        try:
            self._catat({"kamera": self.kunci_sumber, "pemicu": pemicu, "kita": kita, "prob_kita": None, "ai": kejadian,
                         "keyakinan": yakin, "alasan": alasan, "tingkat": tingkat, "penyedia": tingkat[-1]["penyedia"],
                         "model": tingkat[-1]["model"], "detik": sum(x["detik"] for x in tingkat),
                         "token_masuk": sum(x["token_masuk"] for x in tingkat),
                         "token_keluar": sum(x["token_keluar"] for x in tingkat), "teks": konteks})
        except Exception:
            pass                                        # bahan latih tidak boleh mengganggu keputusan

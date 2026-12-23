"""Mikrofon dari browser: WebSocket /ws/suara -> Listener yang sama dengan aplikasi lokal -> peringatan kata kasar ke halaman.

Browser mengirim suara PCM 16 kHz mono 16 bit (potongan ±0,1 detik). Server memotongnya menjadi ucapan, mengenalinya dengan Whisper,
mencocokkannya dengan kata-kasar.txt, dan mengirim balik HANYA kata yang sudah disensor (mis. "a***u") agar halaman menampilkan pita
kuning. Tidak ada yang dituliskan ke disk: tidak ada rekaman suara, tidak ada teks ucapan, tidak ada log kata. Suara dibuang begitu
selesai dikenali.

Satu model Whisper dipakai bersama semua sesi (digilir lewat kunci): model memakai ±300 MB RAM dan CPU, jadi dimuat sekali dan jumlah
sesi suara dibatasi (bawaan 2 total, 1 per sekolah). Aturan sambungan sama seperti kamera: token di pesan pertama, Origin harus sama
dengan Host, dan sesi yang diam ditutup.
"""
from __future__ import annotations

import asyncio
import json
import queue
import threading
import time
from pathlib import Path
from typing import Callable

import numpy as np
from fastapi import FastAPI, WebSocket, WebSocketDisconnect

from sahabat.config import WORDS_PATH, Config
from sahabat.listener import Listener
from sahabat.words import load_words

from .kata_cloud import KonfirmasiKata
from .pemroses import KODE_BELUM_MASUK, KODE_DITOLAK, KODE_PENUH, Kapasitas, _origin_sah
from .store import Toko

BLOK = 1600                          # 0,1 detik pada 16 kHz
MAKS_PESAN_BYTE = 64 * 1024
IDLE_SUARA_S = 15.0                  # browser mengirim suara 10x per detik; sesi yang senyap selama ini dianggap putus dan tempatnya dibebaskan
TOKEN_TUNGGU_S = 10.0
PERIKSA_S = 0.2


class MikBrowser:
    """Satu 'mikrofon' bagi Listener: blok int16 yang masuk dari WebSocket. Antrean dibatasi; yang tertua dibuang bila pembaca lambat."""

    name = "Mikrofon browser"

    def __init__(self) -> None:
        self._antre: queue.Queue = queue.Queue(maxsize=100)
        self._sisa = np.zeros(0, dtype=np.int16)
        self._tutup = threading.Event()

    def masuk(self, data: bytes) -> None:
        if len(data) < 2:
            return
        sampel = np.frombuffer(data[: len(data) // 2 * 2], dtype="<i2")             # byte ganjil di ujung dibuang
        gabung = np.concatenate([self._sisa, sampel])
        n = len(gabung) // BLOK
        for i in range(n):
            blok = gabung[i * BLOK:(i + 1) * BLOK].astype(np.int16)
            if self._antre.full():
                try:
                    self._antre.get_nowait()
                except queue.Empty:
                    pass
            try:
                self._antre.put_nowait(blok)
            except queue.Full:
                pass
        self._sisa = gabung[n * BLOK:].copy()

    def read(self) -> np.ndarray | None:
        try:
            return self._antre.get(timeout=0.5)
        except queue.Empty:
            if self._tutup.is_set():
                raise OSError("sambungan suara ditutup")
            return None

    def close(self) -> None:
        self._tutup.set()


class SumberSuara:
    """Listener membuka dan menutup 'mikrofon' sesuka hati (mis. saat dimatikan lalu dihidupkan); data dari browser selalu menuju yang aktif."""

    def __init__(self) -> None:
        self.aktif: MikBrowser | None = None
        self._ditutup = False

    def buka(self, device) -> MikBrowser:
        if self._ditutup:
            raise OSError("sesi suara sudah selesai")
        self.aktif = MikBrowser()
        return self.aktif

    def masuk(self, data: bytes) -> None:
        if self.aktif is not None:
            self.aktif.masuk(data)

    def tutup(self) -> None:
        self._ditutup = True
        if self.aktif is not None:
            self.aktif.close()


class PengenalBersama:
    """Satu pengenal ucapan untuk semua sesi: dimuat sekali, dan pengenalan digilir (satu ucapan pada satu waktu)."""

    def __init__(self, buat: Callable[[], object]) -> None:
        self._buat = buat
        self._pengenal = None
        self._muat = threading.Lock()
        self._pakai = threading.Lock()

    def pastikan(self) -> "PengenalBersama":
        with self._muat:
            if self._pengenal is None:
                self._pengenal = self._buat()
        return self

    def transcribe(self, audio, prompt, language="id"):
        with self._pakai:
            if language == "id":
                return self._pengenal.transcribe(audio, prompt)
            return self._pengenal.transcribe(audio, prompt, language=language)


TARGET_PUNCAK = 0.5                  # ucapan diperkeras sampai persentil-99 amplitudonya setara ini (−6 dBFS)
MAKS_PENGUATAN = 12.0               # paling banyak +22 dB; lebih dari ini derau ruangan ikut dikerasi jadi 'ucapan' (salah-alarm)
LANTAI_SINYAL = 1e-4
LANTAI_UCAPAN = 0.002                # puncak (persentil-99) di bawah ini = derau/hening: tidak dikenali sama sekali
AMBANG_VAD = 0.4                    # penyaring suara internal Whisper: bawaan 0,5 membuang ucapan pelan; 0,25 menambah salah-alarm (diukur)
LEBAR_BEAM = 3


def normalkan(audio: np.ndarray) -> np.ndarray:
    """Ucapan pelan (pembicara jauh dari mikrofon) diperkeras ke level yang nyaman bagi Whisper. Tanpa efek pada ucapan yang sudah keras."""
    audio = np.asarray(audio, dtype=np.float32)
    puncak = float(np.percentile(np.abs(audio), 99)) if audio.size else 0.0
    if puncak < LANTAI_SINYAL:
        return audio
    return np.clip(audio * min(MAKS_PENGUATAN, TARGET_PUNCAK / puncak), -1.0, 1.0).astype(np.float32)


def whisper_nyata(nama: str | None = None):
    """Whisper dari models/whisper-<nama> (bawaan base; SAHABAT_WHISPER_MODEL=small lebih teliti untuk ucapan jauh tetapi ±3x lebih berat
    di CPU), disetel untuk pembicara yang jauh dari mikrofon: ucapan dinormalkan, penyaring suara lebih longgar, dan beam 3."""
    import os
    from sahabat.config import MODELS_DIR
    from sahabat.speech import Heard, HeardWord, WhisperRecognizer
    nama = (nama or os.environ.get("SAHABAT_WHISPER_MODEL") or "base").strip()
    if not nama.isalnum():
        raise ValueError("SAHABAT_WHISPER_MODEL hanya boleh huruf/angka, mis. base atau small.")

    class PengenalJauh(WhisperRecognizer):
        def transcribe(self, audio, prompt, language="id"):
            if audio.size == 0 or float(np.percentile(np.abs(audio), 99)) < LANTAI_UCAPAN:
                return []                                       # terlalu pelan untuk ucapan: dikeraskan pun hanya derau
            segmen, _ = self._model.transcribe(
                normalkan(audio), language=language, beam_size=LEBAR_BEAM, temperature=0.0, condition_on_previous_text=False,
                initial_prompt=prompt or None, vad_filter=True, vad_parameters={"threshold": AMBANG_VAD},
                word_timestamps=True, no_repeat_ngram_size=self._no_repeat_ngram, repetition_penalty=self._repetition_penalty)
            return [Heard(x.text.strip(), tuple(HeardWord(w.word, float(w.probability)) for w in (x.words or ())),
                          float(x.no_speech_prob), float(x.compression_ratio), float(x.avg_logprob)) for x in segmen]

    cfg = Config()
    return PengenalJauh(MODELS_DIR / f"whisper-{nama}", cfg.speech_threads, cfg.speech_no_repeat_ngram,
                        cfg.speech_repetition_penalty, encoder_min_s=cfg.speech_encoder_min_s)


class AudioKamera:
    """Pendengar kata kasar untuk audio satu kamera CCTV (suara datang dari penghubung). Dibuat di dalam event loop; `tutup` tanpa await."""

    def __init__(self, sekolah_id: int, sumber: SumberSuara, listener: Listener, pada_kata: Callable[[str, str], None],
                 kapasitas: Kapasitas, hentikan: Callable) -> None:
        self.sekolah_id, self.sumber, self.listener, self._pada_kata = sekolah_id, sumber, listener, pada_kata
        self._kapasitas, self._hentikan, self._selesai = kapasitas, hentikan, False
        self._seq = listener.snapshot().notice_seq
        self._tugas = asyncio.get_running_loop().create_task(self._pantau())

    def masuk(self, data: bytes) -> None:
        if not self._selesai and len(data) <= MAKS_PESAN_BYTE:
            self.sumber.masuk(data)

    async def _pantau(self) -> None:
        while True:
            s = self.listener.snapshot()
            if s.notice_seq != self._seq:
                self._seq = s.notice_seq
                try:
                    self._pada_kata(s.notice, s.note, s.jenis)
                except Exception:                         # penyiaran gagal tidak boleh menghentikan pendengar
                    pass
            await asyncio.sleep(PERIKSA_S)

    def tutup(self) -> None:
        if self._selesai:
            return
        self._selesai = True
        self._tugas.cancel()
        self._kapasitas.lepas(self.sekolah_id)
        threading.Thread(target=self._hentikan, args=(self.listener, self.sumber), name="tutup-audio-cctv", daemon=True).start()


def pasang_suara(app: FastAPI, toko: Toko, buat_pengenal: Callable[[], object] = whisper_nyata,
                 kapasitas: Kapasitas | None = None, words_path: Path = WORDS_PATH,
                 kapasitas_cctv: Kapasitas | None = None) -> Kapasitas:
    kapasitas = kapasitas or Kapasitas(maks_total=4, maks_sekolah=2)
    kapasitas_cctv = kapasitas_cctv or Kapasitas(maks_total=4, maks_sekolah=2)
    pengenal = PengenalBersama(buat_pengenal)
    app.state.pengenal_suara = pengenal

    daftar_kata = load_words(words_path)

    def buat_listener(sumber: SumberSuara, sekolah_id: int = 0, nama: str = "Mikrofon browser", kunci: str = "") -> Listener:
        """Tanpa log dan clip_dir: suara tidak disimpan. Bila AI tersedia, AI pendengar ikut menilai (aktif hanya bila sekolah
        menyalakan AI); tanpa AI hanya penjaga salinan-petunjuk yang berlaku."""
        cfg = Config()
        ai = getattr(app.state, "ai_cloud", None)
        bahasa = toko.bahasa(sekolah_id) if sekolah_id else "id"            # bahasa ucapan dan daftar kata kasar mengikuti bahasa sekolah
        daftar = words_path if bahasa == "id" else words_path.with_name(f"kata-kasar-{bahasa}.txt")
        if ai is None or not hasattr(ai, "pendengar"):
            return Listener(cfg, daftar, pengenal.pastikan, sumber.buka, konfirmasi=KonfirmasiKata(ai, sekolah_id), language=bahasa)
        wadah: list[Listener] = []
        cari_kamera = getattr(app.state, "kamera_suara", None)
        p = ai.pendengar(sekolah_id, nama, kunci,
                         umumkan=lambda teks, note="", jenis="kata_kasar": bool(wadah) and wadah[0].umumkan(teks, note, jenis),
                         kamera=(lambda: cari_kamera(sekolah_id, kunci)) if cari_kamera is not None else None)
        listener = Listener(cfg, daftar, pengenal.pastikan, sumber.buka, konfirmasi=p.konfirmasi, pendengar=p.dengar, language=bahasa)
        listener.tambah_penyadap(p.penyadap)
        wadah.append(listener)
        return listener

    def hentikan(listener: Listener | None, sumber: SumberSuara) -> None:
        sumber.tutup()
        if listener is not None:
            try:
                listener.stop()
            except Exception:
                pass

    def mulai_audio(sekolah_id: int, nama: str, pada_kata: Callable[..., None], kunci_riwayat: str = "") -> AudioKamera | None:
        """Dipanggil rute /ws/penghubung untuk kamera yang audionya diaktifkan. None bila penuh atau pendengar gagal dibuat."""
        if not kapasitas_cctv.ambil(sekolah_id):
            print(f"[suara] audio CCTV '{nama}' ditolak: kapasitas penuh (sekolah {sekolah_id})", flush=True)
            return None
        sumber = SumberSuara()
        try:
            listener = buat_listener(sumber, sekolah_id, nama, kunci_riwayat)
            listener.start()
            return AudioKamera(sekolah_id, sumber, listener, pada_kata, kapasitas_cctv, hentikan)
        except Exception as exc:
            kapasitas_cctv.lepas(sekolah_id)
            print(f"[suara] audio CCTV '{nama}' gagal dimulai: {exc.__class__.__name__}: {exc}", flush=True)
            return None

    app.state.audio_cctv = mulai_audio

    @app.websocket("/ws/suara")
    async def suara(ws: WebSocket):
        if not _origin_sah(ws):
            await ws.close(code=KODE_DITOLAK)
            return
        await ws.accept()
        try:
            awal = json.loads(await asyncio.wait_for(ws.receive_text(), TOKEN_TUNGGU_S))
        except (asyncio.TimeoutError, ValueError, RuntimeError):
            awal = None
        pengguna = toko.pengguna_dari_token(awal.get("token") if isinstance(awal, dict) else None)
        if pengguna is None:
            await ws.send_json({"ok": False, "error": "Belum masuk atau sesi sudah habis."})
            await ws.close(code=KODE_BELUM_MASUK)
            return
        sekolah_id = pengguna["sekolah_id"]
        if not kapasitas.ambil(sekolah_id):
            await ws.send_json({"ok": False, "error": "Pendengar kata kasar sedang penuh. Coba lagi nanti."})
            await ws.close(code=KODE_PENUH)
            return
        sumber, listener, tugas = SumberSuara(), None, []
        try:
            listener = buat_listener(sumber, sekolah_id)
            listener.start()
            awal_status = listener.snapshot()
            await ws.send_json({"ok": True, "status": awal_status.status, "label": awal_status.label})
            print(f"[suara] sesi dimulai: sekolah {sekolah_id}, aktif {kapasitas.aktif()}", flush=True)

            async def kirim_perubahan() -> None:
                status, seq = awal_status.status, awal_status.notice_seq
                while True:
                    s = listener.snapshot()
                    if s.status != status:
                        status = s.status
                        await ws.send_json({"tipe": "status", "status": s.status, "label": s.label})
                    if s.notice_seq != seq:
                        seq = s.notice_seq
                        await ws.send_json({"tipe": "kata", "teks": s.notice, "seq": s.notice_seq, "jenis": s.jenis})
                        catat = getattr(app.state, "catat_kata", None)
                        if catat is not None:                   # ke Riwayat (dengan klip kamera browser bila sedang jalan)
                            asyncio.get_running_loop().run_in_executor(None, catat, sekolah_id, "", "Kamera browser", s.notice, s.note,
                                                                       s.jenis)
                        pemberi = getattr(app.state, "pemberi", None)
                        if pemberi is not None:                # teks kata tidak ikut: hanya jenis, sumber, dan waktu
                            try:
                                pemberi.beritahu(sekolah_id, s.jenis, "Mikrofon browser", time.time())
                            except Exception:
                                pass
                    await asyncio.sleep(PERIKSA_S)

            async def terima() -> None:
                while True:
                    pesan = await asyncio.wait_for(ws.receive(), IDLE_SUARA_S)
                    if pesan["type"] == "websocket.disconnect":
                        return
                    data = pesan.get("bytes")
                    if data is not None and len(data) <= MAKS_PESAN_BYTE:
                        sumber.masuk(data)
                        cincin = getattr(app.state, "cincin_suara", None)
                        if cincin is not None:                  # ke penyangga memori (hanya bila sekolah menyalakan perekaman suara)
                            cincin.masuk(sekolah_id, "", data)

            tugas = [asyncio.create_task(kirim_perubahan()), asyncio.create_task(terima())]
            await asyncio.wait(tugas, return_when=asyncio.FIRST_COMPLETED)
        except (asyncio.TimeoutError, WebSocketDisconnect):
            pass
        except Exception as exc:
            print(f"[suara] sesi sekolah {sekolah_id} gagal: {exc.__class__.__name__}: {exc}", flush=True)
        finally:
            for t in tugas:                                  # pembukuan tanpa await: tidak boleh terpotong pembatalan
                t.cancel()
            kapasitas.lepas(sekolah_id)
            threading.Thread(target=hentikan, args=(listener, sumber), name="tutup-suara", daemon=True).start()
            print(f"[suara] sesi selesai: sekolah {sekolah_id}", flush=True)
            try:
                await ws.close()
            except Exception:
                pass

    return kapasitas

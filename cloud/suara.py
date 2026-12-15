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
from pathlib import Path
from typing import Callable

import numpy as np
from fastapi import FastAPI, WebSocket, WebSocketDisconnect

from sahabat.config import WORDS_PATH, Config
from sahabat.listener import Listener

from .pemroses import KODE_BELUM_MASUK, KODE_DITOLAK, KODE_PENUH, Kapasitas, _origin_sah
from .store import Toko

BLOK = 1600                          # 0,1 detik pada 16 kHz
MAKS_PESAN_BYTE = 64 * 1024
IDLE_SUARA_S = 30.0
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

    def transcribe(self, audio, prompt):
        with self._pakai:
            return self._pengenal.transcribe(audio, prompt)


def whisper_nyata():
    """Whisper base dari models/whisper-base (dimuat saat sesi suara pertama)."""
    from sahabat.speech import MODEL_DIR, WhisperRecognizer
    cfg = Config()
    return WhisperRecognizer(MODEL_DIR, cfg.speech_threads, cfg.speech_no_repeat_ngram, cfg.speech_repetition_penalty,
                             encoder_min_s=cfg.speech_encoder_min_s)


def pasang_suara(app: FastAPI, toko: Toko, buat_pengenal: Callable[[], object] = whisper_nyata,
                 kapasitas: Kapasitas | None = None, words_path: Path = WORDS_PATH) -> Kapasitas:
    kapasitas = kapasitas or Kapasitas(maks_total=2, maks_sekolah=1)
    pengenal = PengenalBersama(buat_pengenal)
    app.state.pengenal_suara = pengenal

    def buat_listener(sumber: SumberSuara) -> Listener:
        cfg = Config()
        return Listener(cfg, words_path, pengenal.pastikan, sumber.buka)              # tanpa log dan tanpa clip_dir: tidak ada yang disimpan

    def hentikan(listener: Listener | None, sumber: SumberSuara) -> None:
        sumber.tutup()
        if listener is not None:
            try:
                listener.stop()
            except Exception:
                pass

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
            listener = buat_listener(sumber)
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
                        await ws.send_json({"tipe": "kata", "teks": s.notice, "seq": s.notice_seq})
                    await asyncio.sleep(PERIKSA_S)

            async def terima() -> None:
                while True:
                    pesan = await asyncio.wait_for(ws.receive(), IDLE_SUARA_S)
                    if pesan["type"] == "websocket.disconnect":
                        return
                    data = pesan.get("bytes")
                    if data is not None and len(data) <= MAKS_PESAN_BYTE:
                        sumber.masuk(data)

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

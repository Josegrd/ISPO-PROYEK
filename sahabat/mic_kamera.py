"""Mikrofon dari jalur audio kamera CCTV (RTSP) lewat PyAV; antarmukanya sama dengan mic.py (read/close/name).

Satu kamera = satu mikrofon di kelasnya, tanpa mikrofon tambahan. Hanya audio yang dibaca: gambar kamera diabaikan di
sini (jalur video punya pembacanya sendiri). Audio dikonversi ke 16 kHz mono int16 dan dipotong blok 0,1 detik
supaya pendengar tidak perlu tahu sumbernya. Yang tidak ada di semua kamera: banyak CCTV murah tidak punya mikrofon
atau mematikannya secara bawaan, jadi "tidak ada jalur audio" dilaporkan sebagai galat yang jelas.

Alamat lengkap (dengan login) tidak pernah masuk ke nama atau pesan galat.
"""
from __future__ import annotations

import queue
import threading
import time

import numpy as np

RATE = 16000
BLOCK = RATE // 10
READ_WAIT_S = 0.5
STALL_S = 5.0                # RTSP bisa lebih lambat dari USB; tanpa blok selama ini = kamera putus
OPEN_TIMEOUT_S = 8.0
KAMERA_PREFIX = "kamera:"


class KameraMic:
    def __init__(self, url: str, name: str, rate: int = RATE, av_module=None) -> None:
        if not url:
            raise OSError("Alamat kamera belum lengkap.")
        self.name = name
        self._rate = rate
        self._blocks: queue.Queue = queue.Queue(maxsize=50)
        self._closed = threading.Event()
        self._error = ""
        self._opened = threading.Event()
        self._last_block = time.monotonic()
        self._container = None
        self._av = av_module
        self._thread = threading.Thread(target=self._run, args=(url,), daemon=True, name="mic-kamera")
        self._thread.start()
        if not self._opened.wait(OPEN_TIMEOUT_S + 2.0) or self._error:
            error = self._error or "Kamera tidak menjawab."
            self.close()
            raise OSError(error)

    def _import_av(self):
        if self._av is None:
            import av
            self._av = av
        return self._av

    def _run(self, url: str) -> None:
        try:
            av = self._import_av()
            options = {"rtsp_transport": "tcp", "stimeout": str(int(OPEN_TIMEOUT_S * 1e6))} \
                if url.lower().startswith("rtsp") else {}
            self._container = av.open(url, options=options, timeout=OPEN_TIMEOUT_S)
            stream = next((s for s in self._container.streams if s.type == "audio"), None)
            if stream is None:
                self._error = "Kamera ini tidak punya jalur audio (mikrofonnya mati atau tidak ada)."
                return
            resampler = av.audio.resampler.AudioResampler(format="s16", layout="mono", rate=self._rate)
            self._opened.set()
            pending = np.zeros(0, np.int16)
            for packet in self._container.demux(stream):
                if self._closed.is_set():
                    return
                for frame in packet.decode():
                    for out in resampler.resample(frame):
                        pending = np.concatenate([pending, out.to_ndarray().reshape(-1).astype(np.int16)])
                    while len(pending) >= BLOCK:
                        self._put(pending[:BLOCK].copy())
                        pending = pending[BLOCK:]
        except Exception as exc:             # putus, sandi salah, jalur salah: pembaca melihatnya lewat read()
            self._error = self._error or _aman(exc)
        finally:
            self._opened.set()

    def _put(self, block: np.ndarray) -> None:
        self._last_block = time.monotonic()
        try:
            self._blocks.put_nowait(block)
        except queue.Full:                   # pembaca tertinggal: buang yang tertua
            try:
                self._blocks.get_nowait()
                self._blocks.put_nowait(block)
            except (queue.Empty, queue.Full):
                pass

    def read(self) -> np.ndarray | None:
        """Satu blok int16 (±0,1 detik); None bila belum ada; OSError bila kamera putus atau berhenti mengirim."""
        try:
            return self._blocks.get(timeout=READ_WAIT_S)
        except queue.Empty:
            stalled = time.monotonic() - self._last_block >= STALL_S
            if self._closed.is_set() or self._error or not self._thread.is_alive() or stalled:
                raise OSError(self._error or "audio kamera berhenti mengirim suara")
            return None

    def close(self) -> None:
        self._closed.set()
        container, self._container = self._container, None
        if container is not None:
            try:
                container.close()
            except Exception:
                pass


def _aman(exc: Exception) -> str:
    """Pesan galat tanpa alamat berlogin: PyAV sering menyertakan URL penuh."""
    import re
    return re.sub(r"[a-z]+://\S+", "<alamat kamera>", str(exc) or exc.__class__.__name__)[:200]

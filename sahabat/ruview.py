"""Validator kedua untuk jatuh: sensor WiFi RuView (ESP32-S3) sebagai pembanding kamera.

RuView mengirim pesan JSON lewat WebSocket (/ws/sensing): {"type": "edge_vitals", "node_id": N, "fall_detected": bool, ...}.
Di sini hanya `fall_detected` yang dipakai, dan hanya pada saat berubah dari False ke True (satu sinyal per kejadian).

Cara menggabungkan dengan kamera (RuView tidak pernah membunyikan alarm sendiri):
- kamera menyatakan jatuh dan RuView ikut menyatakan jatuh dalam `jendela_s` detik: sumber kejadian diberi akhiran
  "+ruview" (dua sumber setuju);
- RuView menyatakan jatuh tetapi kamera tidak: dicatat diam-diam di Riwayat dengan sumber "ruview" supaya guru bisa
  menandai benar atau keliru. Dari tanda itu terlihat seberapa dapat dipercaya sensor WiFi di ruangan itu.

Dinyalakan hanya bila SAHABAT_RUVIEW_URL diisi (mis. ws://192.168.1.20:3001/ws/sensing); SAHABAT_RUVIEW_TOKEN opsional.
RuView belum punya angka akurasi jatuh yang tervalidasi; keluarannya dianggap indikasi pendukung, bukan bukti.
"""
from __future__ import annotations

import json
import os
import threading
import time
from collections import deque
from dataclasses import replace
from typing import Callable

from .alarm import Event

JENDELA_S = 6.0        # dua sumber dianggap menunjuk kejadian yang sama bila selisih waktunya paling lama ini
DEBOUNCE_S = 5.0       # jeda antar-sinyal satu node (sama dengan jeda peringatan di firmware RuView)
MAX_SINYAL = 100
RECONNECT_MAX_S = 30.0
SUFFIX = "+ruview"


def baca_pesan(raw) -> tuple[int, bool] | None:
    """(node, fall_detected) dari satu pesan RuView, atau None bila bukan pesan edge_vitals yang sah."""
    try:
        msg = json.loads(raw)
    except (ValueError, TypeError):
        return None
    if not isinstance(msg, dict):
        return None
    body = msg if msg.get("type") == "edge_vitals" else msg.get("edge_vitals")
    if not isinstance(body, dict):
        return None
    node, fall = body.get("node_id"), body.get("fall_detected")
    if not isinstance(node, int) or isinstance(node, bool) or not isinstance(fall, bool):
        return None
    return node, fall


class RuViewValidator:
    def __init__(self, url: str = "", token: str = "", clock: Callable[[], float] = time.monotonic,
                 jendela_s: float = JENDELA_S) -> None:
        if url and not url.lower().startswith(("ws://", "wss://")):
            raise ValueError("Alamat RuView harus diawali ws:// atau wss://")
        self.url, self.token = url, token
        self.jendela_s = jendela_s
        self.terhubung = False
        self._clock = clock
        self._lock = threading.Lock()
        self._sinyal: list[dict] = []              # {"t", "node", "cocok", "dilapor"}
        self._kamera: deque[float] = deque(maxlen=MAX_SINYAL)
        self._sedang: dict[int, bool] = {}
        self._terakhir: dict[int, float] = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._ws = None

    @classmethod
    def dari_env(cls, env=os.environ) -> "RuViewValidator | None":
        url = env.get("SAHABAT_RUVIEW_URL", "").strip()
        return cls(url, env.get("SAHABAT_RUVIEW_TOKEN", "").strip()) if url else None

    # ---- masuk: sinyal dari RuView -------------------------------------------------

    def terima(self, raw, t: float | None = None) -> bool:
        """Satu pesan RuView. True bila ini sinyal jatuh baru (tepi naik, di luar jeda)."""
        got = baca_pesan(raw)
        if got is None:
            return False
        node, fall = got
        t = self._clock() if t is None else t
        with self._lock:
            before = self._sedang.get(node, False)
            self._sedang[node] = fall
            if not fall or before or t - self._terakhir.get(node, float("-inf")) < DEBOUNCE_S:
                return False
            self._terakhir[node] = t
            cocok = any(abs(t - k) <= self.jendela_s for k in self._kamera)
            self._sinyal.append({"t": t, "node": node, "cocok": cocok, "dilapor": False})
            del self._sinyal[:-MAX_SINYAL]
            return True

    # ---- keluar: dipakai Engine ----------------------------------------------------

    def padukan(self, t: float, events: list[Event]) -> list[Event]:
        """Kejadian jatuh kamera yang juga dinyatakan RuView diberi akhiran "+ruview" pada sumbernya."""
        out = []
        with self._lock:
            for e in events:
                if e.kind != "fall":
                    out.append(e)
                    continue
                self._kamera.append(t)
                seen = [s for s in self._sinyal if abs(t - s["t"]) <= self.jendela_s]
                for s in seen:
                    s["cocok"] = True
                out.append(replace(e, source=e.source + SUFFIX) if seen and not e.source.endswith(SUFFIX) else e)
        return out

    def sendirian(self, t: float) -> list[dict]:
        """Sinyal RuView yang tidak disusul jatuh dari kamera sampai `jendela_s` berlalu (dilaporkan satu kali)."""
        with self._lock:
            lone = [s for s in self._sinyal if not s["cocok"] and not s["dilapor"] and t - s["t"] >= self.jendela_s]
            for s in lone:
                s["dilapor"] = True
            return [dict(s) for s in lone]

    def status(self) -> dict:
        """Untuk layar: tersambung atau tidak, dan sinyal jatuh terakhir dari RuView."""
        with self._lock:
            last = self._sinyal[-1] if self._sinyal else None
            return {"terhubung": bool(self.terhubung), "sinyal": len(self._sinyal), "node": last["node"] if last else None,
                    "umur_s": round(self._clock() - last["t"], 1) if last else None}

    # ---- sambungan WebSocket ------------------------------------------------------

    def mulai(self) -> None:
        if self.url and self._thread is None:
            self._thread = threading.Thread(target=self._run, name="ruview", daemon=True)
            self._thread.start()

    def berhenti(self) -> None:
        self._stop.set()
        ws = self._ws
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass
        if self._thread is not None:
            self._thread.join(timeout=3.0)

    def _run(self) -> None:
        from websockets.sync.client import connect
        wait = 1.0
        headers = {"Authorization": "Bearer " + self.token} if self.token else None
        while not self._stop.is_set():
            try:
                with connect(self.url, additional_headers=headers, open_timeout=5, proxy=None,
                             max_size=2 ** 20) as ws:
                    self._ws = ws
                    self.terhubung, wait = True, 1.0
                    while not self._stop.is_set():
                        try:
                            self.terima(ws.recv(timeout=1.0))
                        except TimeoutError:
                            continue
            except Exception:
                pass                                   # putus atau ditolak: coba lagi, jangan mengganggu kamera
            finally:
                self.terhubung, self._ws = False, None
            self._stop.wait(wait)
            wait = min(wait * 2, RECONNECT_MAX_S)

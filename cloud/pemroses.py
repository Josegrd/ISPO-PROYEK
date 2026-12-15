"""WebSocket /ws/kamera: browser mengirim frame JPEG, server menjalankan mesin SAHABAT dan mengirim status untuk layar.

Aturan:
- pesan pertama WAJIB JSON {"token": "..."} (token sesi guru); token tidak pernah ada di alamat URL (yang bisa tercatat di log);
- Origin harus sama dengan Host (menolak halaman milik situs lain yang mencoba memakai sesi Anda);
- kapasitas dibatasi (total dan per sekolah) supaya VPS tidak kewalahan; yang melebihi ditolak dengan pesan jelas;
- sesi yang diam lebih dari IDLE_S ditutup; folder klip dipisah per sekolah dan retensinya mengikuti pengaturan sekolah.
"""
from __future__ import annotations

import asyncio
import json
import threading
import traceback
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from .sesi_kamera import SesiKamera, buat_riwayat
from .store import Toko

IDLE_S = 60.0
TOKEN_TUNGGU_S = 10.0
WEB_DIR = Path(__file__).resolve().parent / "web"
KODE_DITOLAK = 4403
KODE_BELUM_MASUK = 4401
KODE_PENUH = 4429

CSP = ("default-src 'self'; connect-src 'self' ws: wss:; img-src 'self' data: blob:; media-src 'self' blob:; "
       "style-src 'self'; script-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")


class Kapasitas:
    """Batas jumlah sesi kamera yang berjalan bersamaan, total dan per sekolah."""

    def __init__(self, maks_total: int = 3, maks_sekolah: int = 2) -> None:
        self.maks_total, self.maks_sekolah = maks_total, maks_sekolah
        self._per: dict[int, int] = {}
        self._lock = threading.Lock()

    def ambil(self, sekolah_id: int) -> bool:
        with self._lock:
            if sum(self._per.values()) >= self.maks_total or self._per.get(sekolah_id, 0) >= self.maks_sekolah:
                return False
            self._per[sekolah_id] = self._per.get(sekolah_id, 0) + 1
            return True

    def lepas(self, sekolah_id: int) -> None:
        with self._lock:
            sisa = self._per.get(sekolah_id, 0) - 1
            if sisa > 0:
                self._per[sekolah_id] = sisa
            else:
                self._per.pop(sekolah_id, None)

    def aktif(self) -> int:
        with self._lock:
            return sum(self._per.values())


def engine_nyata(riwayat):
    """Mesin sungguhan (model dan YOLO dimuat di sini, sehingga hanya terjadi saat ada sesi)."""
    from sahabat.config import Config
    from sahabat.engine import Engine
    from sahabat.pose import YoloPose
    from sahabat.profil_kamera import model_untuk
    models = model_untuk("dada")
    return Engine(Config(), None, YoloPose(416), riwayat=riwayat, violence_model=models.violence, fall_model=models.fall)


def _origin_sah(ws: WebSocket) -> bool:
    origin = ws.headers.get("origin")
    if origin is None:
        return False                                      # peramban selalu mengirim Origin pada WebSocket
    return urlsplit(origin).netloc.lower() == (ws.headers.get("host") or "").lower()


def pasang_kamera(app: FastAPI, toko: Toko, data_dir: Path, buat_engine: Callable = engine_nyata,
                  kapasitas: Kapasitas | None = None) -> Kapasitas:
    kapasitas = kapasitas or Kapasitas()
    data_dir = Path(data_dir)

    @app.middleware("http")
    async def kebijakan_halaman(request, call_next):
        response = await call_next(request)
        if not request.url.path.startswith("/api/"):
            response.headers["Content-Security-Policy"] = CSP
            response.headers["Permissions-Policy"] = "camera=(self), microphone=(), geolocation=()"
        return response

    @app.get("/", include_in_schema=False)
    async def halaman():
        return FileResponse(WEB_DIR / "index.html")

    if WEB_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

    @app.websocket("/ws/kamera")
    async def kamera(ws: WebSocket):
        if not _origin_sah(ws):
            await ws.close(code=KODE_DITOLAK)
            return
        await ws.accept()
        try:
            awal = json.loads(await asyncio.wait_for(ws.receive_text(), TOKEN_TUNGGU_S))
            token = awal.get("token") if isinstance(awal, dict) else None
        except (asyncio.TimeoutError, ValueError, RuntimeError, KeyError):
            await ws.close(code=KODE_BELUM_MASUK)
            return
        pengguna = toko.pengguna_dari_token(token)
        if pengguna is None:
            await ws.send_json({"ok": False, "error": "Belum masuk atau sesi sudah habis."})
            await ws.close(code=KODE_BELUM_MASUK)
            return
        sekolah_id = pengguna["sekolah_id"]
        if not kapasitas.ambil(sekolah_id):
            await ws.send_json({"ok": False, "error": "Server sedang penuh. Coba lagi beberapa menit lagi."})
            await ws.close(code=KODE_PENUH)
            return
        sesi = None
        try:
            pengaturan = toko.sekolah(sekolah_id)
            riwayat = buat_riwayat(data_dir / "klip" / str(sekolah_id), pengaturan)
            riwayat.prune()
            engine = await run_in_threadpool(buat_engine, riwayat)
            sesi = SesiKamera(engine, riwayat, toko, toko.perangkat_browser(sekolah_id))
            await ws.send_json({"ok": True, "sekolah": pengaturan["nama"], "klip": pengaturan["unggah_klip"],
                                "samarkan": pengaturan["samarkan_klip"]})
            print(f"[kamera] sesi dimulai: sekolah {sekolah_id}, aktif {kapasitas.aktif()}", flush=True)
            while True:
                pesan = await asyncio.wait_for(ws.receive(), IDLE_S)
                if pesan["type"] == "websocket.disconnect":
                    break
                if pesan.get("bytes") is not None:
                    await ws.send_json(await run_in_threadpool(sesi.proses, pesan["bytes"]))
                elif pesan.get("text"):
                    try:
                        isi = json.loads(pesan["text"])
                    except ValueError:
                        continue
                    if isinstance(isi, dict) and isi.get("aksi") == "ack":
                        await ws.send_json({"ok": True, "ack": await run_in_threadpool(sesi.ack)})
        except asyncio.TimeoutError:
            pass                                          # sesi diam terlalu lama: ditutup
        except WebSocketDisconnect:
            pass                                          # klien menutup sambungan: wajar
        except Exception as exc:                          # mesin gagal: sesi ditutup, server tetap hidup, TAPI jangan diam
            print(f"[kamera] sesi sekolah {sekolah_id} gagal: {exc.__class__.__name__}: {exc}", flush=True)
            traceback.print_exc()
            try:
                await ws.send_json({"ok": False, "error": f"Mesin deteksi di server gagal ({exc.__class__.__name__}). "
                                                          "Lapor ke pengelola; lognya sudah tercatat."})
            except Exception:
                pass                                      # sambungan sudah putus
        finally:
            if sesi is not None:
                await run_in_threadpool(sesi.tutup)
                print(f"[kamera] sesi selesai: sekolah {sekolah_id}", flush=True)
            kapasitas.lepas(sekolah_id)
            try:
                await ws.close()
            except Exception:
                pass

    return kapasitas

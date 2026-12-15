"""Penghubung CCTV SAHABAT: membaca gambar kamera di jaringan sekolah lalu meneruskannya ke server (ispo.osaosi.id).

Kenapa perlu: kamera CCTV/NVR ada di jaringan sekolah dan tidak terlihat dari internet; membuka port kamera ke internet adalah cara
paling sering CCTV dibobol. Penghubung hanya membuat sambungan KELUAR (WebSocket) ke server, tanpa setelan router.

Keamanan:
- alamat kamera (dengan sandinya) hanya ada di berkas konfigurasi lokal berizin 600; tidak pernah dikirim ke server (yang dikirim
  hanya nomor dan nama kamera, serta gambar JPEG);
- server harus https:// (kecuali localhost untuk uji), supaya gambar dan token tidak terbaca di jalan;
- token penghubung didapat lewat pairing (kode dari layar, dimasukkan guru di web); tidak ada sandi akun guru di sini.

Penghubung tidak menjalankan deteksi apa pun: hanya mengecilkan gambar (lebar 640), mengubahnya jadi JPEG, dan mengirimnya satu per
satu, menunggu balasan server sebelum mengirim frame berikutnya (jadi tidak membanjiri server atau jaringan sekolah).
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

import cv2
import numpy as np
import websockets

MAKS_KAMERA = 8
MAKS_ID = 63
JEDA_FRAME_S = 0.1                  # sasaran 10 gambar per detik per kamera
LEBAR_KIRIM = 640
MUTU_JPEG = 70
TUNGGU_BALASAN_S = 5.0
BACKOFF_S = (2, 5, 10, 30)
KODE_BELUM_MASUK, KODE_DIGANTI, KODE_PENUH = 4401, 4409, 4429
_LOKAL = ("localhost", "127.0.0.1", "::1")


class PenghubungError(Exception):
    """Alasan yang boleh ditampilkan ke pengguna (tanpa sandi kamera)."""


class Berhenti(PenghubungError):
    """Kesalahan yang tidak akan sembuh dengan mencoba lagi (token tidak sah, digantikan penghubung lain)."""


# ---------------------------------------------------------------------------------------------------- konfigurasi
def folder_konfig() -> Path:
    return Path(os.environ.get("SAHABAT_PENGHUBUNG_DIR") or (Path.home() / ".sahabat-penghubung"))


def jalur_konfig() -> Path:
    return folder_konfig() / "konfig.json"


def _kosong() -> dict:
    return {"server": "", "token": "", "kamera": []}


def muat(path: Path | None = None) -> dict:
    path = path or jalur_konfig()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return _kosong()
    except (OSError, ValueError):
        raise PenghubungError(f"Berkas konfigurasi {path} rusak atau tidak terbaca.") from None
    if not isinstance(data, dict) or not isinstance(data.get("kamera", []), list):
        raise PenghubungError(f"Isi berkas konfigurasi {path} tidak valid.")
    return {"server": str(data.get("server", "")), "token": str(data.get("token", "")), "kamera": data.get("kamera", [])}


def simpan(data: dict, path: Path | None = None) -> None:
    """Menulis atomik dengan izin 600: berkas ini memuat sandi kamera (di dalam alamat) dan token penghubung."""
    path = path or jalur_konfig()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".konfig.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def server_sah(url: str) -> str:
    """Alamat dasar server. https wajib, kecuali localhost (uji); jalur, kueri, dan login di alamat ditolak."""
    bagian = urlsplit((url or "").strip())
    if bagian.scheme not in ("http", "https") or not bagian.hostname:
        raise PenghubungError("Alamat server harus berbentuk https://nama-server (mis. https://ispo.osaosi.id).")
    if bagian.scheme == "http" and bagian.hostname not in _LOKAL and os.environ.get("SAHABAT_PENGHUBUNG_IZINKAN_HTTP") != "1":
        raise PenghubungError("Alamat server harus https:// supaya gambar dan token tidak terbaca di jalan.")
    if bagian.username or bagian.password or bagian.path not in ("", "/") or bagian.query or bagian.fragment:
        raise PenghubungError("Alamat server cukup nama server saja, tanpa jalur atau login.")
    return f"{bagian.scheme}://{bagian.netloc}"


def _nama_sah(nama) -> str:
    if not isinstance(nama, str) or not 1 <= len(nama.strip()) <= 40 or any(ord(c) < 32 for c in nama):
        raise PenghubungError("Nama kamera harus 1-40 huruf, tanpa karakter kontrol.")
    return nama.strip()


def tambah_kamera(data: dict, nama: str, url: str) -> int:
    """Menambah kamera dan mengembalikan nomornya (terkecil yang kosong, 0-63; paling banyak 8 kamera)."""
    nama = _nama_sah(nama)
    if not isinstance(url, str) or not url.strip() or any(ord(c) < 32 for c in url):
        raise PenghubungError("Alamat kamera kosong atau tidak valid.")
    if len(data["kamera"]) >= MAKS_KAMERA:
        raise PenghubungError(f"Satu penghubung paling banyak {MAKS_KAMERA} kamera.")
    dipakai = {k["id"] for k in data["kamera"]}
    nomor = next(i for i in range(MAKS_ID + 1) if i not in dipakai)
    data["kamera"].append({"id": nomor, "nama": nama, "url": url.strip()})
    return nomor


def hapus_kamera(data: dict, nomor: int) -> bool:
    sebelum = len(data["kamera"])
    data["kamera"] = [k for k in data["kamera"] if k["id"] != nomor]
    return len(data["kamera"]) < sebelum


def rentang_channel(teks: str) -> list[int]:
    """"1-8" -> [1..8]; "3" -> [3]; "1,3,5" -> [1,3,5]. Channel 1-64."""
    hasil: list[int] = []
    for bagian in str(teks).split(","):
        bagian = bagian.strip()
        cocok = re.fullmatch(r"(\d{1,2})(?:-(\d{1,2}))?", bagian)
        if not cocok:
            raise PenghubungError('Channel harus berbentuk "1", "1-8", atau "1,3,5".')
        awal, akhir = int(cocok.group(1)), int(cocok.group(2) or cocok.group(1))
        if not 1 <= awal <= akhir <= 64:
            raise PenghubungError("Channel harus 1 sampai 64 dan awal tidak boleh melebihi akhir.")
        hasil += range(awal, akhir + 1)
    return sorted(set(hasil))


# ---------------------------------------------------------------------------------------------------- pairing
def _json(url: str, data: dict | None = None, timeout: float = 15.0) -> tuple[int, dict]:
    req = urllib.request.Request(url, data=None if data is None else json.dumps(data).encode(),
                                 headers={"Content-Type": "application/json"}, method="GET" if data is None else "POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read() or b"{}")
        except ValueError:
            return exc.code, {}
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise PenghubungError(f"Tidak bisa menghubungi server: {exc.__class__.__name__}. Periksa alamat server dan internet.") from None


def pairing_mulai(server: str, nama: str) -> dict:
    status, d = _json(server_sah(server) + "/api/pairing/mulai", {"nama": _nama_sah(nama)})
    if status != 200 or not d.get("ok"):
        raise PenghubungError(d.get("error") or f"Server menolak permintaan pairing (kode {status}).")
    return d


def pairing_tunggu(server: str, kode: str, rahasia: str, jeda_s: float = 3.0, batas_s: float = 660.0,
                   sleep=time.sleep, now=time.monotonic, tampil=lambda teks: None) -> str:
    """Menunggu guru memasukkan kode di web, lalu mengembalikan token penghubung (hanya diberikan sekali)."""
    server = server_sah(server)
    mulai = now()
    while now() - mulai < batas_s:
        status, d = _json(server + "/api/pairing/cek", {"kode": kode, "rahasia": rahasia})
        if status == 200 and d.get("status") == "siap" and d.get("token"):
            tampil(f"Terhubung ke {d.get('sekolah', 'sekolah')}.")
            return d["token"]
        if status == 200 and d.get("status") == "kedaluwarsa":
            raise PenghubungError("Kode sudah kedaluwarsa. Jalankan pairing lagi.")
        if status not in (200, 429):
            raise PenghubungError(d.get("error") or f"Pairing gagal (kode {status}).")
        sleep(jeda_s)
    raise PenghubungError("Waktu menunggu habis. Jalankan pairing lagi.")


# ---------------------------------------------------------------------------------------------------- sumber gambar dan pengiriman
class SumberKamera:
    """Satu kamera: pembukaan RTSP/HTTP dengan penyambungan ulang otomatis memakai pembaca bawaan aplikasi lokal."""

    def __init__(self, url: str) -> None:
        from sahabat.source import VideoSource
        self._sumber = VideoSource(url)
        self._sumber.start()

    def baca(self) -> np.ndarray | None:
        got = self._sumber.read()
        return None if got is None else got[1]

    def galat(self) -> str:
        return self._sumber.error

    def tutup(self) -> None:
        self._sumber.stop()


def kodekan(frame: np.ndarray) -> bytes | None:
    if frame.shape[1] > LEBAR_KIRIM:
        frame = cv2.resize(frame, (LEBAR_KIRIM, round(frame.shape[0] * LEBAR_KIRIM / frame.shape[1])))
    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, MUTU_JPEG])
    return buf.tobytes() if ok else None


def alamat_ws(server: str) -> str:
    server = server_sah(server)
    return ("wss://" if server.startswith("https://") else "ws://") + server.split("://", 1)[1] + "/ws/penghubung"


async def _sesi(konfig: dict, sumber: dict, henti: asyncio.Event, log) -> None:
    async with websockets.connect(alamat_ws(konfig["server"]), max_size=2 ** 20, open_timeout=15,
                                  ping_interval=20, ping_timeout=20) as ws:
        await ws.send(json.dumps({"token": konfig["token"], "kamera": [{"id": k["id"], "nama": k["nama"]} for k in konfig["kamera"]]}))
        jawab = json.loads(await asyncio.wait_for(ws.recv(), 30))
        if not jawab.get("ok") and not jawab.get("ditolak"):
            raise Berhenti(jawab.get("error") or "Server menolak penghubung ini.")
        for t in jawab.get("ditolak", []):
            log(f"Kamera {t.get('id')} ditolak server: {t.get('alasan', '')}")
        diterima = [c for c in jawab.get("diterima", []) if c in sumber]
        if not diterima:
            raise ConnectionError("Server belum bisa menerima kamera (penuh?). Mencoba lagi nanti.")
        log(f"Tersambung. Kamera yang berjalan: {', '.join(str(c) for c in diterima)}")
        balasan = {c: asyncio.Event() for c in diterima}
        alarm: dict[int, int] = {}
        nama = {k["id"]: k["nama"] for k in konfig["kamera"]}

        async def penerima() -> None:
            async for pesan in ws:
                try:
                    d = json.loads(pesan)
                except ValueError:
                    continue
                cid = d.get("kamera")
                if cid not in balasan:
                    continue
                if d.get("bar") in ("jatuh", "kekerasan") and d.get("alarm_seq", 0) > alarm.get(cid, 0):
                    log(f"ALARM di {nama.get(cid, cid)}: {d.get('text', d['bar'])}")
                alarm[cid] = d.get("alarm_seq", alarm.get(cid, 0))
                balasan[cid].set()

        async def pengirim(cid: int) -> None:
            while True:
                mulai = time.monotonic()
                frame = sumber[cid].baca()
                jpeg = kodekan(frame) if frame is not None else None
                if jpeg is None:                                  # kamera belum tersambung: coba lagi sebentar
                    await asyncio.sleep(0.5)
                    continue
                balasan[cid].clear()
                await ws.send(bytes([cid]) + jpeg)
                try:
                    await asyncio.wait_for(balasan[cid].wait(), TUNGGU_BALASAN_S)
                except asyncio.TimeoutError:
                    pass
                await asyncio.sleep(max(0.0, JEDA_FRAME_S - (time.monotonic() - mulai)))

        tugas = [asyncio.create_task(penerima())] + [asyncio.create_task(pengirim(c)) for c in diterima]
        penunggu = asyncio.create_task(henti.wait())
        try:
            selesai, _ = await asyncio.wait([*tugas, penunggu], return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in [*tugas, penunggu]:
                t.cancel()
            await asyncio.gather(*tugas, penunggu, return_exceptions=True)
        for t in selesai:
            if t is not penunggu and not t.cancelled() and t.exception() is not None:
                raise t.exception()


async def jalankan(konfig: dict, buka_sumber=SumberKamera, henti: asyncio.Event | None = None, log=print,
                   backoff=BACKOFF_S) -> None:
    """Menjalankan penghubung sampai `henti` di-set, menyambung ulang sendiri bila jaringan putus."""
    henti = henti or asyncio.Event()
    if not konfig.get("token"):
        raise PenghubungError("Penghubung belum dipasangkan. Jalankan: python -m penghubung pasang --server https://...")
    if not konfig.get("kamera"):
        raise PenghubungError("Belum ada kamera. Tambahkan dengan: python -m penghubung tambah ...")
    sumber = {k["id"]: buka_sumber(k["url"]) for k in konfig["kamera"]}
    gagal = 0
    try:
        while not henti.is_set():
            try:
                await _sesi(konfig, sumber, henti, log)
                gagal = 0
            except Berhenti:
                raise
            except websockets.exceptions.ConnectionClosed as exc:
                kode = exc.rcvd.code if exc.rcvd else None
                if kode == KODE_BELUM_MASUK:
                    raise Berhenti("Penghubung ini tidak dikenal server atau akses sudah dicabut. Pasangkan lagi (pairing).") from None
                if kode == KODE_DIGANTI:
                    raise Berhenti("Penghubung lain dengan token yang sama sudah tersambung; yang ini dihentikan.") from None
                log(f"Sambungan ditutup server (kode {kode}).")
            except (OSError, websockets.exceptions.WebSocketException, asyncio.TimeoutError, json.JSONDecodeError) as exc:
                log(f"Sambungan gagal: {exc.__class__.__name__}. Mencoba lagi.")
            if henti.is_set():
                break
            tunggu = backoff[min(gagal, len(backoff) - 1)]
            gagal += 1
            try:
                await asyncio.wait_for(henti.wait(), tunggu)
            except asyncio.TimeoutError:
                pass
    finally:
        for s in sumber.values():
            try:
                s.tutup()
            except Exception:
                pass

"""Penghubung CCTV SAHABAT: membaca gambar kamera di jaringan sekolah lalu meneruskannya ke server (ispo.osaosi.id).

Kenapa perlu: kamera CCTV/NVR ada di jaringan sekolah dan tidak terlihat dari internet; membuka port kamera ke internet adalah cara
paling sering CCTV dibobol. Penghubung hanya membuat sambungan KELUAR (WebSocket) ke server, tanpa setelan router.

Keamanan:
- alamat kamera (dengan sandinya) hanya ada di berkas konfigurasi lokal berizin 600; tidak pernah dikirim ke server (yang dikirim
  hanya nomor dan nama kamera, serta gambar JPEG);
- server harus https:// (kecuali localhost untuk uji), supaya gambar dan token tidak terbaca di jalan;
- token penghubung didapat lewat pairing (kode dari layar, dimasukkan guru di web); tidak ada sandi akun guru di sini.

Penghubung tidak menjalankan deteksi apa pun: hanya mengecilkan gambar (lebar 640), mengubahnya jadi JPEG, dan mengirimnya satu per
satu, paling banyak tiga frame sekaligus yang belum dikonfirmasi server (jadi tidak membanjiri server atau jaringan sekolah).
"""
from __future__ import annotations

import asyncio
import collections
import functools
import json
import os
import re
import socket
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
MAKS_SENSOR = 4
MAKS_ID = 63
def _fps_dari_env(env=None) -> float:
    """Laju kirim gambar per kamera (2-15 fps). Satu frame ±33 KB (mutu 60): 5 fps ≈ 1,3 Mbps, 10 fps ≈ 2,7 Mbps, 15 fps ≈ 4 Mbps unggah per kamera."""
    try:
        return min(15.0, max(2.0, float((env if env is not None else os.environ).get("SAHABAT_PENGHUBUNG_FPS", "15"))))
    except ValueError:
        return 15.0


JEDA_FRAME_S = 1 / _fps_dari_env()  # bawaan 15 (sebanyak yang dihasilkan kamera); turunkan bila unggahan sekolah tidak cukup
LAPOR_S = 30.0                      # selang baris statistik kirim per kamera
MAKS_TERTUNDA = 3                   # frame yang boleh terkirim tanpa jawaban: jarak jauh ke server tidak lagi membatasi laju
LEBAR_KIRIM = 640
def _mutu_dari_env(env=None) -> int:
    """Mutu JPEG 40-90 (SAHABAT_PENGHUBUNG_MUTU). 60 bawaan: ±20% lebih ringan dari 70 dengan selisih yang nyaris tak terlihat di 640 px."""
    try:
        return min(90, max(40, int((env if env is not None else os.environ).get("SAHABAT_PENGHUBUNG_MUTU", "60"))))
    except ValueError:
        return 60


MUTU_JPEG = _mutu_dari_env()
TUNGGU_BALASAN_S = 5.0
BACKOFF_S = (2, 5, 10, 30)
KODE_BELUM_MASUK, KODE_DIGANTI, KODE_PENUH = 4401, 4409, 4429
BIT_RUVIEW = 0x80                     # byte pertama pesan biner: 0x80|id sensor = salinan datagram UDP papan RuView untuk server RuView di cloud
BIT_AUDIO = 0x40                      # byte pertama pesan biner: 0x40|id = blok suara PCM 16 kHz mono int16; id saja = gambar JPEG
JEDA_BUKA_AUDIO_S = (5, 15, 60)
_LOKAL = ("localhost", "127.0.0.1", "::1")


class PenghubungError(Exception):
    """Alasan yang boleh ditampilkan ke pengguna (tanpa sandi kamera)."""


class MuatUlang(Exception):
    """Perintah dari halaman web mengubah daftar kamera: sambungan ditutup dan dibuka lagi dengan daftar yang baru."""


class Berhenti(PenghubungError):
    """Kesalahan yang tidak akan sembuh dengan mencoba lagi (token tidak sah, digantikan penghubung lain)."""


# ---------------------------------------------------------------------------------------------------- konfigurasi
def folder_konfig() -> Path:
    return Path(os.environ.get("SAHABAT_PENGHUBUNG_DIR") or (Path.home() / ".sahabat-penghubung"))


def jalur_konfig() -> Path:
    return folder_konfig() / "konfig.json"


def _kosong() -> dict:
    return {"server": "", "token": "", "kamera": [], "sensor": []}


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
    sensor = data.get("sensor", [])
    if not isinstance(sensor, list):
        raise PenghubungError(f"Isi berkas konfigurasi {path} tidak valid (sensor).")
    return {"server": str(data.get("server", "")), "token": str(data.get("token", "")), "kamera": data.get("kamera", []), "sensor": sensor}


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


def tambah_kamera(data: dict, nama: str, url: str, audio: bool = False) -> int:
    """Menambah kamera dan mengembalikan nomornya (terkecil yang kosong, 0-63; paling banyak 8 kamera).
    audio=True: suara kamera ikut dikirim untuk peringatan kata kasar (pilihan sekolah; mikrofon kamera harus menyala)."""
    nama = _nama_sah(nama)
    if not isinstance(url, str) or not url.strip() or any(ord(c) < 32 for c in url):
        raise PenghubungError("Alamat kamera kosong atau tidak valid.")
    if len(data["kamera"]) >= MAKS_KAMERA:
        raise PenghubungError(f"Satu penghubung paling banyak {MAKS_KAMERA} kamera.")
    dipakai = {k["id"] for k in data["kamera"]}
    nomor = next(i for i in range(MAKS_ID + 1) if i not in dipakai)
    data["kamera"].append({"id": nomor, "nama": nama, "url": url.strip(), **({"audio": True} if audio else {})})
    return nomor


def hapus_kamera(data: dict, nomor: int) -> bool:
    sebelum = len(data["kamera"])
    data["kamera"] = [k for k in data["kamera"] if k["id"] != nomor]
    return len(data["kamera"]) < sebelum


def tambah_sensor(data: dict, nama: str, port: str, baud: int) -> int:
    """Menambah sensor WiFi (papan ESP32 di port serial) dan mengembalikan nomornya (0-3; paling banyak 4)."""
    nama = _nama_sah(nama)
    if not isinstance(port, str) or not port.strip() or any(ord(c) < 32 for c in port):
        raise PenghubungError("Port serial kosong atau tidak valid.")
    if port.strip().startswith("udp:"):
        from .csi import parse_udp
        try:
            parse_udp(port.strip())
        except ValueError as exc:
            raise PenghubungError(f"Sumber UDP tidak valid ({exc}). Contoh: udp:5005@192.168.100.40") from None
    if not isinstance(baud, int) or isinstance(baud, bool) or not 9600 <= baud <= 3_000_000:
        raise PenghubungError("Baud rate harus 9600 sampai 3000000.")
    daftar = data.setdefault("sensor", [])
    if len(daftar) >= MAKS_SENSOR:
        raise PenghubungError(f"Satu penghubung paling banyak {MAKS_SENSOR} sensor.")
    dipakai = {x["id"] for x in daftar}
    nomor = next(i for i in range(MAKS_SENSOR) if i not in dipakai)
    daftar.append({"id": nomor, "nama": nama, "port": port.strip(), "baud": baud})
    return nomor


def hapus_sensor(data: dict, nomor: int) -> bool:
    sebelum = len(data.get("sensor", []))
    data["sensor"] = [x for x in data.get("sensor", []) if x["id"] != nomor]
    return len(data["sensor"]) < sebelum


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


def aktifkan_dari_berkas(berkas: Path, tampil=lambda teks: None, sleep=time.sleep, now=time.monotonic) -> str:
    """Tersambung ke akun sekolah memakai berkas aktivasi sekali pakai dari paket unduhan (tanpa mengetik kode). Mengembalikan alamat server.
    Berkas dihapus sesudah dipakai: tidak ada rahasia tersisa di komputer."""
    import json
    try:
        isi = json.loads(Path(berkas).read_text(encoding="utf-8"))
        server, kode, rahasia = isi["server"], isi["kode"], isi["rahasia"]
    except (OSError, ValueError, KeyError, TypeError):
        raise PenghubungError("Berkas aktivasi tidak ditemukan atau rusak. Unduh ulang paket Penyambung dari situs.") from None
    server = server_sah(server)
    token = pairing_tunggu(server, kode, rahasia, batas_s=60.0, sleep=sleep, now=now, tampil=tampil)
    data = muat()
    data["server"], data["token"] = server, token
    simpan(data)
    try:
        Path(berkas).unlink()
    except OSError:
        pass
    return server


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

    def baca_baru(self, sejak: float | None):
        """(cap waktu, frame) bila ada frame yang BELUM dikirim (cap waktu beda dari `sejak`), selain itu None: tiap frame kamera dikirim sekali."""
        got = self._sumber.read()
        return None if got is None or got[0] == sejak else got

    def galat(self) -> str:
        return self._sumber.error

    def tutup(self) -> None:
        self._sumber.stop()


def buka_audio_nyata(url: str, nama: str):
    """Pembaca audio RTSP (PyAV). Melempar OSError dengan pesan jelas bila kamera tidak punya jalur audio atau paket 'av' belum terpasang."""
    try:
        from sahabat.mic_kamera import KameraMic
        return KameraMic(url, nama)
    except ImportError:
        raise OSError("Paket 'av' belum terpasang. Jalankan: pip install av") from None


def periksa_audio(url: str, buka=buka_audio_nyata, detik: float = 4.0, now=time.monotonic) -> tuple[bool, str]:
    """Membuka jalur audio kamera beberapa detik dan melaporkan apakah suaranya benar-benar masuk. (ok, pesan)."""
    try:
        mic = buka(url, "uji")
    except Exception as exc:
        return False, str(exc)[:200] or exc.__class__.__name__
    puncak, n = 0.0, 0
    try:
        mulai = now()
        while now() - mulai < detik:
            blok = mic.read()
            if blok is None:
                continue
            n += 1
            puncak = max(puncak, float(np.max(np.abs(blok.astype(np.float32)))) / 32768.0)
    except OSError as exc:
        return False, str(exc)[:200] or "audio kamera putus"
    finally:
        mic.close()
    if n == 0:
        return False, "Jalur audio ada tetapi tidak ada suara yang masuk."
    if puncak < 0.002:
        return True, "Jalur audio ada tetapi HENING: volume mikrofon kamera mungkin 0 atau mikrofon tidak terpasang. Bicara dekat kamera, lalu uji lagi."
    return True, f"Audio OK (suara tertangkap, puncak {puncak * 100:.0f}%)."


def peneruskan_udp(tujuan: str):
    """Fungsi yang mengirim salinan datagram ke `host:port` (mis. server RuView lokal di Docker). Galat jaringan diabaikan."""
    host, _, port = tujuan.rpartition(":")
    if not host or not port.isdigit() or not 1 <= int(port) <= 65535:
        raise PenghubungError(f"Tujuan peneruskan harus host:port, bukan '{tujuan}'.")
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    alamat = (host, int(port))

    def kirim(data: bytes) -> None:
        try:
            sock.sendto(data, alamat)
        except OSError:
            pass
    return kirim


def buat_sensor_nyata(cfg: dict, rekam=None, mentah: bool = False):
    """Sensor WiFi dari satu entri konfigurasi; pembaca serialnya langsung berjalan.
    SAHABAT_RUVIEW_TERUSKAN=host:port[,host:port] meneruskan salinan tiap datagram UDP papan (mis. 127.0.0.1:5006 ke server RuView di Docker)."""
    from .csi import BAUD_BAWAAN, Sensor
    sensor = Sensor(cfg["nama"], cfg["port"], int(cfg.get("baud", BAUD_BAWAAN)), cfg.get("dasar"), rekam=rekam)
    for tujuan in filter(None, (t.strip() for t in os.environ.get("SAHABAT_RUVIEW_TERUSKAN", "").split(","))):
        if str(cfg["port"]).startswith("udp:"):
            sensor.tambah_pendengar(peneruskan_udp(tujuan))
    if mentah:
        sensor.nyalakan_mentah()
    sensor.mulai()
    return sensor


def kodekan(frame: np.ndarray) -> bytes | None:
    if frame.shape[1] > LEBAR_KIRIM:
        frame = cv2.resize(frame, (LEBAR_KIRIM, round(frame.shape[0] * LEBAR_KIRIM / frame.shape[1])))
    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, MUTU_JPEG])
    return buf.tobytes() if ok else None


def alamat_ws(server: str) -> str:
    server = server_sah(server)
    return ("wss://" if server.startswith("https://") else "ws://") + server.split("://", 1)[1] + "/ws/penghubung"


async def _sesi(konfig: dict, sumber: dict, henti: asyncio.Event, log, buka_audio=buka_audio_nyata, sensors: dict | None = None,
                pantau=None) -> None:
    async with websockets.connect(alamat_ws(konfig["server"]), max_size=2 ** 20, open_timeout=15,
                                  ping_interval=20, ping_timeout=20) as ws:
        sensors = sensors or {}
        hello = {"token": konfig["token"], "kamera": [
            {"id": k["id"], "nama": k["nama"], **({"audio": True} if k.get("audio") else {})} for k in konfig["kamera"]]}
        if sensors:
            hello["sensor"] = [{"id": i, "nama": sn.nama} for i, sn in sensors.items()]
        hello["terima"] = True                                  # minta konfirmasi penerimaan seketika per frame (server lama mengabaikannya)
        await ws.send(json.dumps(hello))
        jawab = json.loads(await asyncio.wait_for(ws.recv(), 30))
        if not jawab.get("ok") and not jawab.get("ditolak"):
            raise Berhenti(jawab.get("error") or "Server menolak penghubung ini.")
        for t in jawab.get("ditolak", []):
            log(f"Kamera {t.get('id')} ditolak server: {t.get('alasan', '')}")
        diterima = [c for c in jawab.get("diterima", []) if c in sumber]
        if konfig["kamera"] and not diterima:
            raise ConnectionError("Server belum bisa menerima kamera (penuh?). Mencoba lagi nanti.")
        log(f"Tersambung. Kamera yang berjalan: {', '.join(str(c) for c in diterima) or '(tidak ada)'}"
            + (f". Sensor WiFi: {', '.join(sn.nama for sn in sensors.values())}" if sensors else ""))
        terima_didukung = bool(jawab.get("terima"))              # False = server lama: jawaban penilaian dipakai sebagai konfirmasi
        balasan = {c: asyncio.Event() for c in diterima}
        tertunda = {c: 0 for c in diterima}
        waktu_kirim = {c: collections.deque(maxlen=8) for c in diterima}     # saat tiap frame dikirim, untuk mengukur waktu jawab
        statistik = {c: {"kirim": 0, "byte": 0, "rtt": 0.0, "jawab": 0, "tunda_maks": 0} for c in diterima}
        alarm: dict[int, int] = {}
        nama = {k["id"]: k["nama"] for k in konfig["kamera"]}

        kerja_perintah: set[asyncio.Task] = set()
        minta_muat_ulang = asyncio.Event()

        async def kerjakan_perintah(rid: int, d: dict) -> None:
            """Perintah dari halaman web (pindai, kalibrasi 30-120 detik, dst.) berjalan di thread dan jawabannya dikirim bila sudah siap."""
            from .perintah import jalankan_perintah
            hasil = await asyncio.get_running_loop().run_in_executor(None, functools.partial(jalankan_perintah, sensors=sensors), d)
            await ws.send(json.dumps({"jawab": rid, **hasil}))
            if hasil.get("muat_ulang"):
                minta_muat_ulang.set()

        async def pemuat_ulang() -> None:
            await minta_muat_ulang.wait()
            raise MuatUlang()                                                        # daftar kamera atau sensor berubah: sambung ulang dengan daftar baru

        async def penerima() -> None:
            async for pesan in ws:
                try:
                    d = json.loads(pesan)
                except ValueError:
                    continue
                if isinstance(d, dict) and "perintah" in d:
                    rid = d["perintah"]
                    if isinstance(rid, int) and not isinstance(rid, bool):
                        kerja = asyncio.create_task(kerjakan_perintah(rid, d))         # di tugas sendiri: pembaca pesan (konfirmasi frame) tidak boleh berhenti
                        kerja_perintah.add(kerja)
                        kerja.add_done_callback(kerja_perintah.discard)
                    continue
                cid = d.get("kamera")
                if cid not in balasan:
                    continue
                if d.get("bar") in ("jatuh", "kekerasan") and d.get("alarm_seq", 0) > alarm.get(cid, 0):
                    log(f"ALARM di {nama.get(cid, cid)}: {d.get('text', d['bar'])}")
                alarm[cid] = d.get("alarm_seq", alarm.get(cid, 0))
                if d.get("terima") or ("ack" not in d and not terima_didukung):
                    tertunda[cid] = max(0, tertunda[cid] - 1)
                    if waktu_kirim[cid]:
                        statistik[cid]["rtt"] += time.monotonic() - waktu_kirim[cid].popleft()
                        statistik[cid]["jawab"] += 1
                balasan[cid].set()

        async def pengirim(cid: int) -> None:
            sumber_c, cap_terakhir, kirim_terakhir = sumber[cid], None, 0.0
            while True:
                while tertunda[cid] >= MAKS_TERTUNDA:             # sudah ada dua frame di jalan: tunggu satu jawaban
                    balasan[cid].clear()
                    try:
                        await asyncio.wait_for(balasan[cid].wait(), TUNGGU_BALASAN_S)
                    except asyncio.TimeoutError:
                        tertunda[cid] = 0                         # jawaban hilang (server menjatuhkan frame): lanjut saja
                if hasattr(sumber_c, "baca_baru"):                # kamera nyata: kirim tiap frame BARU (irama rata, tanpa kembar)
                    got = sumber_c.baca_baru(cap_terakhir)
                    if got is None:
                        await asyncio.sleep(0.004)
                        continue
                    cap_terakhir, frame = got
                else:
                    frame = sumber_c.baca()
                jpeg = kodekan(frame) if frame is not None else None
                if jpeg is None:                                  # kamera belum tersambung: coba lagi sebentar
                    await asyncio.sleep(0.5)
                    continue
                sisa = JEDA_FRAME_S - (time.monotonic() - kirim_terakhir)
                if sisa > 0 and hasattr(sumber_c, "baca_baru"):
                    continue                                      # belum waktunya (batas laju); frame terbaru dipakai di putaran berikutnya
                kirim_terakhir = time.monotonic()
                tertunda[cid] += 1
                waktu_kirim[cid].append(kirim_terakhir)
                statistik[cid]["kirim"] += 1
                statistik[cid]["byte"] += len(jpeg)
                await ws.send(bytes([cid]) + jpeg)
                if not hasattr(sumber_c, "baca_baru"):
                    await asyncio.sleep(max(0.0, JEDA_FRAME_S - (time.monotonic() - kirim_terakhir)))

        alamat = {k["id"]: k["url"] for k in konfig["kamera"]}
        audio_ok = [c for c in jawab.get("audio", []) if c in sumber]
        if any(k.get("audio") for k in konfig["kamera"]) and not audio_ok:
            log("Audio kamera diminta, tetapi server belum menyalakan fitur audio atau sedang penuh. Gambar tetap berjalan.")

        async def pengirim_audio(cid: int) -> None:
            """Membaca audio kamera dan mengirim blok 0,1 detik; membuka ulang sendiri bila kamera/jaringan bermasalah."""
            loop, mic, gagal = asyncio.get_running_loop(), None, 0
            try:
                while True:
                    if mic is None:
                        try:
                            mic = await loop.run_in_executor(None, buka_audio, alamat[cid], nama.get(cid, str(cid)))
                            log(f"Audio kamera {nama.get(cid, cid)} aktif.")
                            gagal = 0
                        except Exception as exc:
                            tunggu = JEDA_BUKA_AUDIO_S[min(gagal, len(JEDA_BUKA_AUDIO_S) - 1)]
                            gagal += 1
                            log(f"Audio kamera {nama.get(cid, cid)} belum bisa dibuka: {str(exc)[:160] or exc.__class__.__name__}. Coba lagi {tunggu} dtk.")
                            await asyncio.sleep(tunggu)
                            continue
                    try:
                        blok = await loop.run_in_executor(None, mic.read)
                    except OSError as exc:
                        log(f"Audio kamera {nama.get(cid, cid)} terputus: {str(exc)[:160]}. Membuka ulang.")
                        mic.close(); mic = None
                        await asyncio.sleep(JEDA_BUKA_AUDIO_S[0])
                        continue
                    if blok is not None:
                        await ws.send(bytes([BIT_AUDIO | cid]) + blok.astype("<i2").tobytes())
            finally:
                if mic is not None:
                    mic.close()

        async def pengirim_sensor() -> None:
            """Ringkasan sensor WiFi tiap detik (status dan skor saja; data CSI mentah tidak pernah keluar dari komputer ini)."""
            while True:
                ringkas = []
                for sid, sn in sensors.items():
                    r = sn.status()
                    ringkas.append({"id": sid, "nama": sn.nama, "tingkat": r["tingkat"], "skor": r["skor"], "paket": r["paket"], "rssi": r["rssi"],
                                "rv": r.get("rv")})
                await ws.send(json.dumps({"sensor": ringkas}))
                await asyncio.sleep(1.0)

        kalibrasi: dict[int, dict] = {}                                            # id sensor -> keadaan kalibrasi dari jendela Penyambung
        pekerjaan: set[asyncio.Task] = set()

        async def kalibrasi_lokal(sid: int, detik: int) -> None:
            from .perintah import jalankan_perintah
            kalibrasi[sid] = {"sedang": True, "detik": detik, "mulai": time.time()}
            hasil = await asyncio.get_running_loop().run_in_executor(
                None, functools.partial(jalankan_perintah, sensors=sensors), {"aksi": "kalibrasi_sensor", "id": sid, "detik": detik})
            kalibrasi[sid] = {"sedang": False, "ok": bool(hasil.get("ok")), "pesan": str(hasil.get("error") or "")}

        async def pengawas_lokal() -> None:
            """Jembatan ke jendela Penyambung (jembatan.py): tulis keadaan sensor, jalankan permintaan kalibrasi, dan sambung ulang bila
            daftar sensor di konfigurasi berubah (misalnya papan baru dipasang dari jendela)."""
            from . import jembatan
            while True:
                try:
                    status = []
                    for sid, sn in sensors.items():
                        r = sn.status()
                        status.append({"id": sid, "nama": sn.nama, "port": getattr(sn, "port", ""), "tingkat": r["tingkat"], "skor": r["skor"],
                                       "paket": r["paket"], "rssi": r["rssi"], "dikalibrasi": r["tingkat"] != "belum_kalibrasi",
                                       "galat": str(getattr(sn, "galat", "") or ""), "kalibrasi": kalibrasi.get(sid)})
                    jembatan.tulis_status(status)
                    minta = jembatan.ambil_permintaan()
                    if minta and minta["id"] in sensors and not any(k.get("sedang") for k in kalibrasi.values()):
                        tugas_k = asyncio.create_task(kalibrasi_lokal(minta["id"], minta["detik"]))
                        pekerjaan.add(tugas_k)
                        tugas_k.add_done_callback(pekerjaan.discard)
                    baru = pantau()
                    terbaru = {(x["id"], x["port"]) for x in baru.get("sensor", [])}
                    sekarang = {(sid, getattr(sn, "port", "")) for sid, sn in sensors.items()}
                    kamera_baru = {(k["id"], k.get("url")) for k in baru.get("kamera", [])}
                    kamera_kini = {(k["id"], k.get("url")) for k in konfig.get("kamera", [])}
                    if (terbaru != sekarang or kamera_baru != kamera_kini) and not any(k.get("sedang") for k in kalibrasi.values()):
                        minta_muat_ulang.set()                                     # kamera atau papan ditambah/dihapus dari jendela: sambung ulang
                except Exception:                                                  # noqa: BLE001 - jembatan ke jendela tidak boleh mengganggu pengiriman
                    pass
                await asyncio.sleep(1.0)

        async def pengirim_detak() -> None:
            """Tanpa kamera dan sensor tidak ada lalu lintas lain; detak mencegah server menutup sambungan yang menunggu perintah dari web."""
            while True:
                await ws.send(json.dumps({"detak": 1}))
                await asyncio.sleep(15.0)

        # Server RuView di cloud: bila server mengizinkan (jawaban hello memuat "ruview"), salinan tiap datagram UDP papan dikirim lewat sambungan ini.
        antre_ruview: asyncio.Queue | None = None
        pendengar_ruview: list = []
        if jawab.get("ruview") and sensors:
            antre_ruview = asyncio.Queue(maxsize=256)
            loop_ruview = asyncio.get_running_loop()

            def taruh_ruview(item: bytes) -> None:
                try:
                    antre_ruview.put_nowait(item)
                except asyncio.QueueFull:
                    pass                                              # jaringan lambat: paket lama dibuang, papan terus mengirim yang baru

            for sid, sn in sensors.items():
                if hasattr(sn, "tambah_pendengar") and str(getattr(sn, "port", "")).startswith("udp:"):
                    fn = (lambda data, sid=sid: loop_ruview.call_soon_threadsafe(taruh_ruview, bytes([BIT_RUVIEW | sid]) + data))
                    sn.tambah_pendengar(fn)
                    pendengar_ruview.append((sn, fn))
            log("Server RuView di cloud aktif untuk sekolah ini: paket papan diteruskan lewat sambungan ini.")

        async def pengirim_ruview() -> None:
            while True:
                await ws.send(await antre_ruview.get())

        async def pelapor() -> None:
            """Tiap 30 dtk satu baris per kamera: laju kirim, beban unggah, dan waktu jawab server. Untuk menilai kelancaran di jaringan sekolah."""
            while True:
                await asyncio.sleep(LAPOR_S)
                for cid, s in statistik.items():
                    rtt = f"{s['rtt'] / s['jawab'] * 1000:.0f} ms" if s["jawab"] else "-"
                    log(f"Kamera {nama.get(cid, cid)}: {s['kirim'] / LAPOR_S:.1f} gambar/dtk, {s['byte'] / LAPOR_S / 1024:.0f} KB/dtk "
                        f"(~{s['byte'] * 8 / LAPOR_S / 1e6:.1f} Mbps), waktu jawab server {rtt}")
                    s.update(kirim=0, byte=0, rtt=0.0, jawab=0)

        tugas = [asyncio.create_task(penerima()), asyncio.create_task(pemuat_ulang())] + ([asyncio.create_task(pengirim_detak())] if not diterima and not sensors else []) \
            + ([asyncio.create_task(pelapor())] if diterima else []) + ([asyncio.create_task(pengirim_ruview())] if antre_ruview is not None else [])
        tugas = tugas + [asyncio.create_task(pengirim(c)) for c in diterima] \
            + [asyncio.create_task(pengirim_audio(c)) for c in audio_ok] + ([asyncio.create_task(pengirim_sensor())] if sensors else []) \
            + ([asyncio.create_task(pengawas_lokal())] if pantau is not None else [])
        penunggu = asyncio.create_task(henti.wait())
        try:
            selesai, _ = await asyncio.wait([*tugas, penunggu], return_when=asyncio.FIRST_COMPLETED)
        finally:
            for k in list(kerja_perintah):
                k.cancel()
            for sn, fn in pendengar_ruview:                          # sensor hidup lebih lama dari sambungan: salinan lama tidak boleh menumpuk di sambungan berikutnya
                sn.hapus_pendengar(fn)
            for t in [*tugas, penunggu]:
                t.cancel()
            await asyncio.gather(*tugas, penunggu, return_exceptions=True)
        for t in selesai:
            if t is not penunggu and not t.cancelled() and t.exception() is not None:
                raise t.exception()


async def jalankan(konfig: dict, buka_sumber=SumberKamera, henti: asyncio.Event | None = None, log=print,
                   backoff=BACKOFF_S, buka_audio=buka_audio_nyata, buka_sensor=buat_sensor_nyata, muat_ulang=None) -> None:
    """Menjalankan penghubung sampai `henti` di-set, menyambung ulang sendiri bila jaringan putus.

    `muat_ulang` (fungsi yang mengembalikan konfigurasi terbaru, mis. `muat`) menyalakan mode kelola dari halaman web: penghubung boleh
    mulai tanpa kamera, dan setelah perintah tambah/hapus dari web ia membaca konfigurasi lagi lalu menyambung ulang."""
    henti = henti or asyncio.Event()
    if not konfig.get("token"):
        raise PenghubungError("Penghubung belum dipasangkan. Jalankan: python -m penghubung pasang --server https://...")
    if not konfig.get("kamera") and not konfig.get("sensor") and muat_ulang is None:
        raise PenghubungError("Belum ada kamera atau sensor. Tambahkan dengan: python -m penghubung tambah ... atau sensor tambah ...")

    def buka_semua(k: dict):
        return ({c["id"]: buka_sumber(c["url"]) for c in k.get("kamera", [])}, {x["id"]: buka_sensor(x) for x in k.get("sensor", [])})

    def tutup_semua(a, b) -> None:
        for s in [*a.values(), *b.values()]:
            try:
                s.tutup()
            except Exception:
                pass

    sumber, sensors = buka_semua(konfig)
    gagal = 0
    try:
        while not henti.is_set():
            try:
                await _sesi(konfig, sumber, henti, log, buka_audio, sensors, pantau=muat_ulang)
                gagal = 0
            except Berhenti as exc:
                try:
                    from . import jembatan
                    jembatan.tulis_masalah(str(exc))                                    # jendela Penyambung menampilkan sebabnya
                except Exception:                                                       # noqa: BLE001
                    pass
                raise
            except MuatUlang:
                tutup_semua(sumber, sensors)
                konfig = {**konfig, **{k: v for k, v in muat_ulang().items() if k in ("kamera", "sensor")}}
                sumber, sensors = buka_semua(konfig)
                log("Daftar kamera diubah dari halaman web; menyambung ulang.")
                gagal = 0
                continue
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
        tutup_semua(sumber, sensors)

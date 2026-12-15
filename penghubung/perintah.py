"""Perintah dari halaman web guru yang dijalankan di komputer penghubung (jaringan sekolah): pindai kamera, tes, tambah, hapus.

Server cloud tidak bisa melihat jaringan sekolah, jadi pekerjaan yang butuh jaringan itu dikerjakan di sini. Alurnya:
halaman guru -> server (hanya admin sekolah) -> sambungan WebSocket penghubung -> fungsi di bawah -> jawaban kembali lewat jalan yang sama.

Kata sandi kamera yang diketik di halaman hanya lewat sebagai kolom `sandi` pada perintah, dipakai di memori untuk membentuk alamat, lalu
disimpan di konfigurasi penghubung (izin 600) seperti perintah `tambah` di terminal. Jawaban TIDAK PERNAH memuat sandi atau alamat yang memuat sandi.
"""
from __future__ import annotations

import ipaddress
import select
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

from sahabat.kamera import Stream
from sahabat.merek import MEREK, alamat_merek, pasang_login, samarkan

from . import inti

MAKS_PANJANG = 300
AKSI = ("daftar", "cari", "uji", "tambah", "hapus", "daftar_sensor", "cari_sensor", "tambah_sensor", "hapus_sensor", "info_jaringan", "kalibrasi_sensor")
PORT_SENSOR = 5005                  # port UDP bawaan firmware RuView


PORT_RTSP = (554, 8554)
TUNGGU_PORT_S = 1.2                 # kamera WiFi bisa lambat menjawab; 0,5 detik terbukti terlalu pendek
KELOMPOK = 128                      # sambungan serentak per putaran (di bawah batas 256 berkas terbuka bawaan macOS)


def alamat_lokal() -> str | None:
    """Alamat IPv4 komputer ini di jaringan sekolah (tanpa mengirim paket apa pun keluar)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))            # alamat dokumentasi: hanya memilih antarmuka, tidak ada paket yang terkirim
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()


def _tersambung(hosts: list[str], port: int, tunggu: float = TUNGGU_PORT_S) -> list[str]:
    """Host yang menerima sambungan TCP di `port`: semua dicoba serentak (non-blocking), satu tenggat per kelompok."""
    ada = []
    for i in range(0, len(hosts), KELOMPOK):
        sock: dict[socket.socket, str] = {}
        for h in hosts[i:i + KELOMPOK]:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.setblocking(False)
            try:
                s.connect_ex((h, port))
            except OSError:
                s.close()
                continue
            sock[s] = h
        batas = time.monotonic() + tunggu
        belum = set(sock)
        while belum and time.monotonic() < batas:
            _, tulis, _ = select.select([], list(belum), [], max(0.0, batas - time.monotonic()))
            for s in tulis:
                belum.discard(s)
                if s.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR) == 0:
                    ada.append(sock[s])
        for s in sock:
            s.close()
    return ada


def _bicara_rtsp(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), TUNGGU_PORT_S * 2) as s:
            s.settimeout(TUNGGU_PORT_S * 2)
            s.sendall(f"OPTIONS rtsp://{host}:{port}/ RTSP/1.0\r\nCSeq: 1\r\n\r\n".encode("ascii"))
            return s.recv(16).startswith(b"RTSP/")            # benar-benar server RTSP, bukan sekadar port terbuka
    except OSError:
        return False


def pindai_rtsp(alamat: str | None = None, tersambung: Callable | None = None, bicara: Callable | None = None) -> list[str]:
    """Alamat di /24 jaringan ini yang berbicara RTSP (port 554 atau 8554): kandidat kamera atau DVR yang tidak mendukung ONVIF.
    Hanya jaringan pribadi (10.x, 172.16-31.x, 192.168.x); jaringan lain tidak dipindai. Penghubung memindai jaringannya sendiri."""
    alamat = alamat or alamat_lokal()
    try:
        ip = ipaddress.ip_address(alamat or "")
    except ValueError:
        return []
    if ip.version != 4 or not ip.is_private or ip.is_loopback or ip.is_link_local:
        return []
    kandidat = [str(h) for h in ipaddress.ip_network(f"{ip}/24", strict=False).hosts() if h != ip]
    tersambung, bicara = tersambung or _tersambung, bicara or _bicara_rtsp
    temuan: dict[str, int] = {}
    for port, tunggu in zip(PORT_RTSP, (2.0, TUNGGU_PORT_S)):          # putaran pertama lebih sabar: ARP kamera belum hangat
        for h in tersambung([h for h in kandidat if h not in temuan], port, tunggu):
            temuan[h] = port
    if not temuan:
        return []
    with ThreadPoolExecutor(min(16, len(temuan))) as pool:                 # hanya yang tersambung (sedikit) yang diperiksa protokolnya
        ok = list(pool.map(lambda hp: bicara(*hp), temuan.items()))
    return sorted((h for (h, _), b in zip(temuan.items(), ok) if b), key=lambda h: tuple(int(x) for x in h.split(".")))


def _ipv4(nilai) -> bool:
    try:
        return ipaddress.ip_address(str(nilai)).version == 4
    except ValueError:
        return False


def _teks(d: dict, kunci: str, maks: int = MAKS_PANJANG, wajib: bool = False) -> str:
    nilai = d.get(kunci, "")
    if nilai is None:
        nilai = ""
    if not isinstance(nilai, str) or len(nilai) > maks or any(ord(c) < 32 for c in nilai):
        raise inti.PenghubungError(f"Isian {kunci} tidak valid.")
    if wajib and not nilai.strip():
        raise inti.PenghubungError(f"Isian {kunci} wajib diisi.")
    return nilai


def _angka(d: dict, kunci: str, awal: int, rendah: int, tinggi: int) -> int:
    nilai = d.get(kunci, awal)
    if nilai in (None, ""):
        nilai = awal
    if isinstance(nilai, bool) or not isinstance(nilai, int) or not rendah <= nilai <= tinggi:
        raise inti.PenghubungError(f"{kunci} harus {rendah}-{tinggi}.")
    return nilai


def _alamat(d: dict, stream_onvif: Callable) -> list[tuple[str, str]]:
    """[(akhiran nama, alamat lengkap dengan login)] dari `cara`: merek | onvif | alamat. Beberapa channel NVR menghasilkan beberapa alamat."""
    cara, pengguna, sandi = d.get("cara"), _teks(d, "pengguna", 80), _teks(d, "sandi", 120)
    utama = d.get("substream") is False
    if cara == "alamat":
        url = _teks(d, "alamat", 500, wajib=True).strip()
        if "://" not in url:
            raise inti.PenghubungError("Alamat lengkap harus diawali rtsp:// atau http://.")
        sudah_login = "@" in url.split("://", 1)[1].split("/", 1)[0]
        return [("", url if sudah_login else pasang_login(url, pengguna, sandi))]
    if cara == "onvif":
        xaddr = _teks(d, "xaddr", 300, wajib=True)
        if not xaddr.lower().startswith(("http://", "https://")):
            raise inti.PenghubungError("Alamat ONVIF kamera tidak valid.")
        uri = stream_onvif(xaddr, pengguna, sandi, substream=not utama, channel=_angka(d, "channel", 1, 1, 64))
        return [("", pasang_login(uri, pengguna, sandi))]
    if cara == "merek":
        merek = d.get("merek")
        if merek not in MEREK:
            raise inti.PenghubungError("Merek kamera tidak dikenal.")
        host = _teks(d, "host", 120, wajib=True).strip()
        if any(c in host for c in "/@?# "):
            raise inti.PenghubungError("Alamat IP hanya berisi nama atau angka alamat, tanpa tanda khusus.")
        port = _angka(d, "port", MEREK[merek]["port"], 1, 65535)
        kanal = inti.rentang_channel(str(d.get("channel") or "1")) if MEREK[merek]["channel"] else [1]
        return [(f" {ch}" if len(kanal) > 1 else "", alamat_merek(merek, host, port, ch, not utama, pengguna, sandi)) for ch in kanal]
    raise inti.PenghubungError("Pilih cara: merek, onvif, atau alamat lengkap.")


class _Pemantau:
    """Pendengar sementara untuk PenerimaUdp saat belum ada sensor yang membuka port (hanya agar paket papan baru tercatat di PENEMUAN)."""
    galat = ""

    def tik(self) -> None:
        pass

    def masuk_datagram(self, data: bytes, asal: str) -> None:
        pass


def info_jaringan(alamat: str | None = None) -> dict:
    """Alamat komputer penghubung di jaringan sekolah dan alamat siaran /24-nya (untuk mengisi tujuan paket papan di halaman Pasang papan). Kosong bila bukan jaringan pribadi."""
    alamat = alamat or alamat_lokal()
    try:
        ip = ipaddress.ip_address(alamat or "")
    except ValueError:
        return {"ip": "", "siaran": ""}
    if ip.version != 4 or not ip.is_private or ip.is_loopback or ip.is_link_local:
        return {"ip": "", "siaran": ""}
    return {"ip": str(ip), "siaran": str(ipaddress.ip_network(f"{ip}/24", strict=False).broadcast_address)}


def sumber_sensor(cfg: dict) -> dict:
    """Penyaring papan dari entri konfigurasi sensor: {'node': int|None, 'ip': str|None} (None dua-duanya = papan mana pun)."""
    from .csi import node_udp, parse_udp
    try:
        return {"node": node_udp(cfg["port"]), "ip": parse_udp(cfg["port"])[2]}
    except (ValueError, KeyError):
        return {"node": None, "ip": None}


def cari_papan(sensor_terdaftar: list[dict], detik: float = 6.0, tidur: Callable = None, jam: Callable = None) -> list[dict]:
    """Papan RuView yang terdengar di jaringan penghubung selama `detik`: [{ip, node, paket, vitals, terdaftar, nama}].
    Memakai pembaca UDP bersama (aman walau sensor lain sedang memakai port 5005); bila belum ada, membukanya sebentar."""
    import time
    from .csi import PENEMUAN, PenerimaUdp
    tidur, jam = tidur or time.sleep, jam or time.monotonic
    pemantau = _Pemantau()
    PenerimaUdp.dapatkan(PORT_SENSOR).daftar(pemantau)
    try:
        sejak = jam()
        tidur(detik)
        ditemukan = PENEMUAN.daftar(sejak, jam())
    finally:
        PenerimaUdp.dapatkan(PORT_SENSOR).lepas(pemantau)
    hasil = []
    for p in ditemukan[:20]:
        cocok = next((c for c in sensor_terdaftar if (lambda s: (s["node"] is not None and s["node"] == p["node"]) or (s["ip"] and s["ip"] == p["ip"]))(sumber_sensor(c))), None)
        hasil.append({"ip": p["ip"], "node": p["node"], "paket": p["paket"], "vitals": p["vitals"], "terdaftar": cocok is not None,
                      "nama": cocok["nama"] if cocok else ""})
    return hasil


def kalibrasi_sensor(sensor, detik: int, tidur: Callable = None) -> dict | None:
    """Merekam dasar ruangan tenang selama `detik` pada sensor yang SEDANG berjalan, lalu memakainya. None bila data kurang (papan tidak mengirim)."""
    import time
    (tidur or time.sleep)(detik)
    return sensor.kalibrasi()


def jalankan_perintah(d: dict, *, cari: Callable | None = None, pindai: Callable | None = None, cari_sensor: Callable | None = None,
                      sensors: dict | None = None, tidur: Callable | None = None, stream_onvif: Callable | None = None, uji: Callable | None = None,
                      muat: Callable = inti.muat, simpan: Callable = inti.simpan) -> dict:
    """Satu perintah -> satu jawaban dict. Kesalahan yang boleh dilihat guru dikembalikan sebagai {"ok": False, "error": ...}."""
    try:
        aksi = d.get("aksi")
        if aksi not in AKSI:
            raise inti.PenghubungError("Perintah tidak dikenal.")
        if aksi == "daftar":
            return {"ok": True, "kamera": [{"id": k["id"], "nama": k["nama"], "audio": bool(k.get("audio")), "alamat": samarkan(k["url"])}
                                           for k in muat()["kamera"]]}
        if aksi == "info_jaringan":
            return {"ok": True, **info_jaringan()}
        if aksi == "daftar_sensor":
            return {"ok": True, "sensor": [{"id": c["id"], "nama": c["nama"], "dikalibrasi": bool(c.get("dasar")), **sumber_sensor(c)} for c in muat().get("sensor", [])]}
        if aksi == "kalibrasi_sensor":
            nomor, detik = _angka(d, "id", -1, 0, 3), _angka(d, "detik", 30, 10, 120)
            sensor = (sensors or {}).get(nomor)
            if sensor is None:
                raise inti.PenghubungError("Sensor itu belum berjalan di penghubung. Tunggu beberapa detik setelah menambahkannya, atau periksa penghubung.")
            if sensor.status()["tingkat"] == "tanpa_data":
                raise inti.PenghubungError("Papan belum mengirim data (chip masih 'tanpa data'). Periksa papan menyala dan tersambung WiFi, lalu ulangi.")
            sensor.kosongkan_turbulensi()
            dasar = kalibrasi_sensor(sensor, detik, tidur)
            if dasar is None:
                raise inti.PenghubungError("Data terlalu sedikit untuk kalibrasi. Pastikan papan mengirim data selama perekaman, lalu ulangi.")
            data = muat()
            for c in data.get("sensor", []):
                if c["id"] == nomor:
                    c["dasar"] = dasar                                # tersimpan: berlaku lagi saat penghubung dinyalakan ulang
            simpan(data)
            return {"ok": True, "dasar": {"median": round(dasar["median"], 4), "sebaran": round(dasar["sebaran"], 4), "n": dasar["n"]}}
        if aksi == "cari_sensor":
            return {"ok": True, "papan": (cari_sensor or cari_papan)(muat().get("sensor", []))}
        if aksi == "tambah_sensor":
            from .csi import BAUD_BAWAAN
            node = _angka(d, "node", -1, 0, 255)
            if node < 0:
                raise inti.PenghubungError("Isi node ID papan (0-255).")
            data = muat()
            if any(sumber_sensor(c)["node"] == node for c in data.get("sensor", [])):
                raise inti.PenghubungError(f"Papan dengan node ID {node} sudah terdaftar.")
            nomor = inti.tambah_sensor(data, _teks(d, "nama", 40, wajib=True), f"udp:{PORT_SENSOR}#{node}", BAUD_BAWAAN)
            simpan(data)
            return {"ok": True, "id": nomor, "muat_ulang": True}
        if aksi == "hapus_sensor":
            data = muat()
            if not inti.hapus_sensor(data, _angka(d, "id", -1, 0, 3)):
                raise inti.PenghubungError("Sensor itu tidak ada.")
            simpan(data)
            return {"ok": True, "muat_ulang": True}
        if aksi == "hapus":
            data = muat()
            if not inti.hapus_kamera(data, _angka(d, "id", -1, 0, inti.MAKS_ID)):
                raise inti.PenghubungError("Kamera itu tidak ada.")
            simpan(data)
            return {"ok": True, "muat_ulang": True}
        if aksi == "cari":
            if cari is None:
                from sahabat.onvif import discover as cari
            hasil = [{"host": str(x.get("host", ""))[:80], "nama": str(x.get("nama", "") or "")[:80], "xaddr": str(x.get("xaddr", ""))[:300]}
                     for x in cari(3.0) if _ipv4(x.get("host"))]                     # komputer Windows (WSD) menjawab pencarian yang sama: bukan kamera
            ada = {x["host"] for x in hasil}
            # kamera/DVR tanpa ONVIF tetap ketemu lewat port RTSP-nya; tanpa xaddr, guru memilih merek
            hasil += [{"host": h, "nama": "", "xaddr": "", "rtsp": True} for h in (pindai or pindai_rtsp)() if h not in ada]
            return {"ok": True, "ditemukan": hasil[:60]}
        if stream_onvif is None:
            from sahabat.onvif import stream_uri as stream_onvif
        if uji is None:
            from sahabat.cctv_uji import uji_sambungan as uji
        alamat = _alamat(d, stream_onvif)
        nama = inti._nama_sah(d.get("nama")) if aksi == "tambah" else ""
        hasil = uji(Stream(alamat[0][1], None)) if d.get("uji", True) else None
        if hasil is not None and not hasil["ok"]:
            return {"ok": False, "error": samarkan(hasil["pesan"]), "tersimpan": False}
        jawab = {"ok": True, "pesan": samarkan(hasil["pesan"]) if hasil else "", "cuplikan": hasil.get("cuplikan", "") if hasil else ""}
        if aksi == "uji":
            return jawab
        data = muat()
        nomor = [inti.tambah_kamera(data, nama + akhir, url, audio=bool(d.get("audio"))) for akhir, url in alamat]
        simpan(data)
        return {**jawab, "id": nomor, "muat_ulang": True, "tersimpan": True}
    except inti.PenghubungError as exc:
        return {"ok": False, "error": samarkan(str(exc))}
    except Exception as exc:                                # OnvifError membawa pesan ramah; sisanya diringkas tanpa isi
        pesan = str(exc) if exc.__class__.__name__ == "OnvifError" else f"Gagal ({exc.__class__.__name__})."
        return {"ok": False, "error": samarkan(pesan)}

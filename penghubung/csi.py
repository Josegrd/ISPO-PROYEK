"""Sensor WiFi: ESP32 dengan firmware esp-csi (contoh `csi_recv_router`) -> kabel USB -> ringkasan gerak per detik.

Dua sumber data:
  A. serial, firmware esp-csi (`csi_recv_router`): baris `CSI_DATA` (25 kolom CSV; kolom terakhir berisi larik angka CSI dalam tanda kutip);
  B. UDP, firmware RuView `esp32-csi-node` (ADR-018) yang mengirim CSI lewat WiFi ke alamat komputer ini (`--port udp:5005@IP-papan`).
     Bentuk paketnya diamati langsung dari papan sungguhan (v0.8.16): penanda 0xC5110001 (u32 LE), node_id u8, antena u8, subcarrier u16,
     frekuensi MHz u32, urutan u32, RSSI i8, noise i8, 2 byte cadangan, lalu pasangan I/Q int8 (404 byte = 20 + 192 subcarrier x 2).
Dari tiap paket diambil
AMPLITUDO per subcarrier (akar jumlah kuadrat pasangan imajiner/real, jadi urutan pasangan tidak berpengaruh). Per jendela 1 detik dihitung
"turbulensi": seberapa besar amplitudo bergoyang antar paket, setelah tiap paket dinormalkan terhadap rata-ratanya sendiri (kebal terhadap
perubahan penguatan penerima). Turbulensi dibandingkan dengan dasar yang direkam saat ruangan tenang (median dan MAD), menjadi skor z, lalu
status: belum_kalibrasi | tenang | ada_gerak | tanpa_data, dengan histeresis supaya tidak berkedip.

Yang dikirim ke server hanya ringkasan itu (status, skor, jumlah paket, RSSI), bukan data CSI mentah.

Batas jujur: ini mendeteksi GERAK di sekitar jalur sinyal, bukan orang diam dan bukan jatuh. Ambang awal (Z_MASUK, Z_KELUAR) adalah tebakan:
ukur dengan `python -m penghubung sensor uji` di ruangan yang sebenarnya sebelum dipercaya.
"""
from __future__ import annotations

import csv
import glob
import ipaddress
import json
import math
import os
import socket
import struct
import threading
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

KOLOM_CSI = 25
IDX_RSSI, IDX_LEN, IDX_DATA = 3, 22, 24          # urutan kolom dari header csi_recv_router
MAKS_PANJANG = 1024                               # jumlah byte data CSI paling banyak yang diterima per paket
JENDELA_S = 1.0
MIN_PAKET = 5                                     # paket paling sedikit dalam satu jendela agar nilainya dipercaya
TANPA_DATA_S = 3.0
MIN_KALIBRASI = 10                                # jendela tenang paling sedikit untuk membuat dasar
Z_MASUK, Z_KELUAR = 4.0, 2.0
MASUK_BERUNTUN, KELUAR_BERUNTUN = 2, 3
BAUD_BAWAAN = 921600                              # tidak disebut dokumentasi esp-csi; ubah dengan --baud bila keluarannya acak-acakan
STATUS = ("belum_kalibrasi", "tenang", "ada_gerak", "tanpa_data")
PANCING_HZ = 50                                   # paket kecil per detik ke tiap papan RuView (0 = mati; ubah dengan SAHABAT_PANCING_HZ)
PANCING_BASI_S = 10.0                             # papan yang tidak terdengar selama ini berhenti dipancing
PANCING_MAKS = 8                                  # papan paling banyak yang dipancing sekaligus
PANCING_PORT = 5006                               # tujuan pancingan di papan; papan tidak perlu mendengarkan port ini


@dataclass(frozen=True)
class Paket:
    t: float
    rssi: int
    amp: np.ndarray


def parse_csi(baris: str, t: float) -> Paket | None:
    """Satu baris serial -> Paket, atau None bila bukan baris CSI yang utuh dan masuk akal."""
    if not baris.startswith("CSI_DATA"):
        return None
    try:
        kol = next(csv.reader([baris]))
        if len(kol) != KOLOM_CSI:
            return None
        n, rssi = int(kol[IDX_LEN]), int(kol[IDX_RSSI])
        isi = json.loads(kol[IDX_DATA])
        if not isinstance(isi, list) or len(isi) != n or n < 8 or n % 2 or n > MAKS_PANJANG:
            return None
        pasang = np.asarray(isi, dtype=np.float32).reshape(-1, 2)
    except (csv.Error, StopIteration, ValueError, TypeError, OverflowError):
        return None
    if not np.all(np.isfinite(pasang)):
        return None
    return Paket(t, rssi, np.hypot(pasang[:, 0], pasang[:, 1]))


MAGIC_ADR018 = 0xC5110001
HEADER_ADR018 = 20


def node_udp(spek: str) -> int | None:
    """Node ID dari 'udp:5005#3' (0-255), atau None bila tidak ada. ValueError bila bukan angka dalam rentang."""
    _, pagar, node = spek.partition("#")
    if not pagar:
        return None
    if not node.isdigit() or not 0 <= int(node) <= 255:
        raise ValueError("node ID harus 0 sampai 255")
    return int(node)


def node_datagram(data: bytes) -> int | None:
    """Node ID di dalam datagram RuView (bingkai CSI atau vitals; byte ke-5), atau None bila bukan salah satunya."""
    if len(data) >= 5 and struct.unpack_from("<I", data, 0)[0] in (MAGIC_ADR018, 0xC5110002):
        return data[4]
    return None
MAGIC_VITALS = 0xC5110002              # paket "vitals" 32 byte hasil olahan DI DALAM papan (firmware RuView, edge_processing.h)
PANJANG_VITALS = 32
RV_BASI_S = 5.0                        # tanpa paket vitals lebih lama dari ini: deteksi RuView dianggap tidak ada


def parse_vitals(data: bytes) -> dict | None:
    """Paket vitals firmware RuView -> kehadiran, jatuh, gerak, jumlah orang, napas, detak, energi gerak. None bila bukan paket ini, tidak utuh,
    atau berisi angka tak masuk akal. Tata letak (little-endian): magic u32, node u8, flags u8 (bit0 hadir, bit1 jatuh, bit2 gerak), napas u16
    (BPM x100), detak u32 (BPM x10000), rssi i8, orang u8, cadangan 2, energi f32, skor kehadiran f32, waktu-boot-ms u32, cadangan u32.
    Ini ESTIMASI firmware dan belum divalidasi di proyek ini: napas dan detak dari WiFi bukan data medis."""
    if len(data) != PANJANG_VITALS or struct.unpack_from("<I", data, 0)[0] != MAGIC_VITALS:
        return None
    node, bendera, napas, detak, rssi, orang = struct.unpack_from("<BBHIbB", data, 4)
    energi, skor, _waktu = struct.unpack_from("<ffI", data, 16)
    if not (np.isfinite(energi) and np.isfinite(skor)) or orang > 20:
        return None
    return {"node": int(node), "hadir": bool(bendera & 1), "jatuh": bool(bendera & 2), "gerak": bool(bendera & 4),
            "orang": int(orang), "napas": round(napas / 100.0, 1), "detak": round(detak / 10000.0, 1), "rssi": int(rssi),
            "energi": round(float(energi), 2), "skor_hadir": round(float(skor), 2)}


def parse_adr018(data: bytes, t: float) -> Paket | None:
    """Datagram UDP firmware RuView (bingkai CSI) -> Paket; None untuk jenis paket lain atau yang tidak utuh."""
    if len(data) < HEADER_ADR018 + 8 or struct.unpack_from("<I", data, 0)[0] != MAGIC_ADR018:
        return None
    _node, antena, n_sub, _freq, _seq, rssi, _noise = struct.unpack_from("<BBHIIbb", data, 4)
    isi = len(data) - HEADER_ADR018
    if antena < 1 or n_sub < 4 or isi != antena * n_sub * 2 or isi > MAKS_PANJANG * 2:
        return None
    iq = np.frombuffer(data, dtype=np.int8, offset=HEADER_ADR018).astype(np.float32).reshape(-1, 2)
    return Paket(t, int(rssi), np.hypot(iq[:, 0], iq[:, 1]))


def parse_udp(spek: str) -> tuple[str, int, str | None]:
    """'udp:5005', 'udp:5005@192.168.100.40', atau 'udp:5005#1' (node ID 1, dari alamat mana pun) -> (alamat dengar, port, alamat papan atau None).
    Node ID dibaca terpisah oleh `node_udp`. Mendaftarkan papan lewat node ID tahan terhadap pergantian alamat IP (DHCP)."""
    if not spek.startswith("udp:"):
        raise ValueError("bukan sumber UDP")
    node_udp(spek)                                                    # memvalidasi bagian #node
    port_s, _, dari = spek[4:].split("#", 1)[0].partition("@")
    port = int(port_s)
    if not 1024 <= port <= 65535:
        raise ValueError("port UDP harus 1024 sampai 65535")
    if dari:
        ipaddress.ip_address(dari)
    return "0.0.0.0", port, dari or None


def turbulensi(paket: list[Paket]) -> float | None:
    """Rata-rata (atas subcarrier) koefisien variasi amplitudo antar paket. None bila datanya terlalu sedikit."""
    if len(paket) < MIN_PAKET:
        return None
    panjang = Counter(len(p.amp) for p in paket).most_common(1)[0][0]
    ukuran = [p.amp for p in paket if len(p.amp) == panjang]
    if len(ukuran) < MIN_PAKET:
        return None
    a = np.stack(ukuran)
    aktif = a.mean(axis=0) > 0.5                                      # subcarrier berisi nol (pengaman/DC) dibuang
    if int(aktif.sum()) < 4:
        return None
    a = a[:, aktif]
    a = a / np.maximum(a.mean(axis=1, keepdims=True), 1e-6)            # normalisasi per paket
    cv = a.std(axis=0) / np.maximum(a.mean(axis=0), 1e-6)
    return float(cv.mean())


def buat_dasar(nilai: list[float]) -> dict | None:
    """Dasar dari turbulensi saat ruangan tenang: median dan sebaran kokoh (MAD). None bila datanya kurang."""
    nilai = [v for v in nilai if v is not None and math.isfinite(v)]
    if len(nilai) < MIN_KALIBRASI:
        return None
    a = np.asarray(nilai, dtype=float)
    median = float(np.median(a))
    sebaran = float(1.4826 * np.median(np.abs(a - median)))
    return {"median": median, "sebaran": max(sebaran, 0.1 * abs(median), 1e-4), "n": len(nilai)}


class Penilai:
    """Skor z terhadap dasar, dan status dengan histeresis (masuk butuh beruntun, keluar butuh beruntun)."""

    def __init__(self, dasar: dict | None = None) -> None:
        self.dasar = dasar
        self.status = "belum_kalibrasi" if dasar is None else "tenang"
        self._masuk = self._keluar = 0

    def skor(self, turb: float) -> float:
        return (turb - self.dasar["median"]) / self.dasar["sebaran"]

    def langkah(self, turb: float | None) -> tuple[str, float]:
        if self.dasar is None:
            return "belum_kalibrasi", 0.0
        if turb is None:
            return self.status, 0.0
        z = self.skor(turb)
        if self.status == "tenang":
            self._masuk = self._masuk + 1 if z >= Z_MASUK else 0
            if self._masuk >= MASUK_BERUNTUN:
                self.status, self._masuk, self._keluar = "ada_gerak", 0, 0
        else:
            self._keluar = self._keluar + 1 if z < Z_KELUAR else 0
            if self._keluar >= KELUAR_BERUNTUN:
                self.status, self._masuk, self._keluar = "tenang", 0, 0
        return self.status, z


class Penemuan:
    """Papan RuView yang terdengar di jaringan (alamat + node ID), dari SEMUA datagram yang masuk ke pembaca UDP, terdaftar atau belum."""

    def __init__(self) -> None:
        self._kunci = threading.Lock()
        self._papan: dict[tuple[str, int], dict] = {}

    def lihat(self, ip: str, data: bytes, t: float) -> None:
        node = node_datagram(data)
        if node is None:
            return
        with self._kunci:
            p = self._papan.setdefault((ip, node), {"ip": ip, "node": node, "paket": 0, "pertama": t, "terakhir": t, "vitals": False})
            p["paket"] += 1
            p["terakhir"] = t
            p["vitals"] = p["vitals"] or struct.unpack_from("<I", data, 0)[0] == 0xC5110002

    def daftar(self, sejak: float, sekarang: float) -> list[dict]:
        """Papan yang terdengar sejak waktu `sejak` (cap waktu monotonic), terbaru dahulu."""
        with self._kunci:
            ada = [dict(p) for p in self._papan.values() if p["terakhir"] >= sejak]
        return sorted(ada, key=lambda p: (-p["paket"], p["ip"]))

    def kosongkan(self) -> None:
        with self._kunci:
            self._papan.clear()


PENEMUAN = Penemuan()


def _hz_pancing() -> int:
    try:
        return max(0, min(100, int(os.environ.get("SAHABAT_PANCING_HZ", PANCING_HZ))))
    except ValueError:
        return PANCING_HZ


class Pancingan:
    """Mengirim paket UDP kecil ke tiap papan RuView yang terdengar, supaya papan punya lalu lintas WiFi untuk diukur.

    Papan hanya bisa mengukur CSI dari bingkai WiFi yang sampai kepadanya. Di jaringan yang sepi (diukur di WiFi kost, 18 Des 2026) papan hanya
    memberi ~0,6 bingkai CSI per detik, terlalu jarang untuk kalibrasi; dengan 20 paket/detik dari komputer menjadi ~8/detik, dengan 50 menjadi ~23/detik.
    Yang dipancing hanya alamat IPv4 lokal (jaringan pribadi) yang mengirim paket RuView, paling banyak PANCING_MAKS papan, dan berhenti bila papan
    tidak terdengar lagi. Galat kirim (mis. papan membalas "port tertutup") diabaikan dan tidak mengganggu penerimaan."""

    def __init__(self, hz: int | None = None, clock=time.monotonic, kirim: Callable[[str], None] | None = None) -> None:
        self.hz = _hz_pancing() if hz is None else hz
        self._clock = clock
        self._kirim_fn = kirim
        self._sock: socket.socket | None = None
        self._tujuan: dict[str, float] = {}
        self._kunci = threading.Lock()
        self._henti = threading.Event()
        self._thread: threading.Thread | None = None
        self.dilihat = 0
        self.terkirim = 0

    def lihat(self, ip: str, data: bytes, t: float) -> None:
        if node_datagram(data) is None:
            return
        self.dilihat += 1
        try:
            alamat = ipaddress.ip_address(ip)
        except ValueError:
            return
        if alamat.version != 4 or not alamat.is_private or alamat.is_loopback or alamat.is_link_local:
            return
        with self._kunci:
            if ip not in self._tujuan:
                self._buang_basi(t)
                if len(self._tujuan) >= PANCING_MAKS:
                    return
            self._tujuan[ip] = t

    def _buang_basi(self, sekarang: float) -> None:
        for ip in [ip for ip, t in self._tujuan.items() if sekarang - t > PANCING_BASI_S]:
            del self._tujuan[ip]

    def tujuan(self, sekarang: float) -> list[str]:
        with self._kunci:
            self._buang_basi(sekarang)
            return sorted(self._tujuan)

    def _kirim(self, ip: str) -> None:
        if self._kirim_fn is not None:
            self._kirim_fn(ip)
            return
        if self._sock is None:
            self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)    # soket sendiri: balasan "port tertutup" tidak mengganggu soket penerima
        self._sock.sendto(b"\x00", (ip, PANCING_PORT))

    def tembak(self, sekarang: float) -> int:
        """Satu paket ke tiap papan; mengembalikan jumlah yang berhasil dikirim."""
        n = 0
        for ip in self.tujuan(sekarang):
            try:
                self._kirim(ip)
                n += 1
            except OSError:
                pass
        self.terkirim += n
        return n

    def berjalan(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def mulai(self) -> None:
        if self.hz <= 0 or self.berjalan():
            return
        self._henti.clear()
        self._thread = threading.Thread(target=self._jalan, name="pancingan-csi", daemon=True)
        self._thread.start()

    def _jalan(self) -> None:
        jeda = 1.0 / self.hz
        berikut = self._clock()
        while not self._henti.is_set():
            self.tembak(self._clock())
            berikut += jeda
            tunggu = berikut - self._clock()
            if tunggu < -1.0:                                                  # tertinggal jauh (komputer tidur): jangan mengejar dengan semburan
                berikut, tunggu = self._clock(), 0.0
            if tunggu > 0:
                self._henti.wait(tunggu)

    def henti(self) -> None:
        self._henti.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        if self._sock is not None:
            self._sock.close()
            self._sock = None


class PenerimaUdp:
    """Satu pembaca UDP per port yang dipakai bersama semua Sensor di port itu (beberapa papan, atau papan baru yang belum didaftarkan).

    Sebelumnya tiap Sensor membuka soketnya sendiri di port yang sama dan saling merebut paket. Kini datagram dibagikan ke tiap Sensor, yang menyaringnya
    sendiri (alamat atau node ID), dan semua datagram RuView dicatat di PENEMUAN supaya papan yang belum terdaftar bisa ditawarkan di halaman admin."""
    _semua: dict[int, "PenerimaUdp"] = {}
    _kunci_kelas = threading.Lock()

    @classmethod
    def dapatkan(cls, port: int) -> "PenerimaUdp":
        with cls._kunci_kelas:
            p = cls._semua.get(port)
            if p is None:
                p = cls._semua[port] = cls(port)
            return p

    def __init__(self, port: int, clock=time.monotonic) -> None:
        self.port, self._clock = port, clock
        self._sensors: list = []
        self._kunci = threading.Lock()
        self._henti = threading.Event()
        self._thread: threading.Thread | None = None
        self.galat = ""
        self.pancingan = Pancingan(clock=clock)

    def daftar(self, sensor) -> None:
        with self._kunci:
            self._sensors.append(sensor)
            if self._thread is None:
                self._henti.clear()
                self._thread = threading.Thread(target=self._jalan, name=f"udp-{self.port}", daemon=True)
                self._thread.start()
                self.pancingan.mulai()

    def lepas(self, sensor) -> None:
        with self._kunci:
            if sensor in self._sensors:
                self._sensors.remove(sensor)
            kosong = not self._sensors
            thread = self._thread if kosong else None
            if kosong:
                self._henti.set()
                self._thread = None
        if kosong:
            with self._kunci_kelas:
                if self._semua.get(self.port) is self:
                    del self._semua[self.port]
            if thread is not None:
                thread.join(timeout=3.0)
            self.pancingan.henti()

    def _sensors_sekarang(self) -> list:
        with self._kunci:
            return list(self._sensors)

    def _atur_galat(self, pesan: str) -> None:
        self.galat = pesan
        for s in self._sensors_sekarang():
            s.galat = pesan

    def _jalan(self) -> None:
        while not self._henti.is_set():
            try:
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.bind(("0.0.0.0", self.port))
                sock.settimeout(1.0)
                self._atur_galat("")
            except OSError as exc:
                self._atur_galat(f"UDP {self.port} tidak bisa dipakai: {_pesan(exc)}")
                self._henti.wait(3.0)
                continue
            try:
                while not self._henti.is_set():
                    try:
                        data, asal = sock.recvfrom(2048)
                    except socket.timeout:
                        for s in self._sensors_sekarang():
                            s.tik()
                        continue
                    t = self._clock()
                    PENEMUAN.lihat(asal[0], data, t)
                    self.pancingan.lihat(asal[0], data, t)
                    for s in self._sensors_sekarang():
                        s.masuk_datagram(data, asal[0])
            except OSError as exc:
                self._atur_galat(_pesan(exc))
            finally:
                sock.close()
            self._henti.wait(3.0)


class Sensor:
    """Satu papan ESP32. `masuk_baris` dan `tik` bisa dipanggil langsung (tes); `mulai` menjalankan pembaca serial di thread sendiri."""

    def __init__(self, nama: str, port: str = "", baud: int = BAUD_BAWAAN, dasar: dict | None = None,
                 buka: Callable | None = None, clock: Callable[[], float] = time.monotonic, rekam: Path | None = None) -> None:
        self.nama, self.port, self.baud = nama, port, int(baud)
        self._buka = buka or buka_serial
        self._clock = clock
        self.penilai = Penilai(dasar)
        self._buf: list[Paket] = []
        self._mulai_jendela: float | None = None
        self._terakhir_paket = -1e9
        self._ringkas = {"tingkat": "belum_kalibrasi" if dasar is None else "tenang", "skor": 0.0, "paket": 0, "rssi": 0}
        self._riwayat_turb: list[float] = []                # turbulensi tiap jendela (untuk kalibrasi dan uji)
        self.label = ""                                    # penanda untuk berkas rekaman (mis. "diam" / "jalan")
        self._mentah: list | None = None                    # (waktu, label, amplitudo) bila perekaman mentah dinyalakan (uji --mentah)
        self._rekam = Path(rekam) if rekam else None
        self.galat = ""
        self.paket_total = self.baris_tak_dikenal = self.paket_lain = self.paket_asing = 0
        self._rv: dict | None = None                       # vitals terbaru dari papan (jalur UDP firmware RuView saja)
        self._rv_t = -1e9
        self._riwayat_rv: list[dict] = []                  # semua vitals sejak dikosongkan (untuk uji jalan-lawan-diam)
        self._pendengar: list = []                         # fungsi(bytes) yang menerima salinan tiap datagram UDP mentah (server RuView, relay ke cloud)
        self._penerima: "PenerimaUdp | None" = None
        self._dari: str | None = None                      # penyaring alamat papan (udp:PORT@IP)
        self._node: int | None = None                      # penyaring node ID (udp:PORT#N)
        self._kunci = threading.Lock()
        self._henti = threading.Event()
        self._thread: threading.Thread | None = None

    # ---- pemrosesan ----
    def masuk_baris(self, baris: str, t: float | None = None) -> None:
        t = self._clock() if t is None else t
        p = parse_csi(baris, t)
        if p is None:
            if baris.strip():
                self.baris_tak_dikenal += 1
            self.tik(t)
            return
        self._terima(p, t)

    def nyalakan_mentah(self) -> None:
        with self._kunci:
            self._mentah = []

    def simpan_mentah(self, path: Path) -> int:
        """Menyimpan amplitudo mentah berlabel ke .npz (hanya angka amplitudo, waktu, dan label; tanpa identitas). Mengembalikan jumlah paket."""
        with self._kunci:
            data = list(self._mentah or [])
        if not data:
            return 0
        panjang = Counter(len(a) for _, _, a in data).most_common(1)[0][0]
        data = [d for d in data if len(d[2]) == panjang]
        np.savez_compressed(path, waktu=np.array([d[0] for d in data]), label=np.array([d[1] for d in data]),
                            amp=np.stack([d[2] for d in data]).astype(np.float32))
        return len(data)

    def _terima(self, p: Paket, t: float) -> None:
        with self._kunci:
            if self._mentah is not None:
                self._mentah.append((t, self.label, p.amp))
            self.paket_total += 1
            self._terakhir_paket = t
            if self._mulai_jendela is None:
                self._mulai_jendela = t
            self._buf.append(p)
        self.tik(t)

    def tik(self, t: float | None = None) -> None:
        """Menutup jendela 1 detik yang sudah penuh (dipanggil tiap baris dan tiap batas waktu baca)."""
        t = self._clock() if t is None else t
        with self._kunci:
            if self._mulai_jendela is None or t - self._mulai_jendela < JENDELA_S:
                return
            paket, self._buf, self._mulai_jendela = self._buf, [], t
        turb = turbulensi(paket)
        with self._kunci:
            if turb is not None:
                self._riwayat_turb.append(turb)
                del self._riwayat_turb[:-3600]
            tingkat, z = self.penilai.langkah(turb)
            rssi = int(np.median([p.rssi for p in paket])) if paket else 0
            self._ringkas = {"tingkat": tingkat, "skor": round(float(z), 2), "paket": len(paket), "rssi": rssi}
        self._catat(turb, z, tingkat, len(paket), rssi)

    def _catat(self, turb, z, tingkat, n, rssi) -> None:
        if self._rekam is None:
            return
        try:
            baru = not self._rekam.exists()
            with open(self._rekam, "a", encoding="utf-8") as f:
                if baru:
                    f.write("waktu,turbulensi,skor,tingkat,paket,rssi,label\n")
                f.write(f"{time.time():.1f},{'' if turb is None else round(turb, 5)},{round(z, 2)},{tingkat},{n},{rssi},{self.label}\n")
        except OSError:
            self._rekam = None                              # penyimpanan gagal: berhenti merekam, sensor tetap jalan

    def status(self) -> dict:
        """Ringkasan terbaru; 'tanpa_data' bila paket berhenti datang."""
        with self._kunci:
            r = dict(self._ringkas)
            lama = self._clock() - self._terakhir_paket
            r["rv"] = dict(self._rv) if self._rv is not None and self._clock() - self._rv_t <= RV_BASI_S else None
        if lama > TANPA_DATA_S:
            r["tingkat"], r["paket"] = "tanpa_data", 0
        return r

    def kalibrasi(self, nilai: list[float] | None = None) -> dict | None:
        """Membuat dasar dari turbulensi yang dikumpulkan sejauh ini (atau dari `nilai`), lalu memakainya."""
        with self._kunci:
            dasar = buat_dasar(self._riwayat_turb if nilai is None else nilai)
            if dasar is not None:
                self.penilai = Penilai(dasar)
                self._ringkas = {**self._ringkas, "tingkat": "tenang", "skor": 0.0}
        return dasar

    def ambil_turbulensi(self) -> list[float]:
        with self._kunci:
            return list(self._riwayat_turb)

    def ambil_rv(self) -> list[dict]:
        with self._kunci:
            return list(self._riwayat_rv)

    def kosongkan_rv(self) -> None:
        with self._kunci:
            self._riwayat_rv.clear()

    def kosongkan_turbulensi(self) -> None:
        with self._kunci:
            self._riwayat_turb.clear()

    # ---- pembaca serial ----
    def mulai(self) -> None:
        if self._thread is not None or self._penerima is not None:
            return
        self._henti.clear()
        if self.port.startswith("udp:"):
            try:
                _, port, self._dari = parse_udp(self.port)
                self._node = node_udp(self.port)
            except ValueError as exc:
                self.galat = f"Sumber UDP tidak valid: {exc}"
                return
            self._penerima = PenerimaUdp.dapatkan(port)        # satu pembaca per port, dipakai bersama semua papan di port itu
            self._penerima.daftar(self)
            return
        self._thread = threading.Thread(target=self._baca, name=f"sensor-{self.nama}", daemon=True)
        self._thread.start()

    def tutup(self) -> None:
        self._henti.set()
        if self._penerima is not None:
            self._penerima.lepas(self)
            self._penerima = None
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None

    def tambah_pendengar(self, fn) -> None:
        """Satu pembaca papan, banyak tujuan: `fn(datagram)` dipanggil untuk tiap datagram dari papan (di thread pembaca; harus cepat dan tidak melempar)."""
        self._pendengar.append(fn)

    def hapus_pendengar(self, fn) -> None:
        if fn in self._pendengar:
            self._pendengar.remove(fn)

    def terima_datagram(self, data: bytes) -> None:
        """Satu datagram UDP dari papan RuView: bingkai CSI (dinilai oleh perhitungan kita), paket vitals (deteksi bawaan papan), atau jenis lain (dihitung)."""
        for fn in tuple(self._pendengar):
            try:
                fn(data)
            except Exception:                              # satu tujuan yang rusak tidak boleh mengganggu pembacaan papan
                pass
        p = parse_adr018(data, self._clock())
        if p is not None:
            self._terima(p, p.t)
            return
        v = parse_vitals(data)
        if v is not None:
            with self._kunci:
                self._rv, self._rv_t = v, self._clock()
                self._riwayat_rv.append(v)
                if len(self._riwayat_rv) > 7200:
                    del self._riwayat_rv[:3600]
            return
        self.paket_lain += 1
        self.tik()

    def masuk_datagram(self, data: bytes, asal: str) -> None:
        """Datagram dari pembaca UDP bersama: lolos bila sesuai penyaring papan ini (alamat `@IP` dan/atau node ID `#N`), selain itu dihitung sebagai asing."""
        if self._dari and asal != self._dari:
            self.paket_asing += 1                              # bukan dari papan yang dimaksud: diabaikan
            return
        if self._node is not None and node_datagram(data) != self._node:
            self.paket_asing += 1                              # papan lain di jaringan yang sama (node ID berbeda)
            return
        self.terima_datagram(data)

    def _baca(self) -> None:
        while not self._henti.is_set():
            try:
                s = self._buka(self.port, self.baud)
                self.galat = ""
            except Exception as exc:
                self.galat = _pesan(exc)
                self._henti.wait(3.0)
                continue
            try:
                while not self._henti.is_set():
                    baris = s.readline()
                    self.masuk_baris(baris.decode("utf-8", "ignore").strip() if baris else "")
            except Exception as exc:                        # kabel dicabut atau port hilang: coba buka lagi
                self.galat = _pesan(exc)
            finally:
                try:
                    s.close()
                except Exception:
                    pass
            self._henti.wait(3.0)


def _pesan(exc: Exception) -> str:
    if isinstance(exc, ImportError):
        return "Paket pyserial belum terpasang. Jalankan: pip install pyserial"
    return f"{exc.__class__.__name__}: {str(exc)[:120]}"


def buka_serial(port: str, baud: int):
    import serial                                           # pyserial; dimuat saat dipakai saja
    s = serial.Serial()
    s.port, s.baudrate, s.timeout = port, baud, 1
    s.dtr = False                                           # DTR/RTS menyala saat port dibuka bisa mereset papan ESP32 atau
    s.rts = False                                           # memasukkannya ke mode bootloader (teramati pada papan S3 sungguhan)
    s.open()
    return s


def daftar_port() -> list[str]:
    """Port serial yang kelihatan di komputer ini (papan ESP32 biasanya /dev/cu.usbmodem*, /dev/cu.usbserial*, /dev/ttyUSB*, COM*)."""
    try:
        from serial.tools import list_ports
        return sorted(p.device for p in list_ports.comports())
    except Exception:
        return sorted(glob.glob("/dev/cu.usb*") + glob.glob("/dev/ttyUSB*") + glob.glob("/dev/ttyACM*"))


# ---------------------------------------------------------------------------------------------------- uji jalan-lawan-diam
def auc(positif: list[float], negatif: list[float]) -> float:
    """Peluang nilai acak 'positif' lebih besar dari nilai acak 'negatif' (0,5 = tidak membedakan)."""
    if not positif or not negatif:
        return float("nan")
    p, n = np.asarray(positif), np.asarray(negatif)
    return float(((p[:, None] > n[None, :]).sum() + 0.5 * (p[:, None] == n[None, :]).sum()) / (len(p) * len(n)))


def p_permutasi(a: list[float], b: list[float], ulang: int = 4000, seed: int = 0) -> float:
    """Uji permutasi dua sisi atas selisih rata-rata."""
    a, b = np.asarray(a), np.asarray(b)
    if len(a) < 3 or len(b) < 3:
        return float("nan")
    asli = abs(a.mean() - b.mean())
    gabung, rng, lebih = np.concatenate([a, b]), np.random.default_rng(seed), 0
    for _ in range(ulang):
        rng.shuffle(gabung)
        lebih += abs(gabung[:len(a)].mean() - gabung[len(a):].mean()) >= asli
    return float((lebih + 1) / (ulang + 1))


def nilai_uji(putaran: list[dict]) -> dict:
    """putaran: [{"diam": [turbulensi...], "jalan": [turbulensi...]}, ...]. Menghitung pemisahan tiap putaran dan keputusannya.
    Layak dicoba lebih lanjut HANYA bila di SEMUA putaran gerak lebih tinggi dari diam, AUC >= 0,85, dan p < 0,01."""
    hasil = []
    for r in putaran:
        d, j = r["diam"], r["jalan"]
        hasil.append({"n_diam": len(d), "n_jalan": len(j), "auc": auc(j, d), "p": p_permutasi(j, d),
                      "rata_diam": float(np.mean(d)) if d else float("nan"), "rata_jalan": float(np.mean(j)) if j else float("nan")})
    layak = bool(hasil) and all(h["n_diam"] >= 10 and h["n_jalan"] >= 10 and h["auc"] >= 0.85 and h["p"] < 0.01 and h["rata_jalan"] > h["rata_diam"]
                                for h in hasil)
    return {"putaran": hasil, "layak": layak}

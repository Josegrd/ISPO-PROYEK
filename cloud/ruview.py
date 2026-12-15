"""Relay paket papan ESP32 (firmware RuView) dari penghubung ke server RuView di cloud.

Papan ada di jaringan sekolah dan mengirim UDP ke komputer penghubung. Server cloud tidak boleh membuka port UDP ke internet (tidak
terautentikasi), jadi penghubung meneruskan salinan datagram lewat sambungan WebSocket-nya yang SUDAH terautentikasi; di sini datagram itu
diteruskan lagi lewat UDP ke kontainer RuView di jaringan Docker yang sama (tidak terbuka ke luar).

Server RuView tidak memisahkan sekolah (satu dasbor memuat semua node), jadi relay hanya aktif untuk sekolah yang disebut di
SAHABAT_RUVIEW_SEKOLAH (id, dipisah koma). Tanpa SAHABAT_RUVIEW_UDP atau tanpa daftar sekolah, relay mati.
"""
from __future__ import annotations

import socket
import time
from typing import Callable

MAKS_BYTE = 2048                    # paket CSI RuView ±400 byte; yang lebih besar bukan dari papan
MAKS_PER_DETIK = 400                # per penghubung; papan mengirim ±40 per detik per node, jadi ini batas atas yang lapang


class RelayRuView:
    def __init__(self, tujuan: str, sekolah: set[int], url: str = "", clock: Callable[[], float] = time.monotonic,
                 kirim: Callable[[bytes], None] | None = None) -> None:
        host, _, port = tujuan.rpartition(":")
        if not host or not port.isdigit() or not 1 <= int(port) <= 65535:
            raise ValueError("SAHABAT_RUVIEW_UDP harus berbentuk host:port.")
        self.sekolah, self.url, self._clock = set(sekolah), url, clock
        self._host, self._port = host, int(port)
        self._ip: tuple[float, str | None] = (-1e9, None)             # (waktu resolve, alamat IP): nama kontainer di-resolve sesekali, bukan tiap paket
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.setblocking(False)
        self._kirim = kirim or self._kirim_udp
        self._jendela: dict[int, tuple[float, int]] = {}         # penghubung -> (awal jendela 1 detik, jumlah paket)
        self.diteruskan = self.ditolak = 0

    @classmethod
    def dari_env(cls, env) -> "RelayRuView | None":
        tujuan, daftar = (env.get("SAHABAT_RUVIEW_UDP") or "").strip(), (env.get("SAHABAT_RUVIEW_SEKOLAH") or "").strip()
        sekolah = {int(x) for x in daftar.split(",") if x.strip().isdigit()}
        if not tujuan or not sekolah:
            return None
        return cls(tujuan, sekolah, (env.get("SAHABAT_RUVIEW_URL") or "").strip())

    def boleh(self, sekolah_id: int) -> bool:
        return sekolah_id in self.sekolah

    def _alamat_ip(self) -> str | None:
        waktu, ip = self._ip
        sekarang = self._clock()
        if sekarang - waktu < (30.0 if ip else 5.0):                  # gagal di-resolve (kontainer belum ada): coba lagi tiap 5 detik, bukan tiap paket
            return ip
        try:
            ip = socket.gethostbyname(self._host)
        except OSError:
            ip = None
        self._ip = (sekarang, ip)
        return ip

    def _kirim_udp(self, data: bytes) -> None:
        ip = self._alamat_ip()
        if ip is None:
            return
        try:
            self._sock.sendto(data, (ip, self._port))
        except OSError:
            self._ip = (-1e9, None)                               # alamat mungkin berubah (kontainer dibuat ulang): resolve ulang
            # RuView belum jalan atau penuh: paket ini hilang, tidak ada yang rusak

    def teruskan(self, sekolah_id: int, perangkat_id: int, data: bytes) -> bool:
        """True bila paket diteruskan. Menolak sekolah yang tidak terdaftar, paket kosong atau terlalu besar, dan laju di atas batas."""
        if not self.boleh(sekolah_id) or not 0 < len(data) <= MAKS_BYTE:
            self.ditolak += 1
            return False
        sekarang = self._clock()
        awal, n = self._jendela.get(perangkat_id, (sekarang, 0))
        if sekarang - awal >= 1.0:
            awal, n = sekarang, 0
        if n >= MAKS_PER_DETIK:
            self.ditolak += 1
            return False
        self._jendela[perangkat_id] = (awal, n + 1)
        self._kirim(bytes(data))
        self.diteruskan += 1
        return True

    def tutup(self) -> None:
        self._sock.close()

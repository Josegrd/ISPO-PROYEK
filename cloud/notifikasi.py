"""Notifikasi WhatsApp lewat Fonnte ke guru saat ada alarm jatuh, indikasi kekerasan, atau kata kasar.

Aturan (privasi dan keandalan):
- isi pesan HANYA jenis kejadian, nama kamera/sumber suara, waktu, tautan ke situs, dan (bila pengenalan wajah dipakai) nama orang
  yang wajahnya dikenali di sekitar kejadian (keputusan client; persetujuan diurus sekolah); tanpa gambar dan tanpa kata yang diucapkan;
- token Fonnte hanya dari variabel lingkungan SAHABAT_FONNTE_TOKEN: tidak pernah disimpan di basis data, tidak pernah dicetak;
- pengiriman lewat antrean di thread sendiri: deteksi tidak pernah menunggu internet, dan galat pengiriman tidak pernah mengganggu alarm;
- satu pesan per kamera dan jenis dalam `jeda_s` (bawaan 60 dtk), supaya satu kejadian panjang tidak menyepam WhatsApp guru;
- nomor penerima diatur admin sekolah (maks. 5), dan hanya sekolah yang kamera-nya berbunyi yang diberi tahu, ditambah
  anggota lain satu grup bila superadmin menggabungkannya.
"""
from __future__ import annotations

import json
import os
import queue
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from typing import Callable
from zoneinfo import ZoneInfo

from .store import Toko

URL_FONNTE = "https://api.fonnte.com/send"
JENIS_TEKS = {"jatuh": "JATUH terdeteksi", "kekerasan": "INDIKASI KEKERASAN terdeteksi",
              "kata_kasar": "KATA KASAR terdengar (atau bullying verbal)",
              "suara_darurat": "SUARA DARURAT terdengar (teriakan, tangisan, atau minta tolong)",
              "kerumunan": "KERUMUNAN MENCURIGAKAN (ada siswa yang dikerubungi atau dikeroyok)"}
JEDA_KALI = {"kata_kasar": 2}          # kata kasar lebih sering berulang: jeda dua kali lipat
ZONA = ZoneInfo("Asia/Jakarta")
MAKS_ANTREAN = 50
MAKS_NAMA = 5


def kirim_fonnte(token: str, nomor: list[str], pesan: str, timeout: float = 10.0) -> tuple[bool, str]:
    """Satu permintaan ke Fonnte untuk semua nomor. (berhasil, keterangan tanpa token)."""
    data = urllib.parse.urlencode({"target": ",".join(nomor), "message": pesan, "countryCode": "62"}).encode()
    req = urllib.request.Request(URL_FONNTE, data=data, headers={"Authorization": token}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            hasil = json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as exc:
        return False, f"HTTP {exc.code}"
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return False, exc.__class__.__name__
    return bool(hasil.get("status")), str(hasil.get("reason") or hasil.get("detail") or "")[:120]


class Pemberi:
    def __init__(self, toko: Toko, token: str | None, url_situs: str = "", kirim: Callable = kirim_fonnte,
                 clock: Callable[[], float] = time.monotonic, jeda_s: float = 60.0, log=print) -> None:
        self.toko, self._token, self.url_situs, self._kirim, self._clock, self.jeda_s, self._log = toko, token or "", url_situs, kirim, clock, jeda_s, log
        self._terakhir: dict[tuple[int, str, str], float] = {}
        self._antre: queue.Queue = queue.Queue(maxsize=MAKS_ANTREAN)
        self._thread: threading.Thread | None = None
        self.terkirim = self.gagal = 0

    @classmethod
    def dari_env(cls, toko: Toko, env=None, **kw) -> "Pemberi":
        env = os.environ if env is None else env
        return cls(toko, env.get("SAHABAT_FONNTE_TOKEN", "").strip(), env.get("SAHABAT_CLOUD_URL_PUBLIK", "").strip().rstrip("/"), **kw)

    @property
    def tersedia(self) -> bool:
        return bool(self._token)

    @staticmethod
    def pesan(jenis: str, kamera_nama: str, waktu: float, url_situs: str = "", orang=()) -> str:
        jam = datetime.fromtimestamp(waktu, ZONA).strftime("%H:%M:%S, %d-%m-%Y")
        baris = ["🚨 *SAHABAT Sekolah*", JENIS_TEKS.get(jenis, jenis.upper()),
                 f"{'Sumber' if jenis in ('kata_kasar', 'suara_darurat') else 'Kamera'}: {(kamera_nama or 'Kamera').strip()[:60]}", f"Waktu: {jam} WIB"]
        nama = [str(x).strip()[:60] for x in (orang or ()) if str(x).strip()][:MAKS_NAMA]
        if nama:                                              # dari pengenalan wajah (persetujuan diurus sekolah)
            baris.append("Terlihat: " + ", ".join(nama))
        baris.append(f"Segera periksa: {url_situs}" if url_situs else "Segera periksa di halaman SAHABAT.")
        return "\n".join(baris)

    def beritahu(self, sekolah_id: int, jenis: str, kamera_nama: str, waktu: float, orang=()) -> bool:
        """Mengantre satu notifikasi; tidak pernah memblokir atau melempar galat. True bila diantre."""
        try:
            if not self.tersedia or jenis not in JENIS_TEKS:
                return False
            nomor = self.toko.penerima_wa(sekolah_id)          # nomor akun ini + anggota lain satu grup
            if not nomor:
                return False
            kunci, sekarang = (sekolah_id, kamera_nama, jenis), self._clock()
            if sekarang - self._terakhir.get(kunci, -1e12) < self.jeda_s * JEDA_KALI.get(jenis, 1):
                return False
            self._terakhir[kunci] = sekarang
            if len(self.toko.lingkup(sekolah_id)) > 1:         # dalam grup: sebut akunnya, supaya penerima tahu kamera siapa
                kamera_nama = f"{self.toko.nama_akun(sekolah_id)} · {kamera_nama}"
            self._antre.put_nowait((nomor, self.pesan(jenis, kamera_nama, waktu, self.url_situs, orang)))
        except Exception:                                     # notifikasi gagal tidak boleh mengganggu alarm
            return False
        self._mulai()
        return True

    def tes(self, sekolah_id: int) -> tuple[bool, str]:
        """Pesan uji langsung (sinkron) ke nomor sekolah; untuk tombol 'Kirim tes' admin."""
        if not self.tersedia:
            return False, "Token Fonnte belum diatur di server (SAHABAT_FONNTE_TOKEN)."
        wa = self.toko.wa(sekolah_id)
        if not wa["nomor"]:
            return False, "Isi dan simpan nomor penerima dulu."
        return self._kirim(self._token, wa["nomor"], "✅ Tes notifikasi SAHABAT Sekolah. Bila pesan ini sampai, notifikasi alarm sudah siap.")

    def _mulai(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._kerja, name="notifikasi-wa", daemon=True)
            self._thread.start()

    def _kerja(self) -> None:
        while True:
            try:
                nomor, pesan = self._antre.get(timeout=5)
            except queue.Empty:
                return                                         # thread berhenti sendiri saat sepi; dibuat lagi bila perlu
            try:
                ok, ket = self._kirim(self._token, nomor, pesan)
            except Exception as exc:
                ok, ket = False, exc.__class__.__name__
            if ok:
                self.terkirim += 1
            else:
                self.gagal += 1
                self._log(f"[wa] notifikasi gagal dikirim: {ket}")

    def tunggu_selesai(self, batas_s: float = 5.0) -> None:
        """Untuk tes: menunggu antrean kosong."""
        mulai = time.monotonic()
        while (not self._antre.empty() or self.terkirim + self.gagal == 0) and time.monotonic() - mulai < batas_s:
            time.sleep(0.02)
        time.sleep(0.05)

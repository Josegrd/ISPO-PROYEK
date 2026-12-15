"""Perintah dari halaman web guru yang dijalankan di komputer penghubung (jaringan sekolah): pindai kamera, tes, tambah, hapus.

Server cloud tidak bisa melihat jaringan sekolah, jadi pekerjaan yang butuh jaringan itu dikerjakan di sini. Alurnya:
halaman guru -> server (hanya admin sekolah) -> sambungan WebSocket penghubung -> fungsi di bawah -> jawaban kembali lewat jalan yang sama.

Kata sandi kamera yang diketik di halaman hanya lewat sebagai kolom `sandi` pada perintah, dipakai di memori untuk membentuk alamat, lalu
disimpan di konfigurasi penghubung (izin 600) seperti perintah `tambah` di terminal. Jawaban TIDAK PERNAH memuat sandi atau alamat yang memuat sandi.
"""
from __future__ import annotations

from typing import Callable

from sahabat.kamera import Stream
from sahabat.merek import MEREK, alamat_merek, pasang_login, samarkan

from . import inti

MAKS_PANJANG = 300
AKSI = ("daftar", "cari", "uji", "tambah", "hapus")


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


def jalankan_perintah(d: dict, *, cari: Callable | None = None, stream_onvif: Callable | None = None, uji: Callable | None = None,
                      muat: Callable = inti.muat, simpan: Callable = inti.simpan) -> dict:
    """Satu perintah -> satu jawaban dict. Kesalahan yang boleh dilihat guru dikembalikan sebagai {"ok": False, "error": ...}."""
    try:
        aksi = d.get("aksi")
        if aksi not in AKSI:
            raise inti.PenghubungError("Perintah tidak dikenal.")
        if aksi == "daftar":
            return {"ok": True, "kamera": [{"id": k["id"], "nama": k["nama"], "audio": bool(k.get("audio")), "alamat": samarkan(k["url"])}
                                           for k in muat()["kamera"]]}
        if aksi == "hapus":
            data = muat()
            if not inti.hapus_kamera(data, _angka(d, "id", -1, 0, inti.MAKS_ID)):
                raise inti.PenghubungError("Kamera itu tidak ada.")
            simpan(data)
            return {"ok": True, "muat_ulang": True}
        if aksi == "cari":
            if cari is None:
                from sahabat.onvif import discover as cari
            return {"ok": True, "ditemukan": [{"host": str(x.get("host", ""))[:80], "nama": str(x.get("nama", "") or "")[:80],
                                               "xaddr": str(x.get("xaddr", ""))[:300]} for x in cari(3.0)][:40]}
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

"""Penghubung CCTV SAHABAT.   python -m penghubung <perintah>

  pasang  --server https://ispo.osaosi.id        pasangkan ke sekolah: tampil KODE, guru memasukkannya di web
  cari                                           cari kamera ONVIF di jaringan sekolah
  tambah  --merek hikvision --host 192.168.1.64 --pengguna sahabat --nama "Kelas 7A" [--channel 1-8] [--utama]
  tambah  --onvif http://IP/onvif/device_service --pengguna sahabat --nama "Lorong"
  tambah  --url rtsp://pengguna:sandi@IP:554/jalur --nama "Gerbang"            (alamat lengkap dari teknisi)
  tambah  ... --audio                            ikutkan suara kamera (peringatan kata kasar); mikrofon kamera harus menyala
  daftar | hapus NOMOR | uji                      lihat, hapus, dan uji sambungan tiap kamera
  uji-audio                                      periksa apakah suara tiap kamera benar-benar masuk
  jalan                                           mulai meneruskan gambar ke server (Ctrl+C untuk berhenti)

Sandi kamera ditanyakan secara tersembunyi (atau lewat variabel lingkungan: --sandi-env NAMA); TIDAK PERNAH lewat argumen, supaya tidak
masuk riwayat perintah. Semuanya disimpan di ~/.sahabat-penghubung/konfig.json (izin 600) dan tidak dikirim ke server.
"""
from __future__ import annotations

import argparse
import asyncio
import getpass
import os
import signal
import sys
import time

from sahabat.kamera import Stream
from sahabat.merek import MEREK, alamat_merek, pasang_login, samarkan

from . import inti
from .inti import PenghubungError


def _sandi(args) -> str:
    if args.sandi_env:
        nilai = os.environ.get(args.sandi_env)
        if not nilai:
            raise PenghubungError(f"Variabel lingkungan {args.sandi_env} kosong atau tidak ada.")
        return nilai
    return getpass.getpass("Kata sandi kamera/NVR (tidak ditampilkan): ")


def perintah_pasang(args, tampil=print, sleep=time.sleep, now=time.monotonic) -> int:
    server = inti.server_sah(args.server)
    d = inti.pairing_mulai(server, args.nama)
    tampil(f"\nKODE PAIRING:  {d['kode']}   (berlaku {int(d['berlaku_s']) // 60} menit)\n"
           f"Di web {server}: tombol Kamera -> 'Hubungkan penghubung baru', lalu masukkan kode ini.\nMenunggu...")
    token = inti.pairing_tunggu(server, d["kode"], d["rahasia"], sleep=sleep, now=now, tampil=tampil)
    data = inti.muat()
    data["server"], data["token"] = server, token
    inti.simpan(data)
    tampil("Selesai. Berikutnya: tambahkan kamera dengan 'tambah', lalu jalankan dengan 'jalan'.")
    return 0


def _kandidat(args) -> list[tuple[str, str]]:
    """Daftar (nama, alamat) yang akan ditambahkan, dari alamat lengkap, ONVIF, atau preset merek (termasuk banyak channel NVR)."""
    if args.url:
        return [(args.nama, args.url)]
    if args.onvif:
        from sahabat.onvif import stream_uri
        sandi = _sandi(args)
        uri = stream_uri(args.onvif, args.pengguna, sandi, substream=not args.utama, channel=int(args.channel.split(",")[0].split("-")[0]))
        return [(args.nama, pasang_login(uri, args.pengguna, sandi))]
    if args.merek:
        if not args.host:
            raise PenghubungError("Isi --host (alamat IP NVR atau kamera).")
        sandi = _sandi(args)
        info = MEREK[args.merek]
        kanal = inti.rentang_channel(args.channel) if info["channel"] else [1]
        port = args.port or info["port"]
        return [(f"{args.nama} {ch}" if len(kanal) > 1 else args.nama,
                 alamat_merek(args.merek, args.host, port, ch, not args.utama, args.pengguna, sandi)) for ch in kanal]
    raise PenghubungError("Pilih salah satu: --merek (dengan --host), --onvif, atau --url.")


def perintah_tambah(args, tampil=print, uji=None, tanya=input, periksa=None) -> int:
    if uji is None:
        from sahabat.cctv_uji import uji_sambungan as uji
    data = inti.muat()
    ditambah = 0
    for nama, url in _kandidat(args):
        if not args.lewati_uji:
            hasil = uji(Stream(url, None))
            tampil(samarkan(f"{nama}: {hasil['pesan']}"))
            if not hasil["ok"] and tanya("Tetap disimpan? [y/N] ").strip().lower() != "y":
                continue
        audio = bool(getattr(args, "audio", False))
        if audio and not args.lewati_uji:
            ok_audio, pesan_audio = (periksa(url) if periksa else inti.periksa_audio(url))
            tampil(samarkan(f"{nama}: audio: {pesan_audio}"))
            if not ok_audio:
                tampil("   Kamera tetap disimpan dengan audio aktif; perbaiki setelan audio kamera (lihat PANDUAN.md), lalu jalankan: python -m penghubung uji-audio")
        nomor = inti.tambah_kamera(data, nama, url, audio=audio)
        tampil(f"Ditambahkan: nomor {nomor}, {nama}" + (" (dengan audio)" if audio else ""))
        ditambah += 1
    inti.simpan(data)
    return 0 if ditambah else 1


def perintah_cari(args, tampil=print, cari=None) -> int:
    if cari is None:
        from sahabat.onvif import discover as cari
    hasil = cari(float(args.detik))
    if not hasil:
        tampil("Tidak ada kamera ONVIF yang menjawab. Banyak kamera/DVR murah tidak mendukung pencarian ini: pakai --merek atau --url.")
        return 1
    for d in hasil:
        tampil(f"{d['host']:<16} {d.get('nama', '') or ''}  {d.get('xaddr', '')}")
    tampil("\nTambahkan: python -m penghubung tambah --onvif <alamat di atas> --pengguna <pengguna> --nama <nama>")
    return 0


def perintah_daftar(args, tampil=print) -> int:
    data = inti.muat()
    tampil(f"Server: {data['server'] or '(belum dipasangkan)'}   Token: {'ada' if data['token'] else 'belum'}")
    for k in data["kamera"]:
        tampil(samarkan(f"  {k['id']}: {k['nama']}  {k['url']}") + ("  [audio]" if k.get("audio") else ""))
    if not data["kamera"]:
        tampil("  (belum ada kamera)")
    return 0


def perintah_hapus(args, tampil=print) -> int:
    data = inti.muat()
    if not inti.hapus_kamera(data, args.nomor):
        tampil(f"Kamera nomor {args.nomor} tidak ada.")
        return 1
    inti.simpan(data)
    tampil(f"Kamera nomor {args.nomor} dihapus.")
    return 0


def perintah_uji(args, tampil=print, uji=None) -> int:
    if uji is None:
        from sahabat.cctv_uji import uji_sambungan as uji
    gagal = 0
    for k in inti.muat()["kamera"]:
        hasil = uji(Stream(k["url"], None))
        tampil(samarkan(f"{k['id']}: {k['nama']}: {'OK' if hasil['ok'] else 'GAGAL'} - {hasil['pesan']}"))
        gagal += not hasil["ok"]
    return 1 if gagal else 0


def perintah_uji_audio(args, tampil=print, periksa=None) -> int:
    periksa = periksa or inti.periksa_audio
    kamera = inti.muat()["kamera"]
    if not kamera:
        tampil("Belum ada kamera.")
        return 1
    gagal = 0
    for k in kamera:
        ok, pesan = periksa(k["url"])
        tampil(samarkan(f"{k['id']}: {k['nama']}: {'OK' if ok else 'GAGAL'} - {pesan}"))
        gagal += not ok
    return 1 if gagal else 0


def perintah_jalan(args, tampil=print) -> int:
    konfig = inti.muat()

    async def utama() -> None:
        henti = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sinyal in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sinyal, henti.set)
            except (NotImplementedError, ValueError):       # Windows
                pass
        tampil("Penghubung berjalan. Ctrl+C untuk berhenti.")
        await inti.jalankan(konfig, henti=henti, log=lambda t: tampil(time.strftime("%H:%M:%S ") + samarkan(t)))

    try:
        asyncio.run(utama())
    except KeyboardInterrupt:
        pass
    return 0


def buat_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="penghubung", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="perintah", required=True)
    a = sub.add_parser("pasang"); a.add_argument("--server", required=True); a.add_argument("--nama", default="Penghubung SAHABAT")
    a = sub.add_parser("cari"); a.add_argument("--detik", type=float, default=3.0)
    a = sub.add_parser("tambah")
    a.add_argument("--nama", required=True)
    a.add_argument("--url"); a.add_argument("--onvif"); a.add_argument("--merek", choices=sorted(MEREK))
    a.add_argument("--host"); a.add_argument("--port", type=int); a.add_argument("--pengguna", default="")
    a.add_argument("--channel", default="1", help='nomor channel NVR: "1", "1-8", atau "1,3,5"')
    a.add_argument("--utama", action="store_true", help="pakai stream utama (bawaan: substream, lebih ringan)")
    a.add_argument("--sandi-env", help="nama variabel lingkungan yang berisi sandi (bawaan: ditanyakan tersembunyi)")
    a.add_argument("--lewati-uji", action="store_true")
    a.add_argument("--audio", action="store_true", help="ikutkan suara kamera untuk peringatan kata kasar (butuh mikrofon kamera menyala)")
    sub.add_parser("daftar"); sub.add_parser("uji"); sub.add_parser("uji-audio"); sub.add_parser("jalan")
    a = sub.add_parser("hapus"); a.add_argument("nomor", type=int)
    return p


PERINTAH = {"pasang": perintah_pasang, "cari": perintah_cari, "tambah": perintah_tambah, "daftar": perintah_daftar,
            "hapus": perintah_hapus, "uji": perintah_uji, "uji-audio": perintah_uji_audio, "jalan": perintah_jalan}


def main(argv=None) -> int:
    args = buat_parser().parse_args(argv)
    try:
        return PERINTAH[args.perintah](args)
    except PenghubungError as exc:
        print("Gagal:", samarkan(str(exc)))
        return 1
    except Exception as exc:                                 # ONVIF, jaringan, dll.: pesan ringkas tanpa sandi
        print(f"Gagal: {exc.__class__.__name__}: {samarkan(str(exc))}")
        return 1


if __name__ == "__main__":
    sys.exit(main())

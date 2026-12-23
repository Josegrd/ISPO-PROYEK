"""Penghubung CCTV SAHABAT.   python -m penghubung <perintah>

  pasang  --server https://ispo.osaosi.id        pasangkan ke sekolah: tampil KODE, guru memasukkannya di web
  cari                                           cari kamera ONVIF di jaringan sekolah
  tambah  --merek hikvision --host 192.168.1.64 --pengguna sahabat --nama "Kelas 7A" [--channel 1-8] [--utama]
  tambah  --onvif http://IP/onvif/device_service --pengguna sahabat --nama "Lorong"
  tambah  --url rtsp://pengguna:sandi@IP:554/jalur --nama "Gerbang"            (alamat lengkap dari teknisi)
  tambah  ... --audio                            ikutkan suara kamera (peringatan kata kasar); mikrofon kamera harus menyala
  daftar | hapus NOMOR | uji                      lihat, hapus, dan uji sambungan tiap kamera
  uji-audio                                      periksa apakah suara tiap kamera benar-benar masuk
  sensor porta|tambah|daftar|hapus|live|kalibrasi|uji   sensor WiFi ESP32 (esp-csi): lihat PANDUAN-ESP-CSI.md
  jalan                                           mulai meneruskan gambar ke server (Ctrl+C untuk berhenti)

Sandi kamera ditanyakan secara tersembunyi (atau lewat variabel lingkungan: --sandi-env NAMA); TIDAK PERNAH lewat argumen, supaya tidak
masuk riwayat perintah. Semuanya disimpan di ~/.sahabat-penghubung/konfig.json (izin 600) dan tidak dikirim ke server
saat kamera ditambah lewat terminal. Bila ditambah dari halaman web, sandi lewat server sekali (terenkripsi, tidak disimpan) lalu disimpan di sini.
"""
from __future__ import annotations

import argparse
import asyncio
import getpass
import os
import signal
import sys
import time
from pathlib import Path

from sahabat.kamera import Stream
from sahabat.merek import MEREK, alamat_merek, pasang_login, samarkan

from . import inti, otomatis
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


def perintah_aktifkan(args, tampil=print, sleep=time.sleep, now=time.monotonic) -> int:
    """Tersambung ke akun sekolah memakai berkas aktivasi sekali pakai dari paket unduhan (tanpa mengetik kode)."""
    berkas = Path(args.berkas) if args.berkas else Path(__file__).resolve().parent.parent / "aktivasi.json"
    inti.aktifkan_dari_berkas(berkas, tampil=tampil, sleep=sleep, now=now)
    tampil("Tersambung ke akun sekolah.")
    return 0


def perintah_antarmuka(args, tampil=print) -> int:
    """Jendela Penyambung yang ramah (halaman di browser komputer ini): sambung otomatis, cari kamera, tes, dan hapus."""
    from . import antarmuka
    return antarmuka.jalankan(buka_browser=not args.tanpa_browser, tampil=tampil)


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


def _pilih_sensor(data: dict, nomor) -> dict:
    daftar = data.get("sensor", [])
    if not daftar:
        raise PenghubungError("Belum ada sensor. Tambahkan dengan: python -m penghubung sensor tambah --nama ... --port ...")
    if nomor is None:
        return daftar[0]
    for x in daftar:
        if x["id"] == nomor:
            return x
    raise PenghubungError(f"Sensor nomor {nomor} tidak ada.")


def _tunggu(detik: int, tampil, tidur, awalan: str, langkah: int = 10) -> None:
    sisa = int(detik)
    while sisa > 0:
        tampil(f"{awalan} {sisa} dtk…") if sisa % langkah == 0 or sisa == int(detik) else None
        tidur(1)
        sisa -= 1


def _pastikan_data(sensor, tampil, tidur, tunggu_s: int = 6) -> bool:
    """Sebelum kalibrasi/uji: pastikan paket benar-benar masuk. Bila tidak, jelaskan sebabnya yang paling mungkin dan berhenti
    (jangan menjalankan fase 2 menit lalu menyimpulkan dari data kosong)."""
    if not hasattr(sensor, "paket_total"):
        return True
    for _ in range(tunggu_s):
        if sensor.paket_total > 0:
            return True
        tidur(1)
    tampil("TIDAK ADA DATA: tidak ada paket CSI yang masuk dalam %d detik." % tunggu_s)
    if getattr(sensor, "galat", ""):
        tampil(f"  Galat sensor: {sensor.galat}")
    tampil(f"  Paket jenis lain: {getattr(sensor, 'paket_lain', 0)} | dari alamat lain (diabaikan): {getattr(sensor, 'paket_asing', 0)} | baris tak dikenal: {getattr(sensor, 'baris_tak_dikenal', 0)}")
    tampil("  Periksa: (1) papan menyala dan tersambung ke WiFi (cabut-colok USB atau tekan RESET); (2) alamat target papan (target_ip) sama dengan komputer ini;")
    tampil("  (3) port UDP tidak dipakai program lain (mis. server RuView); (4) alamat papan di --port benar; (5) untuk serial: baud rate (--baud 115200).")
    return False


def perintah_sensor(args, tampil=print, buat=None, tidur=time.sleep) -> int:
    from . import csi
    aksi = args.aksi
    data = inti.muat()
    if aksi == "porta":
        port = csi.daftar_port()
        tampil("\n".join(port) if port else "Tidak ada port serial terlihat. Colok papan ESP32 lewat port UART (bukan port USB-JTAG bawaan chip) dan coba lagi.")
        return 0 if port else 1
    if aksi == "tambah":
        if not args.nama or not args.port:
            raise PenghubungError("Isi --nama dan --port (lihat daftar port: python -m penghubung sensor porta).")
        nomor = inti.tambah_sensor(data, args.nama, args.port, args.baud)
        inti.simpan(data)
        tampil(f"Sensor ditambahkan: nomor {nomor}, {args.nama} ({args.port}, {args.baud} baud). Langkah berikutnya: sensor live, lalu sensor kalibrasi.")
        return 0
    if aksi == "daftar":
        for x in data.get("sensor", []):
            tampil(f"  {x['id']}: {x['nama']}  {x['port']}  {x.get('baud', csi.BAUD_BAWAAN)} baud  " + ("dikalibrasi" if x.get("dasar") else "BELUM dikalibrasi"))
        if not data.get("sensor"):
            tampil("  (belum ada sensor)")
        return 0
    if aksi == "hapus":
        if args.nomor is None or not inti.hapus_sensor(data, args.nomor):
            tampil(f"Sensor nomor {args.nomor} tidak ada.")
            return 1
        inti.simpan(data)
        tampil(f"Sensor nomor {args.nomor} dihapus.")
        return 0

    cfg = _pilih_sensor(data, args.nomor)
    buat = buat or inti.buat_sensor_nyata
    mentah = getattr(args, "mentah", None)
    sensor = (buat(cfg, args.rekam, bool(mentah)) if mentah else buat(cfg, args.rekam) if aksi == "uji" and args.rekam else buat(cfg))
    try:
        if aksi == "live":
            for _ in range(int(args.detik)):
                tidur(1)
                r = sensor.status()
                tampil(f"{r['tingkat']:<16} skor {r['skor']:>6}  paket/dtk {r['paket']:>3}  rssi {r['rssi']}" + (f"   [{sensor.galat}]" if sensor.galat else ""))
            return 0
        if aksi in ("kalibrasi", "uji") and not _pastikan_data(sensor, tampil, tidur):
            return 1
        if aksi == "kalibrasi":
            tampil(f"Kosongkan ruangan atau duduk TANPA bergerak. Merekam dasar selama {int(args.detik)} detik, mulai dalam 5 detik.")
            tidur(5)
            sensor.kosongkan_turbulensi()
            _tunggu(args.detik, tampil, tidur, "Merekam dasar, sisa")
            dasar = sensor.kalibrasi()
            if dasar is None:
                tampil("GAGAL: data terlalu sedikit. " + (sensor.galat or "Cek kabel, port, dan baud rate (coba --baud 115200). Jalankan 'sensor live' untuk melihat paket/dtk."))
                return 1
            for x in data["sensor"]:
                if x["id"] == cfg["id"]:
                    x["dasar"] = dasar
            inti.simpan(data)
            tampil(f"Dasar tersimpan (median {dasar['median']:.4f}, sebaran {dasar['sebaran']:.4f}, {dasar['n']} detik). Uji dengan: sensor uji.")
            return 0
        if aksi == "uji":
            fase = [("diam", 0), ("jalan", 0), ("jalan", 1), ("diam", 1)]
            putaran = [{"diam": [], "jalan": []}, {"diam": [], "jalan": []}]
            putaran_rv = [{"diam": [], "jalan": []}, {"diam": [], "jalan": []}]          # energi gerak bawaan RuView, bila papan mengirim paket vitals
            hadir_rv = {"diam": [0, 0], "jalan": [0, 0]}                                  # [detik 'ada orang' menurut RuView, jumlah detik]
            tampil(f"UJI JALAN-LAWAN-DIAM: 4 fase x {int(args.detik)} detik, dua putaran bergantian. Tidak perlu kalibrasi.")
            for n, (jenis, r) in enumerate(fase, 1):
                tampil(f"\nFASE {n}/4: " + ("DIAM. Keluar dari ruangan atau duduk tanpa bergerak." if jenis == "diam" else "JALAN. Berjalan pelan mondar-mandir di ruangan, tanpa berhenti."))
                tampil("Mulai dalam 5 detik…")
                tidur(5)
                sensor.label = jenis
                sensor.kosongkan_turbulensi()
                if hasattr(sensor, "kosongkan_rv"):
                    sensor.kosongkan_rv()
                _tunggu(args.detik, tampil, tidur, "…sisa")
                putaran[r][jenis] = sensor.ambil_turbulensi()
                rv = sensor.ambil_rv() if hasattr(sensor, "ambil_rv") else []
                putaran_rv[r][jenis] = [v["energi"] for v in rv]
                hadir_rv[jenis][0] += sum(v["hadir"] for v in rv)
                hadir_rv[jenis][1] += len(rv)
            kosong = [f"{j} (putaran {n})" for n, r in enumerate(putaran, 1) for j in ("diam", "jalan") if not r[j]]
            if kosong:
                tampil("\nGAGAL: tidak ada data pada fase " + ", ".join(kosong) + ". Hasil tidak dihitung; periksa aliran data lalu ulangi.")
                return 1
            hasil = csi.nilai_uji(putaran)
            if mentah:
                n = sensor.simpan_mentah(Path(mentah))
                tampil(f"\nAmplitudo mentah berlabel disimpan: {mentah} ({n} paket; hanya angka amplitudo, waktu, dan label).")
            tampil("\nHASIL")
            for n, h in enumerate(hasil["putaran"], 1):
                tampil(f"  Putaran {n}: diam {h['rata_diam']:.4f} (n={h['n_diam']})  jalan {h['rata_jalan']:.4f} (n={h['n_jalan']})  AUC {h['auc']:.2f}  p {h['p']:.4f}")
            if all(putaran_rv[r][j] for r in (0, 1) for j in ("diam", "jalan")):
                hasil_rv = csi.nilai_uji(putaran_rv)
                tampil("\nDETEKSI BAWAAN RUVIEW (energi gerak dari paket vitals papan)")
                for n, h in enumerate(hasil_rv["putaran"], 1):
                    tampil(f"  Putaran {n}: diam {h['rata_diam']:.2f} (n={h['n_diam']})  jalan {h['rata_jalan']:.2f} (n={h['n_jalan']})  AUC {h['auc']:.2f}  p {h['p']:.4f}")
                tampil("  'Ada orang' menurut RuView: " + ", ".join(f"{j} {a}/{n} dtk" for j, (a, n) in hadir_rv.items() if n)
                       + ". Saat DIAM (ruangan tanpa orang atau orang diam) idealnya mendekati 0 untuk ruangan kosong.")
                tampil("  RuView: " + ("layak dicoba lebih lanjut." if hasil_rv["layak"] else "BELUM layak sebagai penanda gerak."))
            else:
                tampil("\n(Tidak ada paket vitals RuView selama uji: papan tidak mengirimnya atau bukan firmware RuView; hanya skor kita yang dinilai.)")
            tampil("KESIMPULAN (skor turbulensi buatan kita): " + ("layak dicoba lebih lanjut (gerak terpisah dari diam di kedua putaran)." if hasil["layak"]
                                     else "BELUM layak: gerak tidak terpisah jelas dari diam, atau arahnya tidak konsisten. Ubah posisi papan atau sumber sinyal, lalu ulangi; jangan dipakai sebagai alarm."))
            return 0 if hasil["layak"] else 2
    finally:
        sensor.tutup()
    return 1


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
        await inti.jalankan(konfig, henti=henti, muat_ulang=inti.muat, log=lambda t: tampil(time.strftime("%H:%M:%S ") + samarkan(t)))

    try:
        asyncio.run(utama())
    except KeyboardInterrupt:
        pass
    return 0


def buat_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="penghubung", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="perintah", required=True)
    a = sub.add_parser("pasang"); a.add_argument("--server", required=True); a.add_argument("--nama", default="Penghubung SAHABAT")
    a = sub.add_parser("aktifkan"); a.add_argument("--berkas", default=None)
    a = sub.add_parser("antarmuka"); a.add_argument("--tanpa-browser", action="store_true")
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
    a = sub.add_parser("sensor")
    a.add_argument("aksi", choices=["porta", "tambah", "daftar", "hapus", "live", "kalibrasi", "uji"])
    a.add_argument("nomor", nargs="?", type=int)
    a.add_argument("--nama"); a.add_argument("--port"); a.add_argument("--baud", type=int, default=921600)
    a.add_argument("--detik", type=int, default=30); a.add_argument("--rekam", help="berkas CSV ringkasan per detik (tanpa data CSI mentah)")
    a.add_argument("--mentah", help="berkas .npz amplitudo mentah berlabel diam/jalan (untuk membandingkan cara menghitung)")
    sub.add_parser("daftar"); sub.add_parser("uji"); sub.add_parser("uji-audio"); sub.add_parser("jalan")
    a = sub.add_parser("hapus"); a.add_argument("nomor", type=int)
    a = sub.add_parser("otomatis"); a.add_argument("aksi", choices=["pasang", "hapus", "status"])
    return p


PERINTAH = {"pasang": perintah_pasang, "aktifkan": perintah_aktifkan, "antarmuka": perintah_antarmuka, "cari": perintah_cari, "tambah": perintah_tambah, "daftar": perintah_daftar,
            "hapus": perintah_hapus, "uji": perintah_uji, "uji-audio": perintah_uji_audio, "sensor": perintah_sensor, "jalan": perintah_jalan,
            "otomatis": lambda args: print(getattr(otomatis, args.aksi)()) or 0}


def main(argv=None) -> int:
    args = buat_parser().parse_args(argv)
    try:
        return PERINTAH[args.perintah](args)
    except (PenghubungError, otomatis.OtomatisError) as exc:
        print("Gagal:", samarkan(str(exc)))
        return 1
    except Exception as exc:                                 # ONVIF, jaringan, dll.: pesan ringkas tanpa sandi
        print(f"Gagal: {exc.__class__.__name__}: {samarkan(str(exc))}")
        return 1


if __name__ == "__main__":
    sys.exit(main())

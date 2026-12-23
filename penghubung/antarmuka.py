"""Jendela Penyambung yang ramah: halaman kecil di browser komputer sekolah (alamat lokal 127.0.0.1), bukan terminal.

Admin sekolah melihat status sambungan, mencari kamera otomatis, mengisi sandi kamera, mencoba gambar, dan menghapus kamera dengan tombol.
Yang dipakai ulang: pencarian ONVIF/RTSP, uji sambungan, dan konfigurasi Penyambung yang sama dengan perintah terminal.

Keamanan: hanya mendengar di 127.0.0.1; setiap permintaan butuh token acak sesi (ada di halaman) dan header Host lokal (menolak DNS rebinding);
isi permintaan dibatasi; sandi kamera tidak pernah dikirim balik ke halaman (alamat selalu disamarkan); berhenti sendiri bila halaman ditutup.
"""
from __future__ import annotations

import hmac
import ipaddress
import json
import re
import secrets
import subprocess
import sys
import threading
import time
import webbrowser
from urllib.parse import parse_qs, urlsplit
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import inti, jembatan, otomatis
from .inti import PenghubungError

HALAMAN = Path(__file__).with_name("antarmuka.html")
LOGO = Path(__file__).with_name("logo.png")
AKAR = Path(__file__).resolve().parent.parent
PORT_AWAL = 8765
MAKS_ISI = 16 * 1024
DIAM_BERHENTI_S = 180.0                      # tanpa denyut dari halaman selama ini: berhenti sendiri (halaman sudah ditutup)
LATAR_TUNGGU_S = 25.0                        # token sudah ada tetapi latar belum menulis status selama ini: jendela menyalakannya sendiri
LANGSUNG_MAKS_S = 300.0                      # satu siaran langsung berhenti sendiri setelah ini (halaman yang terlupa tidak menahan kamera)
LANGSUNG_MAKS_SERENTAK = 2                   # kamera CCTV membatasi jumlah sambungan; Penyambung latar sudah memakai satu
LANGSUNG_JEDA_S = 0.15                       # sekitar 6 gambar per detik
LANGSUNG_LEBAR = 640
_HOST = re.compile(r"^(127\.0\.0\.1|localhost)(:\d+)?$")


def _host_sah(teks: str) -> bool:
    if not isinstance(teks, str) or not 1 <= len(teks) <= 253 or any(c in teks for c in " \t/\\@'\"<>"):
        return False
    try:
        ipaddress.ip_address(teks)
        return True
    except ValueError:
        return bool(re.fullmatch(r"[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?", teks))


class Panel:
    """Logika panel tanpa HTTP (mudah diuji). Semua fungsi luar bisa diganti lewat argumen."""

    def __init__(self, uji=None, cari_onvif=None, pindai=None, aktivasi: Path | None = None, otomatis_mod=otomatis, jam=time.monotonic,
                 buka_sumber=None, buka_proses=None) -> None:
        self._uji, self._cari_onvif, self._pindai = uji, cari_onvif, pindai
        self._proses = buka_proses or subprocess.Popen     # menyalakan Penyambung latar langsung bila penjadwal sistem gagal
        self._awal = jam()
        self._latar_dicoba = False
        self._buka_sumber = buka_sumber                      # (url) -> objek dengan baca() dan tutup(); bawaan: SumberKamera
        self._langsung = threading.BoundedSemaphore(LANGSUNG_MAKS_SERENTAK)
        self.aktivasi = Path(aktivasi) if aktivasi else AKAR / "aktivasi.json"
        self._oto = otomatis_mod
        self._jam = jam
        self.denyut = jam()
        self.selesai = threading.Event()
        self._kunci = threading.Lock()

    # ---- bantuan
    def _fungsi_uji(self):
        if self._uji is None:
            from sahabat.cctv_uji import uji_sambungan
            self._uji = uji_sambungan
        return self._uji

    def _status_otomatis(self) -> str:
        try:
            return self._oto.status()
        except Exception:                                   # noqa: BLE001 - status penyalaan otomatis tidak boleh merusak halaman
            return ""

    # ---- API
    def _masalah(self) -> str:
        """Sebab Penyambung latar berhenti selamanya (mis. akses dicabut dari situs), atau "". Dibuang bila latar ternyata menyala lagi."""
        if jembatan.baca_status()["hidup"]:
            jembatan.hapus_masalah()
            return ""
        pesan = jembatan.baca_masalah()
        if not pesan:
            return ""
        if "dicabut" in pesan or "tidak dikenal" in pesan:
            return ("Akses komputer ini sudah dicabut dari situs. Unduh ulang program Penyambung dari situs Sahabat Sekolah "
                    "(tombol Kamera, lalu Unduh program Penyambung), lalu buka Mulai Penyambung lagi.")
        return "Penyambung dihentikan: " + pesan

    def _nyalakan_langsung(self) -> bool:
        """Menjalankan `python -m penghubung jalan` terlepas dari jendela ini (jaring pengaman bila tugas terjadwal sistem tidak menyala)."""
        try:
            log = open(otomatis.folder_data() / "penghubung.log", "ab")
            opsi = {"creationflags": 0x08000008} if sys.platform == "win32" else {"start_new_session": True}   # tanpa jendela, terlepas dari induk
            self._proses([sys.executable, "-m", "penghubung", "jalan"], cwd=str(AKAR), stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, **opsi)
            return True
        except Exception:                                   # noqa: BLE001
            return False

    def status(self) -> dict:
        self.denyut = self._jam()
        d = inti.muat()
        masalah = self._masalah()
        if d.get("token") and not masalah and not self._latar_dicoba and self._jam() - self._awal > LATAR_TUNGGU_S \
                and not jembatan.baca_status()["hidup"]:
            self._latar_dicoba = True                       # sekali saja; selanjutnya lewat tombol Nyalakan ulang
            self._nyalakan_langsung()
        return {"ok": True, "tersambung": bool(d.get("token")) and not masalah, "masalah": masalah, "server": d.get("server") or "", "ada_aktivasi": self.aktivasi.exists(),
                "kamera": [{"nomor": k["id"], "nama": k["nama"], "audio": bool(k.get("audio"))} for k in d.get("kamera", [])],
                "otomatis": self._status_otomatis().startswith("Terpasang dan sedang menyala"),
                "latar": jembatan.baca_status()["hidup"]}              # Penyambung latar menulis status tiap detik selama tersambung ke situs

    def aktifkan(self) -> dict:
        """Tersambung ke akun sekolah dari berkas aktivasi (tanpa kode), lalu memasang penyalaan otomatis."""
        with self._kunci:
            if inti.muat().get("token") and not self._masalah():
                return {"ok": True, "pesan": "Sudah tersambung."}
            try:
                inti.aktifkan_dari_berkas(self.aktivasi)                  # token lama yang sudah dicabut diganti oleh yang baru
            except PenghubungError as exc:
                return {"ok": False, "pesan": str(exc)}
            jembatan.hapus_masalah()
            return {"ok": True, "pesan": "Tersambung ke akun sekolah.", **self.nyalakan_otomatis()}

    def nyalakan_otomatis(self) -> dict:
        try:
            self._oto.pasang()
            return {"otomatis": True}
        except Exception as exc:                            # noqa: BLE001
            return {"otomatis": False, "peringatan": f"Penyalaan otomatis belum terpasang: {exc.__class__.__name__}"}

    def cari(self) -> dict:
        """Kamera di jaringan sekolah: ONVIF dulu, lalu semua alamat yang berbicara RTSP (kamera/DVR yang tidak mendukung ONVIF)."""
        if self._cari_onvif is None:
            from sahabat.onvif import discover
            self._cari_onvif = discover
        if self._pindai is None:
            from .perintah import pindai_rtsp
            self._pindai = pindai_rtsp
        temuan: dict[str, dict] = {}
        for d in self._cari_onvif(3.0) or []:
            temuan[d["host"]] = {"host": d["host"], "nama": d.get("nama") or "", "onvif": d.get("xaddr") or ""}
        for host in self._pindai() or []:
            temuan.setdefault(host, {"host": host, "nama": "", "onvif": ""})
        urut = sorted(temuan.values(), key=lambda x: tuple(int(p) for p in x["host"].split(".")) if re.fullmatch(r"[\d.]+", x["host"]) else (999,))
        from sahabat.merek import MEREK
        return {"ok": True, "temuan": urut, "merek": [{"id": k, "nama": v["nama"], "channel": bool(v["channel"])} for k, v in MEREK.items()]}

    def tambah(self, d: dict) -> dict:
        from sahabat.kamera import Stream
        from sahabat.merek import MEREK, alamat_merek, pasang_login, samarkan
        nama = str(d.get("nama") or "").strip()[:40]
        host = str(d.get("host") or "").strip()
        merek = str(d.get("merek") or "")
        pengguna, sandi = str(d.get("pengguna") or "")[:64], str(d.get("sandi") or "")[:128]
        if not nama:
            return {"ok": False, "pesan": "Isi nama kamera (misalnya Lorong lantai 1)."}
        if not _host_sah(host):
            return {"ok": False, "pesan": "Alamat kamera belum benar. Contoh: 192.168.1.64"}
        try:
            if merek == "onvif" or (merek not in MEREK and d.get("onvif")):
                from sahabat.onvif import stream_uri
                xaddr = str(d.get("onvif") or f"http://{host}/onvif/device_service")
                daftar = [(nama, pasang_login(stream_uri(xaddr, pengguna, sandi, substream=True, channel=1), pengguna, sandi))]
            elif merek in MEREK:
                kanal = inti.rentang_channel(str(d.get("channel") or "1")) if MEREK[merek]["channel"] else [1]
                port = int(d.get("port") or MEREK[merek]["port"])
                daftar = [(f"{nama} {ch}" if len(kanal) > 1 else nama, alamat_merek(merek, host, port, ch, True, pengguna, sandi)) for ch in kanal]
            else:
                return {"ok": False, "pesan": "Pilih merek kamera."}
        except Exception as exc:                            # noqa: BLE001 - alamat atau login ditolak: jawab ramah, bukan galat 500
            return {"ok": False, "pesan": samarkan(f"Kamera tidak mau diajak bicara: {exc}")}
        hasil = self._fungsi_uji()(Stream(daftar[0][1], None))
        if not hasil.get("ok") and not d.get("paksa"):
            return {"ok": False, "pesan": samarkan(hasil.get("pesan", "Belum tersambung.")), "bisa_paksa": True}
        with self._kunci:
            data = inti.muat()
            try:
                for n, url in daftar:
                    inti.tambah_kamera(data, n, url)
            except PenghubungError as exc:
                return {"ok": False, "pesan": str(exc)}
            inti.simpan(data)
        return {"ok": True, "pesan": hasil.get("pesan", "Ditambahkan."), "cuplikan": hasil.get("cuplikan", ""), "ditambah": len(daftar)}

    def tes(self, nomor) -> dict:
        from sahabat.kamera import Stream
        from sahabat.merek import samarkan
        k = next((k for k in inti.muat().get("kamera", []) if k["id"] == nomor), None)
        if k is None:
            return {"ok": False, "pesan": "Kamera tidak ditemukan."}
        hasil = self._fungsi_uji()(Stream(k["url"], None))
        return {"ok": bool(hasil.get("ok")), "pesan": samarkan(hasil.get("pesan", "")), "cuplikan": hasil.get("cuplikan", "")}

    def hapus(self, nomor) -> dict:
        with self._kunci:
            data = inti.muat()
            ada = inti.hapus_kamera(data, nomor)
            if ada:
                inti.simpan(data)
        return {"ok": ada, "pesan": "Kamera dihapus." if ada else "Kamera tidak ditemukan."}

    # ---- sensor WiFi (papan ESP32 lewat kabel USB). Port USB dipegang Penyambung di latar; jendela hanya bertukar berkas (jembatan.py)
    def _porta_usb(self) -> list[str]:
        from . import csi
        try:
            return csi.daftar_port()
        except Exception:                                   # noqa: BLE001
            return []

    def sensor(self) -> dict:
        self.denyut = self._jam()
        data, st = inti.muat(), jembatan.baca_status()
        dipakai = {x["port"] for x in data.get("sensor", [])}
        daftar = []
        for x in data.get("sensor", []):
            s = st["sensor"].get(x["id"], {}) if st["hidup"] else {}
            daftar.append({"nomor": x["id"], "nama": x["nama"], "port": x["port"], "dikalibrasi": bool(x.get("dasar")) or bool(s.get("dikalibrasi")),
                           "tingkat": s.get("tingkat", ""), "paket": s.get("paket", 0), "galat": s.get("galat", ""), "kalibrasi": s.get("kalibrasi")})
        return {"ok": True, "latar_hidup": st["hidup"], "porta": [p for p in self._porta_usb() if p not in dipakai], "sensor": daftar}

    def sensor_tambah(self, d: dict) -> dict:
        from . import csi
        nama = str(d.get("nama") or "").strip()[:40]
        port = str(d.get("port") or "").strip()
        if not nama:
            return {"ok": False, "pesan": "Isi nama papan (misalnya Kelas 7A)."}
        if port not in self._porta_usb():                   # hanya port yang benar-benar terlihat di komputer ini
            return {"ok": False, "pesan": "Kabel USB papan tidak terlihat. Colok papan, tunggu sebentar, lalu klik Cari ulang."}
        with self._kunci:
            data = inti.muat()
            try:
                nomor = inti.tambah_sensor(data, nama, port, csi.BAUD_BAWAAN)
            except PenghubungError as exc:
                return {"ok": False, "pesan": str(exc)}
            inti.simpan(data)
        return {"ok": True, "nomor": nomor, "pesan": "Papan ditambahkan. Tunggu beberapa detik sampai angkanya muncul, lalu klik Kalibrasi."}

    def sensor_hapus(self, nomor) -> dict:
        with self._kunci:
            data = inti.muat()
            ada = inti.hapus_sensor(data, nomor)
            if ada:
                inti.simpan(data)
        return {"ok": ada, "pesan": "Papan dihapus." if ada else "Papan tidak ditemukan."}

    def sensor_kalibrasi(self, nomor) -> dict:
        st = jembatan.baca_status()
        if not any(x["id"] == nomor for x in inti.muat().get("sensor", [])):
            return {"ok": False, "pesan": "Papan tidak ditemukan."}
        if not st["hidup"] or nomor not in st["sensor"]:
            return {"ok": False, "pesan": "Penyambung belum membaca papan ini. Tunggu beberapa detik setelah menambahkannya, lalu coba lagi."}
        if any((x.get("kalibrasi") or {}).get("sedang") for x in st["sensor"].values()):
            return {"ok": False, "pesan": "Masih ada kalibrasi yang berjalan."}
        if st["sensor"][nomor].get("tingkat") == "tanpa_data":
            return {"ok": False, "pesan": "Papan belum mengirim data. Cek kabel USB dan pastikan papan menyala."}
        jembatan.minta_kalibrasi(nomor)
        return {"ok": True, "pesan": f"Kalibrasi dimulai ({jembatan.KALIBRASI_BAWAAN_S} detik). Keluar dari ruangan atau duduk tanpa bergerak."}

    def mulai_ulang(self) -> dict:
        """Menyalakan lagi Penyambung di latar belakang (memasang ulang penyalaan otomatis, yang juga langsung menjalankannya)."""
        if not inti.muat().get("token"):
            return {"ok": False, "pesan": "Belum tersambung ke akun sekolah."}
        try:
            self._oto.pasang()
        except Exception as exc:                            # noqa: BLE001
            if self._nyalakan_langsung():                   # penjadwal sistem gagal: nyalakan langsung (tidak menyala lagi sendiri saat komputer dinyalakan)
                self._latar_dicoba = True
                return {"ok": True, "pesan": "Penyambung dinyalakan, tetapi belum bisa dipasang agar menyala sendiri "
                                             f"({exc.__class__.__name__}). Tunggu sekitar 15 detik sampai status berubah menjadi tersambung."}
            return {"ok": False, "pesan": f"Belum berhasil menyalakan Penyambung ({exc.__class__.__name__}). Tutup lalu buka lagi \"Mulai Penyambung\"."}
        return {"ok": True, "pesan": "Penyambung dinyalakan ulang. Tunggu sekitar 15 detik sampai status berubah menjadi tersambung."}

    def siaran(self, nomor, tulis, berhenti=lambda: False) -> str:
        """Siaran langsung satu kamera: memanggil tulis(jpeg) untuk tiap gambar baru sampai berhenti() atau tulis melempar (halaman ditutup).
        Mengembalikan "" bila selesai, atau pesan galat bila gagal sebelum ada gambar."""
        import cv2
        k = next((k for k in inti.muat().get("kamera", []) if k["id"] == nomor), None)
        if k is None:
            return "Kamera tidak ditemukan."
        if not self._langsung.acquire(blocking=False):
            return "Sudah ada dua siaran langsung. Hentikan salah satu dulu."
        sumber = None
        try:
            sumber = (self._buka_sumber or inti.SumberKamera)(k["url"])
            mulai = self._jam()
            terakhir, ada = None, False
            while not berhenti() and not self.selesai.is_set() and self._jam() - mulai < LANGSUNG_MAKS_S:
                self.denyut = self._jam()                     # halaman yang menonton dianggap masih terbuka
                got = sumber.baca_baru(terakhir) if hasattr(sumber, "baca_baru") else sumber.baca()
                frame = got[1] if isinstance(got, tuple) else got
                if isinstance(got, tuple):
                    terakhir = got[0]
                if frame is not None:
                    if frame.shape[1] > LANGSUNG_LEBAR:
                        frame = cv2.resize(frame, (LANGSUNG_LEBAR, round(frame.shape[0] * LANGSUNG_LEBAR / frame.shape[1])))
                    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 70])
                    if ok:
                        tulis(buf.tobytes())
                        ada = True
                elif not ada and self._jam() - mulai > 12:
                    return "Kamera belum mengirim gambar. Periksa kabel, sandi, dan alamat kamera."
                time.sleep(LANGSUNG_JEDA_S)
            return ""
        except (BrokenPipeError, ConnectionError, OSError):
            return ""                                          # halaman ditutup atau diganti
        finally:
            if sumber is not None:
                try:
                    sumber.tutup()
                except Exception:                              # noqa: BLE001
                    pass
            self._langsung.release()

    def keluar(self) -> dict:
        self.selesai.set()
        return {"ok": True}


def buat_penangan(panel: Panel, token: str):
    jalur_post = {"/api/aktifkan": lambda p, d: p.aktifkan(), "/api/cari": lambda p, d: p.cari(), "/api/tambah": lambda p, d: p.tambah(d),
                  "/api/tes": lambda p, d: p.tes(d.get("nomor")), "/api/hapus": lambda p, d: p.hapus(d.get("nomor")),
                  "/api/sensor": lambda p, d: p.sensor(), "/api/sensor/tambah": lambda p, d: p.sensor_tambah(d),
                  "/api/sensor/hapus": lambda p, d: p.sensor_hapus(d.get("nomor")), "/api/sensor/kalibrasi": lambda p, d: p.sensor_kalibrasi(d.get("nomor")),
                  "/api/mulai-ulang": lambda p, d: p.mulai_ulang(), "/api/keluar": lambda p, d: p.keluar()}

    class Penangan(BaseHTTPRequestHandler):
        server_version = "Penyambung"

        def log_message(self, *a):                              # sunyi: tidak ada log permintaan (bisa memuat alamat kamera)
            pass

        def _boleh(self) -> bool:
            return bool(_HOST.match(self.headers.get("Host", "")))

        def _kirim(self, kode: int, isi: bytes, jenis: str) -> None:
            self.send_response(kode)
            self.send_header("Content-Type", jenis)
            self.send_header("Content-Length", str(len(isi)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'")
            self.end_headers()
            self.wfile.write(isi)

        def _json(self, kode: int, d: dict) -> None:
            self._kirim(kode, json.dumps(d, ensure_ascii=False).encode(), "application/json; charset=utf-8")

        def do_GET(self):
            if not self._boleh():
                return self._json(403, {"ok": False, "pesan": "Ditolak."})
            if self.path == "/":
                halaman = HALAMAN.read_text(encoding="utf-8").replace("__TOKEN__", token)
                return self._kirim(200, halaman.encode(), "text/html; charset=utf-8")
            if self.path == "/logo.png" and LOGO.exists():
                return self._kirim(200, LOGO.read_bytes(), "image/png")
            bagian = urlsplit(self.path)
            if bagian.path == "/langsung":                       # <img> tidak bisa mengirim header, jadi token ikut di alamat (hanya 127.0.0.1)
                q = parse_qs(bagian.query)
                if not hmac.compare_digest((q.get("k") or [""])[0], token):
                    return self._json(403, {"ok": False, "pesan": "Ditolak."})
                try:
                    nomor = int((q.get("nomor") or ["-1"])[0])
                except ValueError:
                    return self._json(404, {"ok": False, "pesan": "Kamera tidak ditemukan."})
                mulai = {"ya": False}

                def tulis(jpeg: bytes) -> None:
                    if not mulai["ya"]:
                        self.send_response(200)
                        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                        self.send_header("Cache-Control", "no-store")
                        self.send_header("X-Content-Type-Options", "nosniff")
                        self.end_headers()
                        mulai["ya"] = True
                    self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(jpeg)).encode() + b"\r\n\r\n" + jpeg + b"\r\n")
                    self.wfile.flush()
                galat = panel.siaran(nomor, tulis)
                if galat and not mulai["ya"]:
                    return self._json(404, {"ok": False, "pesan": galat})
                return
            if self.path == "/api/status" and hmac.compare_digest(self.headers.get("X-Panel", ""), token):
                return self._json(200, panel.status())
            return self._json(404, {"ok": False, "pesan": "Tidak ada."})

        def do_POST(self):
            if not self._boleh() or not hmac.compare_digest(self.headers.get("X-Panel", ""), token):
                return self._json(403, {"ok": False, "pesan": "Ditolak."})
            fn = jalur_post.get(self.path)
            if fn is None:
                return self._json(404, {"ok": False, "pesan": "Tidak ada."})
            try:
                n = int(self.headers.get("Content-Length", "0"))
                if not 0 <= n <= MAKS_ISI:
                    return self._json(413, {"ok": False, "pesan": "Terlalu besar."})
                d = json.loads(self.rfile.read(n) or b"{}")
                d = d if isinstance(d, dict) else {}
            except (ValueError, OSError):
                return self._json(400, {"ok": False, "pesan": "Permintaan tidak valid."})
            try:
                self._json(200, fn(panel, d))
            except PenghubungError as exc:
                self._json(200, {"ok": False, "pesan": str(exc)})
            except Exception as exc:                            # noqa: BLE001 - satu tombol gagal tidak boleh mematikan panel
                self._json(200, {"ok": False, "pesan": f"Terjadi masalah ({exc.__class__.__name__}). Coba lagi."})

    return Penangan


def mulai_server(panel: Panel, token: str, port_awal: int = PORT_AWAL):
    """ThreadingHTTPServer yang sudah mendengar di 127.0.0.1 (port pertama yang kosong), atau None."""
    for port in range(port_awal, port_awal + 20):
        try:
            server = ThreadingHTTPServer(("127.0.0.1", port), buat_penangan(panel, token))
        except OSError:
            continue
        server.daemon_threads = True
        return server
    return None


def jalankan(buka_browser: bool = True, tampil=print, panel: Panel | None = None, port_awal: int = PORT_AWAL) -> int:
    panel = panel or Panel()
    token = secrets.token_urlsafe(24)
    server = mulai_server(panel, token, port_awal)
    if server is None:
        tampil("Tidak ada port yang kosong untuk membuka jendela Penyambung.")
        return 1
    alamat = f"http://127.0.0.1:{server.server_address[1]}/"
    threading.Thread(target=server.serve_forever, name="panel-penyambung", daemon=True).start()
    tampil(f"Jendela Penyambung: {alamat}")
    if buka_browser:
        try:
            webbrowser.open(alamat)
        except Exception:                                       # noqa: BLE001
            pass
    mulai = panel._jam()
    while not panel.selesai.wait(5.0):
        sekarang = panel._jam()                                 # halaman tidak pernah dibuka, atau sudah ditutup (tanpa denyut): berhenti sendiri
        if sekarang - panel.denyut > DIAM_BERHENTI_S and sekarang - mulai > DIAM_BERHENTI_S:
            break
    server.shutdown()
    server.server_close()
    return 0

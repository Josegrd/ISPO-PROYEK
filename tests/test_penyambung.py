"""Paket Penyambung yang diunduh dari situs: isi ZIP, aktivasi sekali pakai (tanpa mengetik kode), perintah `aktifkan`, dan jendela lokal."""
import argparse
import io
import json
import subprocess
import sys
import urllib.error
import urllib.request
import zipfile

import pytest
from fastapi.testclient import TestClient

from cloud import penyambung
from cloud.app import create_app
from cloud.store import PAIRING_AKTIVASI_S, Toko
from penghubung import __main__ as pm
from penghubung import antarmuka
from penghubung.inti import PenghubungError

SANDI = "sandi-panjang-123"
FOLDER = penyambung.FOLDER + "/"


@pytest.fixture()
def dunia(tmp_path):
    jam = [1_000_000.0]
    t = Toko(tmp_path / "c.db", clock=lambda: jam[0])
    t.daftar_sekolah("SMP 1", "admin1@x.id", SANDI)
    t.kelola.tambah_pengguna(1, "guru@x.id", "Guru", SANDI, "guru")
    c = TestClient(create_app(t, kode_daftar="k"))
    masuk = lambda e: {"authorization": "Bearer " + c.post("/api/masuk", json={"email": e, "sandi": SANDI}).json()["token"]}   # noqa: E731
    return t, c, masuk, jam


def isi_zip(data: bytes) -> zipfile.ZipFile:
    return zipfile.ZipFile(io.BytesIO(data))


def test_zip_berisi_pemicu_kode_dan_alamat_situs_tanpa_rahasia_lain():
    z = isi_zip(penyambung.bangun_zip("https://sahabatsekolah.id/", {"kode": "ABCD2345", "rahasia": "r4hasia"}))
    nama = set(z.namelist())
    for wajib in ("BACA DULU.txt", "Mulai Penyambung.bat", "Hentikan Penyambung.bat", "siapkan.ps1", "app/server.txt", "app/aktivasi.json",
                  "app/requirements-penghubung.txt", "app/penghubung/__main__.py", "app/penghubung/antarmuka.py", "app/penghubung/antarmuka.html",
                  "app/penghubung/logo.png", "app/sahabat/kamera.py", "app/sahabat/merek.py"):
        assert FOLDER + wajib in nama, wajib
    assert z.read(FOLDER + "app/server.txt").decode().strip() == "https://sahabatsekolah.id"
    assert json.loads(z.read(FOLDER + "app/aktivasi.json")) == {"server": "https://sahabatsekolah.id", "kode": "ABCD2345", "rahasia": "r4hasia"}
    assert not any(n.endswith((".env", ".db", ".joblib", ".pt")) or "secrets" in n or "undangan" in n for n in nama)
    bat = z.read(FOLDER + "Mulai Penyambung.bat")
    assert b"\r\n" in bat and b"\n" not in bat.replace(b"\r\n", b"") and b"penghubung antarmuka" in bat and b"pythonw.exe" in bat
    assert b"pasang --server" not in bat                                                      # tidak ada lagi langkah mengetik kode
    for n in nama:
        if n.endswith(".py"):
            compile(z.read(n).decode("utf-8"), n, "exec")                                  # semua kode di paket valid


def test_zip_tanpa_aktivasi_dan_alamat_tidak_sah():
    assert FOLDER + "app/aktivasi.json" not in isi_zip(penyambung.bangun_zip("https://x.id")).namelist()
    for buruk in ("sahabatsekolah.id", "https://x.id/ & calc", 'https://x"id', "https://x.id/a%20b", "ftp://x.id"):
        with pytest.raises(ValueError):
            penyambung.bangun_zip(buruk)


def test_modul_di_paket_cukup_untuk_menjalankan_penyambung(tmp_path):
    pytest.importorskip("cv2")
    pytest.importorskip("numpy")
    pytest.importorskip("websockets")
    isi_zip(penyambung.bangun_zip("https://x.id")).extractall(tmp_path)
    app = tmp_path / penyambung.FOLDER / "app"
    kode = "import penghubung.__main__, penghubung.otomatis, penghubung.inti, penghubung.antarmuka; print('ok')"
    r = subprocess.run([sys.executable, "-c", kode], cwd=str(app), capture_output=True, text=True, env={"PATH": "", "SAHABAT_PENGHUBUNG_DIR": str(tmp_path / "d")})
    assert r.stdout.strip() == "ok", r.stderr[-400:]


def test_unduhan_admin_dan_guru_boleh_tamu_tidak_dan_aktivasi_langsung_tersambung(dunia):
    t, c, masuk, jam = dunia
    assert c.get("/api/penyambung.zip").status_code == 401
    assert c.get("/api/penyambung.zip?sistem=beos", headers=masuk("admin1@x.id")).status_code == 400
    guru = c.get("/api/penyambung.zip?sistem=mac", headers=masuk("guru@x.id"))                  # akun guru tiap kelas boleh memasang
    assert guru.status_code == 200 and "Mac.zip" in guru.headers["content-disposition"]
    hasil_guru = c.post("/api/pairing/cek", json={k: v for k, v in json.loads(isi_zip(guru.content).read(FOLDER + "app/aktivasi.json")).items() if k != "server"}).json()
    assert hasil_guru["sekolah"] == "SMP 1" and t.perangkat_dari_token(hasil_guru["token"])["nama"].startswith("Penyambung Guru ")      # nama pemasang tercatat
    log = t.aktivitas.daftar(aksi="penyambung_unduh")["baris"]
    assert log and log[0]["email"] == "guru@x.id" and log[0]["rincian"] == "mac"
    r = c.get("/api/penyambung.zip", headers=masuk("admin1@x.id"))
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip" and "Penyambung-Sahabat-Sekolah.zip" in r.headers["content-disposition"]
    akt = json.loads(isi_zip(r.content).read(FOLDER + "app/aktivasi.json"))
    # Penyambung menukar aktivasi dengan token tanpa ada yang mengetik kode
    hasil = c.post("/api/pairing/cek", json={"kode": akt["kode"], "rahasia": akt["rahasia"]}).json()
    assert hasil["status"] == "siap" and hasil["sekolah"] == "SMP 1" and hasil["token"]
    assert t.perangkat_dari_token(hasil["token"])["sekolah_id"] == 1
    assert c.post("/api/pairing/cek", json={"kode": akt["kode"], "rahasia": akt["rahasia"]}).status_code == 403       # sekali pakai


def test_aktivasi_kedaluwarsa_dan_rahasia_salah_ditolak(dunia):
    t, c, masuk, jam = dunia
    akt = json.loads(isi_zip(c.get("/api/penyambung.zip", headers=masuk("admin1@x.id")).content).read(FOLDER + "app/aktivasi.json"))
    assert c.post("/api/pairing/cek", json={"kode": akt["kode"], "rahasia": "salah"}).status_code == 403
    jam[0] += PAIRING_AKTIVASI_S + 1
    assert c.post("/api/pairing/cek", json={"kode": akt["kode"], "rahasia": akt["rahasia"]}).json()["status"] == "kedaluwarsa"


def test_perintah_aktifkan_menyimpan_token_dan_menghapus_berkas(tmp_path, monkeypatch):
    monkeypatch.setenv("SAHABAT_PENGHUBUNG_DIR", str(tmp_path / "data"))
    berkas = tmp_path / "aktivasi.json"
    berkas.write_text(json.dumps({"server": "https://sahabatsekolah.id", "kode": "ABCD2345", "rahasia": "r"}))
    dipanggil = {}
    monkeypatch.setattr(pm.inti, "pairing_tunggu", lambda server, kode, rahasia, **kw: dipanggil.update(server=server, kode=kode) or "token-rahasia")
    assert pm.perintah_aktifkan(argparse.Namespace(berkas=str(berkas)), tampil=lambda *_: None) == 0
    assert dipanggil == {"server": "https://sahabatsekolah.id", "kode": "ABCD2345"} and not berkas.exists()
    assert pm.inti.muat()["token"] == "token-rahasia" and pm.inti.muat()["server"] == "https://sahabatsekolah.id"


def test_perintah_aktifkan_tanpa_berkas_memberi_petunjuk_jelas(tmp_path):
    with pytest.raises(PenghubungError, match="Unduh ulang"):
        pm.perintah_aktifkan(argparse.Namespace(berkas=str(tmp_path / "tidak-ada.json")))


# ---- jendela Penyambung (halaman lokal) ----
class Jendela:
    def __init__(self, tmp_path, monkeypatch, uji_ok=True):
        monkeypatch.setenv("SAHABAT_PENGHUBUNG_DIR", str(tmp_path / "data"))
        self.aktivasi = tmp_path / "aktivasi.json"
        self.aktivasi.write_text(json.dumps({"server": "https://sahabatsekolah.id", "kode": "ABCD2345", "rahasia": "r"}))
        monkeypatch.setattr(pm.inti, "pairing_tunggu", lambda *a, **k: "token-rahasia")
        self.oto = type("O", (), {"pasang": lambda s: "ok", "status": lambda s: "Terpasang dan sedang menyala."})()
        self.diuji = []
        uji = lambda stream: (self.diuji.append(stream.url), {"ok": uji_ok, "pesan": "Tersambung: 640×360, 10 fps" if uji_ok else "Kata sandi salah", "cuplikan": "QUJD"})[1]   # noqa: E731
        self.panel = antarmuka.Panel(uji=uji, cari_onvif=lambda detik: [{"host": "192.168.1.64", "nama": "Kamera ONVIF", "xaddr": "http://192.168.1.64/onvif/device_service"}],
                                     pindai=lambda: ["192.168.1.64", "192.168.1.70"], aktivasi=self.aktivasi, otomatis_mod=self.oto)
        self.token = "tok-rahasia"
        self.server = antarmuka.mulai_server(self.panel, self.token, 18765)
        import threading
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.port = self.server.server_address[1]

    def minta(self, jalur, badan=None, token=True, host=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{jalur}", data=None if badan is None else json.dumps(badan).encode(),
                                     headers={"Host": host or f"127.0.0.1:{self.port}", **({"X-Panel": self.token} if token else {})}, method="GET" if badan is None else "POST")
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def tutup(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture()
def jendela(tmp_path, monkeypatch):
    j = Jendela(tmp_path, monkeypatch)
    yield j
    j.tutup()


def test_jendela_menolak_tanpa_token_dan_host_asing(jendela):
    assert jendela.minta("/api/status", token=False)[0] == 404
    assert jendela.minta("/api/cari", {}, token=False)[0] == 403
    assert jendela.minta("/api/status", host="jahat.example.com")[0] == 403                    # DNS rebinding
    assert jendela.minta("/api/cari", {}, host="jahat.example.com")[0] == 403
    kode, isi = jendela.minta("/", host=f"localhost:{jendela.port}")
    assert kode == 200 and b"tok-rahasia" in isi and b"__TOKEN__" not in isi and "Penyambung".encode() in isi
    assert jendela.minta("/api/tes", b"x".decode())[0] in (200, 400)


def test_jendela_alur_lengkap_sambung_cari_tambah_tes_hapus(jendela):
    status = json.loads(jendela.minta("/api/status")[1])
    assert status["tersambung"] is False and status["ada_aktivasi"] is True and status["kamera"] == []
    assert json.loads(jendela.minta("/api/aktifkan", {})[1])["ok"] is True and not jendela.aktivasi.exists()
    status = json.loads(jendela.minta("/api/status")[1])
    assert status["tersambung"] is True and status["otomatis"] is True
    cari = json.loads(jendela.minta("/api/cari", {})[1])
    assert [t["host"] for t in cari["temuan"]] == ["192.168.1.64", "192.168.1.70"] and any(m["id"] == "hikvision" for m in cari["merek"])
    assert cari["temuan"][0]["onvif"]
    tambah = json.loads(jendela.minta("/api/tambah", {"nama": "Lorong", "host": "192.168.1.64", "merek": "hikvision", "channel": "1-2",
                                                       "pengguna": "sahabat", "sandi": "rahasia123"})[1])
    assert tambah["ok"] and tambah["ditambah"] == 2 and tambah["cuplikan"] == "QUJD"
    assert jendela.diuji[0].startswith("rtsp://sahabat:rahasia123@192.168.1.64:554/")
    status = json.loads(jendela.minta("/api/status")[1])
    assert [k["nama"] for k in status["kamera"]] == ["Lorong 1", "Lorong 2"]
    assert "rahasia123" not in json.dumps(status)                                              # sandi tidak pernah dikirim balik
    tes = json.loads(jendela.minta("/api/tes", {"nomor": status["kamera"][0]["nomor"]})[1])
    assert tes["ok"] and "rahasia123" not in json.dumps(tes)
    assert json.loads(jendela.minta("/api/hapus", {"nomor": status["kamera"][0]["nomor"]})[1])["ok"] is True
    assert len(json.loads(jendela.minta("/api/status")[1])["kamera"]) == 1


def test_jendela_validasi_dan_kamera_yang_gagal(tmp_path, monkeypatch):
    j = Jendela(tmp_path, monkeypatch, uji_ok=False)
    try:
        j.minta("/api/aktifkan", {})
        kosong = json.loads(j.minta("/api/tambah", {"nama": "", "host": "192.168.1.64", "merek": "hikvision"})[1])
        assert kosong["ok"] is False and "nama" in kosong["pesan"].lower()
        assert json.loads(j.minta("/api/tambah", {"nama": "A", "host": "bukan alamat; rm -rf", "merek": "hikvision"})[1])["ok"] is False
        assert json.loads(j.minta("/api/tambah", {"nama": "A", "host": "192.168.1.64", "merek": ""})[1])["pesan"].startswith("Pilih merek")
        gagal = json.loads(j.minta("/api/tambah", {"nama": "A", "host": "192.168.1.64", "merek": "hikvision", "pengguna": "u", "sandi": "salah"})[1])
        assert gagal["ok"] is False and gagal["bisa_paksa"] is True and "salah" not in gagal["pesan"].replace("Kata sandi salah", "")
        assert json.loads(j.minta("/api/status")[1])["kamera"] == []                           # gagal uji: tidak tersimpan
        paksa = json.loads(j.minta("/api/tambah", {"nama": "A", "host": "192.168.1.64", "merek": "hikvision", "pengguna": "u", "sandi": "s", "paksa": True})[1])
        assert paksa["ok"] is True and len(json.loads(j.minta("/api/status")[1])["kamera"]) == 1
        assert j.minta("/api/keluar", {})[0] == 200 and j.panel.selesai.is_set()
    finally:
        j.tutup()


@pytest.mark.parametrize("sistem,mulai,henti", [("mac", "Mulai Penyambung.command", "Hentikan Penyambung.command"),
                                                ("linux", "Mulai-Penyambung.sh", "Hentikan-Penyambung.sh")])
def test_paket_mac_dan_linux(sistem, mulai, henti, tmp_path):
    z = isi_zip(penyambung.bangun_zip("https://sahabatsekolah.id", {"kode": "ABCD2345", "rahasia": "r"}, os_=sistem))
    nama = set(z.namelist())
    for wajib in (mulai, henti, "siapkan.sh", "BACA DULU.txt", "app/aktivasi.json", "app/penghubung/antarmuka.html", "app/sahabat/kamera.py"):
        assert FOLDER + wajib in nama, wajib
    assert FOLDER + "Mulai Penyambung.bat" not in nama and FOLDER + "siapkan.ps1" not in nama          # tidak membawa pemicu Windows
    for berkas in (mulai, henti, "siapkan.sh"):
        info = z.getinfo(FOLDER + berkas)
        isi = z.read(info)
        assert info.external_attr >> 16 == 0o755 and isi.startswith(b"#!/bin/bash\n") and b"\r" not in isi          # dapat dijalankan, akhir baris Unix
        keluar = tmp_path / berkas.replace(" ", "_")
        keluar.write_bytes(isi)
        r = subprocess.run(["bash", "-n", str(keluar)], capture_output=True, text=True)
        assert r.returncode == 0, (berkas, r.stderr)                                                      # sintaks skrip benar
    mulai_isi = z.read(FOLDER + mulai)
    assert b"penghubung antarmuka" in mulai_isi and b"pasang --server" not in mulai_isi
    siap = z.read(FOLDER + "siapkan.sh").decode()
    assert "apple-darwin" in siap and "unknown-linux-gnu" in siap and penyambung.PYTHON_TAG in siap and "__TAG__" not in siap
    baca = z.read(FOLDER + "BACA DULU.txt").decode()
    assert mulai in baca and "Mulai Penyambung.bat" not in baca and ("Open" in baca if sistem == "mac" else "Run" in baca)
    assert penyambung.nama_berkas(sistem).endswith(f"-{sistem.capitalize()}.zip")


def test_sistem_tidak_dikenal_ditolak():
    with pytest.raises(ValueError):
        penyambung.bangun_zip("https://x.id", os_="beos")


# ---- sensor WiFi lewat USB di jendela Penyambung ----
def test_jembatan_status_basi_dan_permintaan_sekali_ambil(tmp_path, monkeypatch):
    from penghubung import jembatan
    monkeypatch.setenv("SAHABAT_PENGHUBUNG_DIR", str(tmp_path / "d"))
    assert jembatan.baca_status() == {"hidup": False, "sensor": {}}
    jembatan.tulis_status([{"id": 0, "nama": "A", "tingkat": "tenang"}], waktu=1000.0)
    assert jembatan.baca_status(1002.0)["hidup"] and jembatan.baca_status(1002.0)["sensor"][0]["nama"] == "A"
    assert not jembatan.baca_status(1010.0)["hidup"]                       # sudah basi: Penyambung latar tidak berjalan
    jembatan.minta_kalibrasi(0, 9999)
    assert jembatan.ambil_permintaan() == {"id": 0, "detik": jembatan.KALIBRASI_MAKS_S}
    assert jembatan.ambil_permintaan() is None                             # sekali ambil
    jembatan.jalur_minta().write_text('{"aksi": "hapus", "id": 0, "detik": 30}')
    assert jembatan.ambil_permintaan() is None                             # aksi asing diabaikan


def test_jendela_sensor_usb_tambah_kalibrasi_hapus(jendela, monkeypatch):
    from penghubung import csi, jembatan
    monkeypatch.setattr(csi, "daftar_port", lambda: ["/dev/cu.usbserial-0001"])
    jendela.minta("/api/aktifkan", {})
    d = json.loads(jendela.minta("/api/sensor", {})[1])
    assert d["ok"] and d["porta"] == ["/dev/cu.usbserial-0001"] and d["sensor"] == [] and not d["latar_hidup"]
    assert not json.loads(jendela.minta("/api/sensor/tambah", {"nama": "", "port": "/dev/cu.usbserial-0001"})[1])["ok"]
    asing = json.loads(jendela.minta("/api/sensor/tambah", {"nama": "Kelas 7A", "port": "/etc/passwd"})[1])
    assert not asing["ok"] and "tidak terlihat" in asing["pesan"]           # hanya port yang terlihat di komputer ini
    ok = json.loads(jendela.minta("/api/sensor/tambah", {"nama": "Kelas 7A", "port": "/dev/cu.usbserial-0001"})[1])
    assert ok["ok"] and ok["nomor"] == 0
    d = json.loads(jendela.minta("/api/sensor", {})[1])
    assert d["porta"] == [] and d["sensor"][0]["nama"] == "Kelas 7A" and not d["sensor"][0]["dikalibrasi"]
    belum = json.loads(jendela.minta("/api/sensor/kalibrasi", {"nomor": 0})[1])
    assert not belum["ok"] and "belum membaca" in belum["pesan"]            # Penyambung latar belum menulis status
    jembatan.tulis_status([{"id": 0, "nama": "Kelas 7A", "tingkat": "belum_kalibrasi", "paket": 25, "dikalibrasi": False}])
    d = json.loads(jendela.minta("/api/sensor", {})[1])
    assert d["latar_hidup"] and d["sensor"][0]["paket"] == 25
    assert json.loads(jendela.minta("/api/sensor/kalibrasi", {"nomor": 0})[1])["ok"]
    assert jembatan.ambil_permintaan() == {"id": 0, "detik": jembatan.KALIBRASI_BAWAAN_S}
    jembatan.tulis_status([{"id": 0, "nama": "Kelas 7A", "tingkat": "tanpa_data", "paket": 0}])
    assert "belum mengirim data" in json.loads(jendela.minta("/api/sensor/kalibrasi", {"nomor": 0})[1])["pesan"]
    assert json.loads(jendela.minta("/api/sensor/hapus", {"nomor": 0})[1])["ok"]
    assert json.loads(jendela.minta("/api/sensor", {})[1])["sensor"] == []
    assert jendela.minta("/api/sensor", {}, token=False)[0] in (403, 404)


def test_jendela_status_latar_dan_nyalakan_ulang(jendela):
    from penghubung import jembatan
    assert not json.loads(jendela.minta("/api/mulai-ulang", {})[1])["ok"]         # belum tersambung ke akun
    jendela.minta("/api/aktifkan", {})
    assert json.loads(jendela.minta("/api/status")[1])["latar"] is False          # Penyambung latar belum menulis status
    jembatan.tulis_status([])
    assert json.loads(jendela.minta("/api/status")[1])["latar"] is True           # menulis status = menyala dan tersambung ke situs
    dipasang = []
    jendela.oto.pasang = lambda: dipasang.append(1)
    assert json.loads(jendela.minta("/api/mulai-ulang", {})[1])["ok"] and dipasang == [1]
    jendela.oto.pasang = lambda: (_ for _ in ()).throw(RuntimeError("gagal"))
    jendela.panel._proses = lambda *a, **k: (_ for _ in ()).throw(OSError("tidak bisa"))
    assert not json.loads(jendela.minta("/api/mulai-ulang", {})[1])["ok"]
    langsung = []
    jendela.panel._proses = lambda perintah, **k: langsung.append(perintah)
    r = json.loads(jendela.minta("/api/mulai-ulang", {})[1])                          # penjadwal gagal: dinyalakan langsung
    assert r["ok"] and langsung and langsung[0][1:] == ["-m", "penghubung", "jalan"]


# ---- video langsung di jendela Penyambung ----
class SumberPalsu:
    """Kamera tiruan: tiap pembacaan menghasilkan gambar baru (kecerahan naik), seperti video yang berjalan."""
    dibuka, ditutup = [], []

    def __init__(self, url):
        import numpy as np
        self.url, self.n, self.np = url, 0, np
        SumberPalsu.dibuka.append(url)

    def baca_baru(self, sejak):
        self.n += 1
        return (float(self.n), self.np.full((120, 160, 3), (self.n * 10) % 250, dtype=self.np.uint8))

    def tutup(self):
        SumberPalsu.ditutup.append(self.url)


def test_video_langsung_mengalir_berkali_kali_dan_menutup_kamera(tmp_path, monkeypatch):
    j = Jendela(tmp_path, monkeypatch)
    SumberPalsu.dibuka.clear(); SumberPalsu.ditutup.clear()
    j.panel._buka_sumber = SumberPalsu
    try:
        j.minta("/api/aktifkan", {})
        d = pm.inti.muat()
        pm.inti.tambah_kamera(d, "Lorong", "rtsp://admin:rahasia@192.168.1.64/stream")
        pm.inti.simpan(d)
        alamat = f"http://127.0.0.1:{j.port}/langsung?nomor=0&k={j.token}"
        assert j.minta("/langsung?nomor=0&k=salah")[0] == 403                    # tanpa token yang benar
        assert j.minta(f"/langsung?nomor=9&k={j.token}")[0] == 404               # kamera tidak ada
        r = urllib.request.urlopen(urllib.request.Request(alamat, headers={"Host": f"127.0.0.1:{j.port}"}), timeout=5)
        assert r.headers["Content-Type"].startswith("multipart/x-mixed-replace")
        isi = b""
        while isi.count(b"--frame") < 4:                                         # beberapa gambar berbeda, bukan satu cuplikan
            isi += r.read(2048)
        r.close()
        import time as waktu
        for _ in range(40):
            if SumberPalsu.ditutup:
                break
            waktu.sleep(0.1)
        assert SumberPalsu.dibuka == ["rtsp://admin:rahasia@192.168.1.64/stream"] and len(SumberPalsu.ditutup) == 1     # kamera dilepas setelah halaman ditutup
    finally:
        j.tutup()


# ---- akses dicabut dari situs ----
def test_jendela_jujur_saat_akses_dicabut_dan_boleh_diaktifkan_ulang(jendela):
    from penghubung import jembatan
    jendela.minta("/api/aktifkan", {})
    assert json.loads(jendela.minta("/api/status")[1])["tersambung"] is True
    jembatan.tulis_masalah("Penghubung ini tidak dikenal server atau akses sudah dicabut. Pasangkan lagi (pairing).")
    s = json.loads(jendela.minta("/api/status")[1])
    assert s["tersambung"] is False and "dicabut dari situs" in s["masalah"]            # tidak lagi mengaku tersambung
    jendela.aktivasi.write_text(json.dumps({"server": "https://sahabatsekolah.id", "kode": "WXYZ2345", "rahasia": "r2"}))
    assert json.loads(jendela.minta("/api/aktifkan", {})[1])["ok"]                      # paket baru menggantikan token lama yang dicabut
    s = json.loads(jendela.minta("/api/status")[1])
    assert s["tersambung"] is True and s["masalah"] == ""
    jembatan.tulis_masalah("lama")
    jembatan.tulis_status([])                                                           # latar menyala lagi: catatan lama diabaikan
    assert json.loads(jendela.minta("/api/status")[1])["masalah"] == ""


def test_penyambung_latar_mencatat_sebab_berhenti(tmp_path, monkeypatch):
    import asyncio
    from penghubung import inti, jembatan
    monkeypatch.setenv("SAHABAT_PENGHUBUNG_DIR", str(tmp_path / "d"))

    async def sesi(*a, **k):
        raise inti.Berhenti("Penghubung ini tidak dikenal server atau akses sudah dicabut. Pasangkan lagi (pairing).")
    monkeypatch.setattr(inti, "_sesi", sesi)
    konfig = {"server": "https://x.id", "token": "t", "kamera": [], "sensor": []}
    with pytest.raises(inti.Berhenti):
        asyncio.run(inti.jalankan(konfig, muat_ulang=lambda: konfig, log=lambda t: None))
    assert "dicabut" in jembatan.baca_masalah()


def test_jendela_menyalakan_latar_sendiri_bila_token_ada_tetapi_latar_mati(tmp_path, monkeypatch):
    from penghubung import jembatan
    j = Jendela(tmp_path, monkeypatch)
    try:
        jam = [1000.0]
        dijalankan = []
        j.panel._jam = lambda: jam[0]
        j.panel._awal = jam[0]
        j.panel._proses = lambda perintah, **k: dijalankan.append(perintah)
        j.minta("/api/aktifkan", {})
        jam[0] += 5
        j.minta("/api/status")
        assert dijalankan == []                                                          # baru sebentar: beri waktu penjadwal sistem
        jam[0] += 30
        s = json.loads(j.minta("/api/status")[1])
        assert len(dijalankan) == 1 and s["tersambung"] and s["latar"] is False         # dinyalakan langsung, sekali saja
        j.minta("/api/status")
        assert len(dijalankan) == 1
    finally:
        j.tutup()
    (tmp_path / "b").mkdir()
    j2 = Jendela(tmp_path / "b", monkeypatch)
    try:
        jam = [2000.0]
        dijalankan = []
        j2.panel._jam = lambda: jam[0]
        j2.panel._awal = jam[0]
        j2.panel._proses = lambda perintah, **k: dijalankan.append(perintah)
        j2.minta("/api/aktifkan", {})
        jembatan.tulis_status([])
        jam[0] += 60
        assert json.loads(j2.minta("/api/status")[1])["latar"] is True and dijalankan == []   # latar sudah hidup: tidak menjalankan dobel
    finally:
        j2.tutup()

"""Layanan HTTP cloud SAHABAT: akun, pairing perangkat, dan kejadian. Lapisan data ada di cloud/store.py.

Keamanan yang sengaja dipasang sejak awal (layanan ini menghadap internet dan kelak menerima gambar anak sekolah):
- pendaftaran sekolah butuh KODE UNDANGAN dari pemilik layanan; tanpa kode terpasang pendaftaran ditutup;
- semua titik masuk tanpa login dibatasi lajunya per alamat (masuk, daftar, pairing);
- isi permintaan dibatasi ukurannya, dan jawaban tidak pernah di-cache;
- pesan galat tidak membedakan "email tidak ada" dari "sandi salah";
- sekolah tidak pernah dikirim lewat permintaan: selalu diambil dari token.
"""
from __future__ import annotations

import csv
import hmac
import io
import os
import re
import shutil
import time
from collections import defaultdict, deque
from typing import Callable

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from .aktivitas import selisih_zona
from .store import PAIRING_S, SESI_S, CloudError, Toko, zona_sah

MAKS_ISI_BYTE = 64 * 1024
MAKS_FOTO_BYTE = 4 * 1024 * 1024                              # unggah foto wajah (superadmin), satu foto per permintaan
_JALUR_FOTO = re.compile(r"^/api/super/wajah/\d+/foto$")
COOKIE_SESI = "sahabat_sesi"


class Pembatas:
    """Jendela geser sederhana: paling banyak `maks` kejadian per `detik` untuk tiap kunci."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def boleh(self, kunci: str, maks: int, detik: float) -> bool:
        now = self._clock()
        q = self._hits[kunci]
        while q and now - q[0] > detik:
            q.popleft()
        if len(q) >= maks:
            return False
        q.append(now)
        if len(self._hits) > 10_000:                      # kunci lama dibuang supaya memori tidak membengkak
            for k in [k for k, v in self._hits.items() if not v or now - v[-1] > detik]:
                del self._hits[k]
        return True


def _err(pesan: str, status: int = 400) -> JSONResponse:
    return JSONResponse({"ok": False, "error": pesan}, status_code=status)


def create_app(toko: Toko, kode_daftar: str | None = None, percaya_proxy: bool = False,
               pembatas: Pembatas | None = None, pemberi=None, ai_cloud=None, wajah=None) -> FastAPI:
    """percaya_proxy: baca alamat klien dari X-Forwarded-For (HANYA bila di belakang proxy Anda sendiri)."""
    app = FastAPI(title="SAHABAT Cloud", docs_url=None, redoc_url=None, openapi_url=None)
    batas = pembatas or Pembatas()
    app.state.ai_cloud = ai_cloud                             # cloud.ai_cloud.AiCloud atau None (kunci layanan pemeriksa belum dipasang)
    app.state.ruview = None                                   # cloud.ruview.RelayRuView atau None (diisi __main__)
    app.state.pemberi = pemberi                               # cloud.notifikasi.Pemberi atau None (WhatsApp belum dipasang)
    app.state.wajah = wajah                                   # cloud.wajah.LayananWajah atau None

    def alamat(request: Request) -> str:
        if percaya_proxy:
            maju = request.headers.get("x-forwarded-for", "")
            if maju:
                return maju.split(",")[-1].strip()[:64]          # entri terakhir = yang ditambahkan proxy kita
        return request.client.host if request.client else "?"

    @app.middleware("http")
    async def pengaman(request: Request, call_next):
        try:
            maks = MAKS_FOTO_BYTE if request.method == "POST" and _JALUR_FOTO.match(request.url.path) else MAKS_ISI_BYTE
            if int(request.headers.get("content-length", "0")) > maks:
                return _err("Isi permintaan terlalu besar.", 413)
        except ValueError:
            return _err("Content-Length tidak valid.", 400)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    async def isi(request: Request) -> dict:
        try:
            body = await request.json()
        except ValueError:
            return {}
        return body if isinstance(body, dict) else {}

    def token_dari(request: Request) -> str:
        auth = request.headers.get("authorization", "")
        return auth[7:].strip() if auth.lower().startswith("bearer ") else ""

    def pengguna_dari(request: Request) -> dict | None:
        return toko.pengguna_dari_token(token_dari(request))

    def perangkat_dari(request: Request) -> dict | None:
        return toko.perangkat_dari_token(token_dari(request))

    def catat(request: Request, p: dict | None, aksi: str, rincian: str = "") -> None:
        """Satu baris di log aktivitas superadmin: siapa, apa, dan dari mana (alamat IP dan User-Agent)."""
        toko.aktivitas.catat(aksi, p, None, "", rincian, alamat(request), request.headers.get("user-agent", ""))

    @app.post("/api/daftar")
    async def daftar(request: Request):
        if not kode_daftar:
            return _err("Pendaftaran sedang ditutup.", 403)
        if not batas.boleh("daftar:" + alamat(request), 5, 3600):
            return _err("Terlalu banyak percobaan. Coba lagi nanti.", 429)
        body = await isi(request)
        undangan = body.get("undangan")
        if not isinstance(undangan, str) or not hmac.compare_digest(undangan.encode(), kode_daftar.encode()):
            return _err("Kode undangan salah.", 403)
        try:
            baru = toko.daftar_sekolah(body.get("sekolah"), body.get("email"), body.get("sandi"))
        except CloudError as exc:
            return _err(str(exc))
        toko.aktivitas.catat("daftar_sekolah", None, baru["sekolah_id"], str(body.get("email", "")).strip().lower()[:254],
                             str(body.get("sekolah", ""))[:80], alamat(request), request.headers.get("user-agent", ""))
        return JSONResponse({"ok": True}, status_code=201)

    @app.post("/api/masuk")
    async def masuk(request: Request):
        body = await isi(request)
        email = str(body.get("email", "")).strip().lower()[:254]
        if not (batas.boleh("masuk-ip:" + alamat(request), 20, 600) and batas.boleh("masuk-akun:" + email, 8, 600)):
            return _err("Terlalu banyak percobaan. Coba lagi nanti.", 429)
        token = toko.masuk(email, body.get("sandi"), alamat(request), request.headers.get("user-agent", ""))
        if token is None:
            return _err("Email atau kata sandi salah.", 401)
        respons = JSONResponse({"ok": True, "token": token})
        # Cookie sesi hanya untuk endpoint Riwayat (gambar klip dimuat lewat <img>, yang tidak bisa membawa header token).
        # HttpOnly: tidak terbaca skrip; SameSite=Strict: tidak ikut terkirim dari situs lain.
        https = request.url.scheme == "https" or (percaya_proxy and request.headers.get("x-forwarded-proto", "") == "https")
        respons.set_cookie(COOKIE_SESI, token, max_age=SESI_S, httponly=True, secure=https, samesite="strict", path="/")
        return respons

    @app.post("/api/keluar")
    async def keluar(request: Request):
        token = token_dari(request) or request.cookies.get(COOKIE_SESI, "")
        p = toko.pengguna_dari_token(token)
        if p is not None:
            catat(request, p, "keluar")
        toko.keluar(token)
        respons = JSONResponse({"ok": True})
        respons.delete_cookie(COOKIE_SESI, path="/")
        return respons

    @app.get("/api/saya")
    async def saya(request: Request):
        p = pengguna_dari(request)
        if p is None:
            return _err("Belum masuk.", 401)
        grup = [{"id": sid, "nama": toko.nama_akun(sid)} for sid in toko.lingkup(p["sekolah_id"])[1:]]
        return {"ok": True, "email": p["email"], "nama": p["nama"], "peran": p["peran"], "sekolah": p["sekolah"], "super": p["super"],
                "tingkat": "superadmin" if p["super"] else ("admin_sekolah" if p["peran"] == "admin" else "guru"), "grup_anggota": grup}

    @app.post("/api/saya/sandi")
    async def saya_sandi(request: Request):
        """Siapa pun mengganti kata sandinya sendiri (perlu sandi lama). Perangkat lain yang memakai akun ini harus masuk ulang."""
        p = pengguna_dari(request)
        if p is None:
            return _err("Belum masuk.", 401)
        if not batas.boleh(f"sandi-sendiri:{p['id']}", 5, 600):
            return _err("Terlalu banyak percobaan. Coba lagi nanti.", 429)
        body = await isi(request)
        token = token_dari(request) or request.cookies.get(COOKIE_SESI, "")
        try:
            toko.kelola.ganti_sandi_sendiri(p["id"], body.get("lama"), body.get("baru"), toko.hash_token(token))
        except CloudError as exc:
            return _err(str(exc))
        catat(request, p, "sandi_sendiri")
        return {"ok": True}

    @app.post("/api/pairing/mulai")
    async def pairing_mulai(request: Request):
        if not batas.boleh("pairing-mulai:" + alamat(request), 10, 600):
            return _err("Terlalu banyak percobaan. Coba lagi nanti.", 429)
        body = await isi(request)
        try:
            kode, rahasia = toko.pairing_mulai(body.get("nama", ""))
        except CloudError as exc:
            return _err(str(exc))
        return {"ok": True, "kode": kode, "rahasia": rahasia, "berlaku_s": PAIRING_S}

    @app.post("/api/pairing/klaim")
    async def pairing_klaim(request: Request):
        p = pengguna_dari(request)
        if p is None:
            return _err("Belum masuk.", 401)
        if not batas.boleh(f"klaim:{p['id']}", 5, 60):          # menebak kode orang lain harus mahal
            return _err("Terlalu banyak percobaan. Coba lagi sebentar.", 429)
        body = await isi(request)
        try:
            nama = toko.pairing_klaim(p, body.get("kode"))
        except CloudError as exc:
            return _err(str(exc), 404)
        catat(request, p, "perangkat_pasang", nama)
        return {"ok": True, "perangkat": nama}

    @app.post("/api/pairing/cek")
    async def pairing_cek(request: Request):
        body = await isi(request)
        kode = str(body.get("kode", ""))[:32]
        if not batas.boleh("cek:" + kode, 60, 600):
            return _err("Terlalu banyak percobaan.", 429)
        try:
            hasil = toko.pairing_cek(kode, body.get("rahasia"))
        except CloudError as exc:
            return _err(str(exc), 403)
        return {"ok": True, **hasil}

    @app.post("/api/agen/kejadian")
    async def agen_kejadian(request: Request):
        dev = perangkat_dari(request)
        if dev is None:
            return _err("Perangkat tidak dikenal atau sudah dicabut.", 401)
        if not batas.boleh(f"kejadian:{dev['id']}", 120, 60):
            return _err("Terlalu banyak kejadian dalam semenit.", 429)
        try:
            baru = toko.simpan_kejadian(dev, await isi(request))
        except CloudError as exc:
            return _err(str(exc))
        return {"ok": True, "baru": baru}

    @app.get("/api/kejadian")
    async def kejadian(request: Request, limit: int = 100):
        p = pengguna_dari(request)
        if p is None:
            return _err("Belum masuk.", 401)
        return {"ok": True, "kejadian": toko.daftar_kejadian(p["sekolah_id"], limit)}

    @app.get("/api/perangkat")
    async def perangkat(request: Request):
        p = pengguna_dari(request)
        if p is None:
            return _err("Belum masuk.", 401)
        return {"ok": True, "perangkat": toko.daftar_perangkat(p["sekolah_id"])}

    @app.post("/api/perangkat/{perangkat_id}/cabut")
    async def cabut(perangkat_id: int, request: Request):
        p = pengguna_dari(request)
        if p is None:
            return _err("Belum masuk.", 401)
        if p["peran"] != "admin":
            return _err("Hanya admin sekolah yang boleh mencabut perangkat.", 403)
        if not toko.cabut_perangkat(p["sekolah_id"], perangkat_id):
            return _err("Perangkat tidak ditemukan.", 404)
        catat(request, p, "perangkat_cabut", f"perangkat {perangkat_id}")
        return {"ok": True}

    @app.get("/api/sekolah")
    async def sekolah(request: Request):
        p = pengguna_dari(request)
        if p is None:
            return _err("Belum masuk.", 401)
        ai = app.state.ai_cloud
        kuota = None if ai is None or ai.batas.maks_sekolah >= 10 ** 9 else {      # tanpa batas: tidak ada angka sisa
            "maks": ai.batas.maks_sekolah, "sisa": max(0, ai.batas.maks_sekolah - ai.batas.terpakai(p["sekolah_id"]))}
        relay = app.state.ruview
        tautan = relay.url if relay is not None and relay.url and relay.boleh(p["sekolah_id"]) and p["peran"] == "admin" else ""
        return {"ok": True, **toko.sekolah(p["sekolah_id"]), "ai_tersedia": ai is not None, "ai_kuota": kuota,
                "ruview_url": tautan}                           # tombol dasbor RuView hanya untuk admin sekolah yang relay-nya menyala

    @app.post("/api/sekolah/alarm")
    async def sekolah_alarm(request: Request):
        """Hanya admin. otomatis=true: alarm kembali normal sendiri setelah 5 detik; false (bawaan): alarm ditahan sampai guru menekan
        "Sudah diperiksa" atau Spasi."""
        p = pengguna_dari(request)
        if p is None:
            return _err("Belum masuk.", 401)
        if p["peran"] != "admin":
            return _err("Hanya admin sekolah yang boleh mengubah pengaturan.", 403)
        body = await isi(request)
        try:
            hasil = toko.atur_alarm(p["sekolah_id"], body.get("otomatis"))
            catat(request, p, "sekolah_alarm", "otomatis" if body.get("otomatis") else "ditahan")
            return {"ok": True, **hasil}
        except CloudError as exc:
            return _err(str(exc))

    @app.post("/api/sekolah/regional")
    async def sekolah_regional(request: Request):
        """Hanya admin. Bahasa sekolah (pesan WhatsApp, pengenal ucapan, daftar kata kasar) dan zona waktu (jam di pesan WhatsApp)."""
        p = pengguna_dari(request)
        if p is None:
            return _err("Belum masuk.", 401)
        if p["peran"] != "admin" and not p["super"]:
            return _err("Hanya admin sekolah yang boleh mengubah pengaturan.", 403)
        body = await isi(request)
        try:
            hasil = toko.atur_regional(p["sekolah_id"], body.get("bahasa"), body.get("zona_waktu"))
        except CloudError as exc:
            return _err(str(exc))
        catat(request, p, "sekolah_regional", f"{hasil['bahasa']}, {hasil['zona_waktu']}")
        return {"ok": True, **hasil}

    @app.post("/api/sekolah/suara")
    async def sekolah_suara(request: Request):
        """Hanya admin. Perekaman suara di sekitar kata kasar (untuk didengar saat klip diputar ulang). Menyalakan butuh persetujuan
        orang tua yang menyebut suara, dan butuh Simpan klip aktif. Mematikan tidak butuh apa-apa."""
        p = pengguna_dari(request)
        if p is None:
            return _err("Belum masuk.", 401)
        if p["peran"] != "admin":
            return _err("Hanya admin sekolah yang boleh mengubah pengaturan.", 403)
        body = await isi(request)
        aktif = body.get("aktif")
        if not isinstance(aktif, bool):
            return _err("aktif harus true atau false.")
        if aktif:
            if body.get("setuju_orang_tua") is not True:
                return _err("Merekam suara butuh pernyataan bahwa orang tua siswa sudah menyetujui.", 400)
            if not toko.sekolah(p["sekolah_id"])["unggah_klip"]:
                return _err("Nyalakan Simpan klip dulu: suara disimpan bersama klip kejadian.", 400)
        catat(request, p, "sekolah_suara", "nyala" if aktif else "mati")
        return {"ok": True, **toko.atur_suara(p["sekolah_id"], aktif)}

    @app.post("/api/sekolah/ai")
    async def sekolah_ai(request: Request):
        """Hanya admin. Menyalakan pemeriksa kedua: gambar (kepala sudah dipikselkan) dikirim ke mitra pemrosesan sistem kami, jadi
        butuh pernyataan persetujuan orang tua, dan butuh Simpan klip aktif (Pemeriksa memakai frame klip). Pemeriksa hanya mencatat pendapat."""
        p = pengguna_dari(request)
        if p is None:
            return _err("Belum masuk.", 401)
        if p["peran"] != "admin":
            return _err("Hanya admin sekolah yang boleh mengubah pengaturan.", 403)
        body = await isi(request)
        aktif = body.get("aktif")
        if not isinstance(aktif, bool):
            return _err("aktif harus true atau false.")
        if aktif:
            if app.state.ai_cloud is None:
                return _err("Pemeriksa belum dipasang di server (kunci API belum diatur).", 503)
            if body.get("setuju_orang_tua") is not True:
                return _err("Mengirim gambar ke mitra pemrosesan butuh pernyataan bahwa orang tua siswa sudah menyetujui.", 400)
            if not toko.sekolah(p["sekolah_id"])["unggah_klip"]:
                return _err("Nyalakan Simpan klip dulu: pemeriksa memakai frame klip kejadian.", 400)
        catat(request, p, "sekolah_pemeriksa", "nyala" if aktif else "mati")
        return {"ok": True, **toko.atur_ai(p["sekolah_id"], aktif), "ai_tersedia": app.state.ai_cloud is not None}

    @app.post("/api/sekolah/pengaturan")
    async def sekolah_atur(request: Request):
        """Hanya admin. Menyalakan simpan klip atau mematikan penyamaran wajah butuh pernyataan persetujuan orang tua."""
        p = pengguna_dari(request)
        if p is None:
            return _err("Belum masuk.", 401)
        if p["peran"] != "admin":
            return _err("Hanya admin sekolah yang boleh mengubah pengaturan.", 403)
        body = await isi(request)
        sekarang = toko.sekolah(p["sekolah_id"])
        menyalakan = body.get("unggah_klip") is True and not sekarang["unggah_klip"]
        membuka_wajah = body.get("samarkan_klip") is False and sekarang["samarkan_klip"]
        if (menyalakan or membuka_wajah) and body.get("setuju_orang_tua") is not True:
            return _err("Menyimpan klip atau menampilkan wajah butuh pernyataan bahwa orang tua siswa sudah menyetujui.", 400)
        try:
            hasil = toko.atur_sekolah(p["sekolah_id"], body.get("unggah_klip"), body.get("samarkan_klip"),
                                      body.get("retensi_hari"))
        except CloudError as exc:
            return _err(str(exc))
        catat(request, p, "sekolah_pengaturan", f"simpan klip {'ya' if hasil['unggah_klip'] else 'tidak'}, {hasil['retensi_hari']} hari")
        return {"ok": True, **hasil}

    @app.get("/api/sekolah/wa")
    async def wa_baca(request: Request):
        p = pengguna_dari(request)
        if p is None:
            return _err("Belum masuk.", 401)
        return {"ok": True, **toko.wa(p["sekolah_id"]), "tersedia": bool(app.state.pemberi and app.state.pemberi.tersedia)}

    @app.post("/api/sekolah/wa")
    async def wa_atur(request: Request):
        """Hanya admin. Nomor penerima notifikasi WhatsApp; token Fonnte ada di server dan tidak pernah lewat sini."""
        p = pengguna_dari(request)
        if p is None:
            return _err("Belum masuk.", 401)
        if p["peran"] != "admin":
            return _err("Hanya admin sekolah yang boleh mengubah notifikasi.", 403)
        body = await isi(request)
        try:
            hasil = toko.atur_wa(p["sekolah_id"], body.get("nomor"), body.get("aktif"))
        except CloudError as exc:
            return _err(str(exc))
        catat(request, p, "sekolah_wa")
        return {"ok": True, **hasil, "tersedia": bool(app.state.pemberi and app.state.pemberi.tersedia)}

    @app.post("/api/sekolah/wa/tes")
    async def wa_tes(request: Request):
        p = pengguna_dari(request)
        if p is None:
            return _err("Belum masuk.", 401)
        if p["peran"] != "admin":
            return _err("Hanya admin sekolah yang boleh mengirim tes.", 403)
        if not batas.boleh(f"wa-tes:{p['sekolah_id']}", 3, 600):          # tes memakai kuota Fonnte milik pemilik layanan
            return _err("Terlalu banyak tes. Coba lagi beberapa menit lagi.", 429)
        if app.state.pemberi is None:
            return _err("Notifikasi WhatsApp belum dipasang di server (SAHABAT_FONNTE_TOKEN).", 503)
        ok, ket = await run_in_threadpool(app.state.pemberi.tes, p["sekolah_id"])
        catat(request, p, "sekolah_wa_tes", "terkirim" if ok else "gagal")
        return {"ok": True, "terkirim": ok, "keterangan": ket} if ok or ket else {"ok": True, "terkirim": False, "keterangan": "Gagal."}

    # ---------------------------------------------------------------- pengguna satu sekolah
    # Tiga tingkat saja: superadmin (semua), admin sekolah (semua di sekolahnya, termasuk akun admin dan guru), guru (hanya membuka:
    # melihat kamera dan Riwayat, memeriksa alarm; tidak mengubah pengaturan, perangkat, atau pengguna).
    def admin_dari(request: Request):
        p = pengguna_dari(request)
        if p is None:
            return None, _err("Belum masuk.", 401)
        if p["peran"] != "admin" and not p["super"]:
            return None, _err("Hanya admin sekolah yang boleh mengelola pengguna.", 403)
        return p, None

    def tanpa_super(daftar: list[dict]) -> list[dict]:
        return [u for u in daftar if not u["super"]]

    async def tambah_pengguna(request: Request, p: dict, sekolah_id: int | None):
        body = await isi(request)
        sid = body.get("sekolah_id") if sekolah_id is None else sekolah_id
        if isinstance(sid, bool) or not isinstance(sid, int):
            return _err("Pilih akun sekolah.")
        if not batas.boleh(f"tambah-pengguna:{p['id']}", 30, 600):
            return _err("Terlalu banyak percobaan. Coba lagi nanti.", 429)
        try:
            baru = toko.kelola.tambah_pengguna(sid, body.get("email"), body.get("nama"), body.get("sandi"), body.get("peran") or "guru")
        except CloudError as exc:
            return _err(str(exc))
        catat(request, p, "pengguna_tambah", f"{baru['email']} ({baru['peran']})")
        return JSONResponse({"ok": True, "baru": baru["id"]}, status_code=201)

    async def ubah_pengguna(request: Request, p: dict, pid: int, sekolah_id: int | None):
        body = await isi(request)
        if pid == p["id"] and (body.get("aktif") is not None or body.get("peran") is not None or body.get("pindah_ke") is not None):
            return _err("Anda tidak bisa mengubah peran atau status akun Anda sendiri.")
        try:
            o = toko.kelola.ubah_pengguna(pid, sekolah_id, body.get("nama"), body.get("email"), body.get("peran"), body.get("aktif"),
                                          body.get("pindah_ke") if sekolah_id is None else None)
        except CloudError as exc:
            return _err(str(exc))
        ket = ", ".join(k for k in ("nama", "email", "peran", "aktif", "pindah_ke") if body.get(k) is not None)
        catat(request, p, "pengguna_ubah", f"{o['email']}: {ket}")
        return {"ok": True}

    async def sandi_pengguna(request: Request, p: dict, pid: int, sekolah_id: int | None):
        body = await isi(request)
        try:
            toko.kelola.atur_sandi_pengguna(pid, body.get("sandi"), sekolah_id)
        except CloudError as exc:
            return _err(str(exc))
        catat(request, p, "pengguna_sandi", f"pengguna {pid}")
        return {"ok": True}

    async def hapus_pengguna(request: Request, p: dict, pid: int, sekolah_id: int | None):
        if pid == p["id"]:
            return _err("Anda tidak bisa menghapus akun Anda sendiri.")
        try:
            o = toko.kelola.hapus_pengguna(pid, sekolah_id)
        except CloudError as exc:
            return _err(str(exc))
        catat(request, p, "pengguna_hapus", o["email"])
        return {"ok": True}

    @app.get("/api/pengguna")
    async def pengguna_daftar(request: Request):
        p, galat = admin_dari(request)
        return galat or {"ok": True, "pengguna": tanpa_super(toko.kelola.daftar_pengguna(p["sekolah_id"])), "saya": p["id"]}

    @app.post("/api/pengguna")
    async def pengguna_tambah(request: Request):
        p, galat = admin_dari(request)
        return galat or await tambah_pengguna(request, p, p["sekolah_id"])

    @app.post("/api/pengguna/{pid}/ubah")
    async def pengguna_ubah(pid: int, request: Request):
        p, galat = admin_dari(request)
        return galat or await ubah_pengguna(request, p, pid, p["sekolah_id"])

    @app.post("/api/pengguna/{pid}/sandi")
    async def pengguna_sandi(pid: int, request: Request):
        p, galat = admin_dari(request)
        return galat or await sandi_pengguna(request, p, pid, p["sekolah_id"])

    @app.post("/api/pengguna/{pid}/hapus")
    async def pengguna_hapus(pid: int, request: Request):
        p, galat = admin_dari(request)
        return galat or await hapus_pengguna(request, p, pid, p["sekolah_id"])

    # ---------------------------------------------------------------- superadmin
    # Superadmin ditetapkan dari baris perintah di server (python -m cloud.admin superadmin EMAIL), tidak pernah lewat web.
    def superadmin_dari(request: Request):
        p = pengguna_dari(request)
        if p is None:
            return None, _err("Belum masuk.", 401)
        if not p["super"]:
            return None, _err("Hanya superadmin.", 403)
        return p, None

    def ringkas_super() -> dict:
        hub = getattr(app.state, "hub", None)
        akun = toko.daftar_akun()
        for a in akun:
            a["kamera_aktif"] = len(hub.snapshot(a["id"])) if hub is not None else 0
        return {"ok": True, "akun": akun, "grup": toko.daftar_grup(), "ai": ringkas_ai()}

    def ringkas_ai() -> dict:
        """Penyedia pemeriksa (tanpa kunci), kecocokan model kita dengan pemeriksa 1 dan 7 hari terakhir, dan ukuran bahan latih."""
        ai = app.state.ai_cloud
        if ai is None:
            return {"tersedia": False}
        sekarang = toko._now()
        latih = ai.data_latih.jumlah_berkas() if getattr(ai, "data_latih", None) is not None else {"berkas": 0, "byte": 0}
        return {"tersedia": True, "penyedia": ai.router.status(), "hari": toko.ringkasan_ai(sekarang - 86400),
                "pekan": toko.ringkasan_ai(sekarang - 7 * 86400), "latih": latih}

    @app.get("/api/super")
    async def super_ringkas(request: Request):
        p, galat = superadmin_dari(request)
        return galat or ringkas_super()

    @app.post("/api/super/akun")
    async def super_buat_akun(request: Request):
        """Membuat akun sekolah baru beserta admin pertamanya (tanpa kode undangan)."""
        p, galat = superadmin_dari(request)
        if galat:
            return galat
        body = await isi(request)
        try:
            baru = toko.daftar_sekolah(body.get("nama"), body.get("email"), body.get("sandi"))
            if body.get("grup_id") is not None:
                toko.atur_grup_akun(baru["sekolah_id"], body.get("grup_id"))
        except CloudError as exc:
            return _err(str(exc))
        catat(request, p, "akun_buat", f"{str(body.get('nama'))[:80]} ({str(body.get('email')).lower()[:120]})")
        return {**ringkas_super(), "baru": baru["sekolah_id"]}

    @app.post("/api/super/akun/{sekolah_id}/sandi")
    async def super_sandi(sekolah_id: int, request: Request):
        p, galat = superadmin_dari(request)
        if galat:
            return galat
        body = await isi(request)
        try:
            toko.atur_sandi(sekolah_id, body.get("sandi"))
        except CloudError as exc:
            return _err(str(exc))
        catat(request, p, "akun_sandi", f"akun {sekolah_id}")
        return {"ok": True}

    @app.post("/api/super/akun/{sekolah_id}/grup")
    async def super_akun_grup(sekolah_id: int, request: Request):
        """{grup_id: angka | null}: masukkan akun ke grup, atau keluarkan (null)."""
        p, galat = superadmin_dari(request)
        if galat:
            return galat
        body = await isi(request)
        try:
            toko.atur_grup_akun(sekolah_id, body.get("grup_id"))
        except CloudError as exc:
            return _err(str(exc))
        catat(request, p, "akun_grup", f"akun {sekolah_id} -> grup {body.get('grup_id')}")
        return ringkas_super()

    @app.post("/api/super/akun/{sekolah_id}/regional")
    async def super_akun_regional(sekolah_id: int, request: Request):
        """{bahasa?, zona_waktu?}: bahasa dan zona waktu akun ini."""
        p, galat = superadmin_dari(request)
        if galat:
            return galat
        body = await isi(request)
        try:
            toko.atur_regional(sekolah_id, body.get("bahasa"), body.get("zona_waktu"))
        except CloudError as exc:
            return _err(str(exc))
        catat(request, p, "akun_regional", f"akun {sekolah_id}: {body.get('bahasa') or ''} {body.get('zona_waktu') or ''}".strip())
        return ringkas_super()

    @app.post("/api/super/akun/{sekolah_id}/ai")
    async def super_akun_ai(sekolah_id: int, request: Request):
        """{mode: penuh | ragu | catat}: cara pemeriksa dipakai akun ini. Berlaku langsung di kamera yang sedang menyala."""
        p, galat = superadmin_dari(request)
        if galat:
            return galat
        body = await isi(request)
        try:
            toko.atur_ai_mode(sekolah_id, body.get("mode"))
        except CloudError as exc:
            return _err(str(exc))
        catat(request, p, "akun_pemeriksa", f"akun {sekolah_id}: {body.get('mode')}")
        return ringkas_super()

    # ---- data wajah (pengenalan wajah): hanya superadmin yang mengisi; persetujuan diurus sekolah ----
    def layanan_wajah():
        wj = app.state.wajah
        if wj is None:
            return None, _err("Pengenalan wajah hanya ada di server dengan pemrosesan kamera.", 404)
        return wj, None

    @app.get("/api/super/wajah")
    async def super_wajah(request: Request, akun: int = 0):
        p, galat = superadmin_dari(request)
        if galat:
            return galat
        wj, galat = layanan_wajah()
        if galat:
            return galat
        return {"ok": True, "tersedia": wj.tersedia, "orang": await run_in_threadpool(wj.daftar, akun)}

    @app.post("/api/super/wajah")
    async def super_wajah_tambah(request: Request):
        """{akun, nama, kelas}: orang baru (tanpa foto). Foto diunggah sesudahnya satu per satu."""
        p, galat = superadmin_dari(request)
        if galat:
            return galat
        wj, galat = layanan_wajah()
        if galat:
            return galat
        body = await isi(request)
        akun = body.get("akun")
        if not isinstance(akun, int) or isinstance(akun, bool):
            return _err("Pilih akun.")
        try:
            orang = await run_in_threadpool(wj.tambah_orang, akun, body.get("nama"), body.get("kelas"))
        except CloudError as exc:
            return _err(str(exc))
        catat(request, p, "wajah_tambah", f"akun {akun}")
        return {"ok": True, "orang": orang}

    @app.post("/api/super/wajah/{orang_id}/foto")
    async def super_wajah_foto(orang_id: int, request: Request):
        """Isi permintaan = berkas JPEG/PNG satu foto. Foto yang tidak layak ditolak dengan alasannya (tidak disimpan)."""
        p, galat = superadmin_dari(request)
        if galat:
            return galat
        wj, galat = layanan_wajah()
        if galat:
            return galat
        data = bytearray()
        async for potong in request.stream():
            data += potong
            if len(data) > MAKS_FOTO_BYTE:
                return _err("Foto terlalu besar (paling besar 4 MB).", 413)
        try:
            orang = await run_in_threadpool(wj.tambah_foto, orang_id, bytes(data))
        except CloudError as exc:
            return _err(str(exc))
        return {"ok": True, "orang": orang}

    @app.get("/api/super/wajah/{orang_id}/foto/{n}")
    async def super_wajah_lihat(orang_id: int, n: int, request: Request):
        p, galat = superadmin_dari(request)
        if galat:
            return galat
        wj, galat = layanan_wajah()
        if galat:
            return galat
        data = await run_in_threadpool(wj.foto, orang_id, n)
        if data is None:
            return _err("Foto tidak ditemukan.", 404)
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.post("/api/super/wajah/{orang_id}/hapus")
    async def super_wajah_hapus(orang_id: int, request: Request):
        p, galat = superadmin_dari(request)
        if galat:
            return galat
        wj, galat = layanan_wajah()
        if galat:
            return galat
        if not await run_in_threadpool(wj.hapus_orang, orang_id):
            return _err("Orang tidak ditemukan.", 404)
        catat(request, p, "wajah_hapus", f"orang {orang_id}")
        return {"ok": True}

    # ---------------------------------------------------------------- belajar di latar (model kekerasan)
    def _ringkas_versi(m: dict) -> dict:
        skor = m.get("skor") or {}
        return {"versi": m.get("versi"), "dibuat": m.get("dibuat"), "sumber": (m.get("asal") or {}).get("sumber") or "",
                "lolos": bool(skor.get("lolos")), "data": skor.get("data") or {}, "gerbang": skor.get("gerbang") or {},
                "alasan": skor.get("alasan") or [], "catatan": m.get("catatan") or ""}

    def keadaan_belajar() -> dict:
        from sahabat import paket_model as pm
        from .belajar import NAMA_BEKAL, baca_status, folder_bekal
        folder, jadwal = app.state.folder_model, app.state.belajar
        versi = [_ringkas_versi(m) for m in pm.daftar(folder)][-20:]
        return {"ok": True, "tersedia": True, "status": baca_status(folder), "aktif": pm.aktif(folder),
                "versi": list(reversed(versi)), "bekal": (folder_bekal(folder.parent) / NAMA_BEKAL).is_file(),
                "berjalan": jadwal.berjalan, "berikutnya": jadwal.berikutnya}

    def belajar_siap():
        if getattr(app.state, "belajar", None) is None or getattr(app.state, "folder_model", None) is None:
            return _err("Belajar di latar hanya ada di server pemroses kamera.", 404)
        return None

    @app.get("/api/super/belajar")
    async def super_belajar(request: Request):
        p, galat = superadmin_dari(request)
        if galat:
            return galat
        if getattr(app.state, "belajar", None) is None:
            return {"ok": True, "tersedia": False}
        return await run_in_threadpool(keadaan_belajar)

    @app.post("/api/super/belajar/latih")
    async def super_belajar_latih(request: Request):
        p, galat = superadmin_dari(request)
        if galat:
            return galat
        if (galat := belajar_siap()):
            return galat
        if not app.state.belajar.minta_sekarang():
            return _err("Latih sedang berjalan.", 409)
        catat(request, p, "model_latih")
        return {"ok": True}

    def _pasang_versi(nomor: int | None) -> dict:
        from sahabat import paket_model as pm
        from .belajar import kunci_folder
        folder = app.state.folder_model
        with kunci_folder(folder):
            if nomor is None:
                meta = pm.kembali(folder)
            else:
                meta = next((m for m in pm.daftar(folder) if m["versi"] == nomor), None)
                if meta is None:
                    raise pm.PaketError("Versi tidak ada.")
                if (meta.get("asal") or {}).get("sumber") == "belajar" and not (meta.get("skor") or {}).get("lolos"):
                    raise pm.PaketError("Versi ini tidak lolos gerbang, jadi tidak bisa dipasang.")
                meta = pm.pasang(folder, nomor)
        n = app.state.ganti_model_semua() if callable(getattr(app.state, "ganti_model_semua", None)) else 0
        return {"ok": True, "versi": meta["versi"], "kamera": n}

    @app.post("/api/super/belajar/pasang")
    async def super_belajar_pasang(request: Request):
        """{versi}: pasang versi itu (hasil belajar hanya bila lolos gerbang). Kamera berjalan langsung memakainya."""
        p, galat = superadmin_dari(request)
        if galat:
            return galat
        if (galat := belajar_siap()):
            return galat
        nomor = (await isi(request)).get("versi")
        if not isinstance(nomor, int) or isinstance(nomor, bool):
            return _err("Pilih versi.")
        from sahabat.paket_model import PaketError
        from .belajar import BelajarError
        try:
            hasil = await run_in_threadpool(_pasang_versi, nomor)
        except (PaketError, BelajarError) as e:
            return _err(str(e))
        catat(request, p, "model_pasang", f"versi {nomor}")
        return hasil

    @app.post("/api/super/belajar/kembali")
    async def super_belajar_kembali(request: Request):
        p, galat = superadmin_dari(request)
        if galat:
            return galat
        if (galat := belajar_siap()):
            return galat
        from sahabat.paket_model import PaketError
        from .belajar import BelajarError
        try:
            hasil = await run_in_threadpool(_pasang_versi, None)
        except (PaketError, BelajarError) as e:
            return _err(str(e))
        catat(request, p, "model_kembali")
        return hasil

    @app.post("/api/super/grup")
    async def super_buat_grup(request: Request):
        p, galat = superadmin_dari(request)
        if galat:
            return galat
        body = await isi(request)
        try:
            toko.buat_grup(body.get("nama"))
        except CloudError as exc:
            return _err(str(exc))
        catat(request, p, "grup_buat", str(body.get("nama"))[:60])
        return ringkas_super()

    @app.post("/api/super/grup/{grup_id}/hapus")
    async def super_hapus_grup(grup_id: int, request: Request):
        p, galat = superadmin_dari(request)
        if galat:
            return galat
        if not toko.hapus_grup(grup_id):
            return _err("Grup tidak ditemukan.", 404)
        catat(request, p, "grup_hapus", f"grup {grup_id}")
        return ringkas_super()

    @app.get("/api/penyambung.zip")
    async def penyambung_zip(request: Request, sistem: str = "windows"):
        """Paket Penyambung (windows, mac, atau linux) siap pasang. Alamat situs ini dan aktivasi sekali pakai sudah tertanam.
        Admin sekolah dan guru (akun tiap kelas) boleh memasangnya untuk akun sekolahnya; setiap unduhan tercatat di log aktivitas."""
        p = pengguna_dari(request)
        if p is None:
            return _err("Belum masuk.", 401)
        if not batas.boleh(f"penyambung:{p['id']}", 10, 600):
            return _err("Terlalu banyak unduhan. Coba lagi nanti.", 429)
        from . import penyambung
        if sistem not in penyambung.OS_DIDUKUNG:
            return _err("Pilih Windows, Mac, atau Linux.")
        server = os.environ.get("SAHABAT_CLOUD_URL_PUBLIK", "").strip().rstrip("/")
        if not server:
            skema = request.headers.get("x-forwarded-proto", "") if percaya_proxy else ""
            server = f"{skema or request.url.scheme}://{request.headers.get('host', '')}"
        try:
            kode, rahasia = toko.pairing_langsung(p["sekolah_id"], f"Penyambung {(p['nama'] or p['email'])[:30]} {time.strftime('%d-%m-%Y')}")
            isi = await run_in_threadpool(penyambung.bangun_zip, server, {"kode": kode, "rahasia": rahasia}, penyambung.AKAR, sistem)
        except (ValueError, OSError):
            return _err("Paket Penyambung tidak bisa dibuat di server ini.", 503)
        catat(request, p, "penyambung_unduh", sistem)
        return Response(isi, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{penyambung.nama_berkas(sistem)}"',
                                                                     "Cache-Control": "no-store"})

    # ---------------------------------------------------------------- superadmin: pengguna, akun, log, analitik
    @app.get("/api/super/pengguna")
    async def super_pengguna(request: Request):
        p, galat = superadmin_dari(request)
        return galat or {"ok": True, "pengguna": toko.kelola.daftar_pengguna(), "saya": p["id"]}

    @app.post("/api/super/pengguna")
    async def super_pengguna_tambah(request: Request):
        p, galat = superadmin_dari(request)
        return galat or await tambah_pengguna(request, p, None)

    @app.post("/api/super/pengguna/{pid}/ubah")
    async def super_pengguna_ubah(pid: int, request: Request):
        p, galat = superadmin_dari(request)
        return galat or await ubah_pengguna(request, p, pid, None)

    @app.post("/api/super/pengguna/{pid}/sandi")
    async def super_pengguna_sandi(pid: int, request: Request):
        p, galat = superadmin_dari(request)
        return galat or await sandi_pengguna(request, p, pid, None)

    @app.post("/api/super/pengguna/{pid}/hapus")
    async def super_pengguna_hapus(pid: int, request: Request):
        p, galat = superadmin_dari(request)
        return galat or await hapus_pengguna(request, p, pid, None)

    @app.post("/api/super/akun/{sekolah_id}/ubah")
    async def super_akun_ubah(sekolah_id: int, request: Request):
        """{nama?, aktif?}: ganti nama akun, atau nonaktifkan/aktifkan (nonaktif = semua pengguna akun itu keluar dan tidak bisa masuk)."""
        p, galat = superadmin_dari(request)
        if galat:
            return galat
        body = await isi(request)
        if sekolah_id == p["sekolah_id"] and body.get("aktif") is False:
            return _err("Anda tidak bisa menonaktifkan akun Anda sendiri.")
        try:
            toko.kelola.ubah_akun(sekolah_id, body.get("nama"), body.get("aktif"))
        except CloudError as exc:
            return _err(str(exc))
        catat(request, p, "akun_ubah", f"akun {sekolah_id}: " + ", ".join(k for k in ("nama", "aktif") if body.get(k) is not None))
        return ringkas_super()

    @app.post("/api/super/akun/{sekolah_id}/hapus")
    async def super_akun_hapus(sekolah_id: int, request: Request):
        """{konfirmasi: nama akun}: hapus akun beserta pengguna, perangkat, kejadian, klip, dan data wajahnya. Tidak bisa dibatalkan."""
        p, galat = superadmin_dari(request)
        if galat:
            return galat
        body = await isi(request)
        if sekolah_id == p["sekolah_id"]:
            return _err("Anda tidak bisa menghapus akun Anda sendiri.")
        nama = toko.nama_akun(sekolah_id)
        if not nama:
            return _err("Akun tidak ditemukan.", 404)
        if body.get("konfirmasi") != nama:
            return _err("Ketik nama akun persis untuk mengonfirmasi penghapusan.")
        try:
            toko.kelola.ubah_akun(sekolah_id, aktif=False)                 # putuskan sesi dan perangkat lebih dulu
            wj = app.state.wajah
            if wj is not None:
                for o in await run_in_threadpool(wj.daftar, sekolah_id):
                    await run_in_threadpool(wj.hapus_orang, o["id"])
            hasil = toko.kelola.hapus_akun(sekolah_id)
        except CloudError as exc:
            return _err(str(exc))
        reg = getattr(app.state, "registri", None)
        if reg is not None:
            shutil.rmtree(reg.data_dir / "klip" / str(sekolah_id), ignore_errors=True)
        catat(request, p, "akun_hapus", f"{hasil['nama']} (akun {sekolah_id})")
        return ringkas_super()

    def _waktu(teks):
        try:
            return float(teks) if teks not in (None, "") else None
        except ValueError:
            return None

    @app.get("/api/super/log")
    async def super_log(request: Request, limit: int = 50, offset: int = 0, akun: int | None = None, aksi: str = "", q: str = "",
                        sejak: str = "", sampai: str = ""):
        p, galat = superadmin_dari(request)
        if galat:
            return galat
        return {"ok": True, **toko.aktivitas.daftar(limit, offset, akun, aksi or None, q, _waktu(sejak), _waktu(sampai))}

    @app.get("/api/super/log.csv")
    async def super_log_csv(request: Request, akun: int | None = None, aksi: str = "", q: str = "", sejak: str = "", sampai: str = "",
                            zona: str = "Asia/Jakarta"):
        p, galat = superadmin_dari(request)
        if galat:
            return galat
        baris = toko.aktivitas.untuk_ekspor(sekolah_id=akun, aksi=aksi or None, q=q or None, sejak=_waktu(sejak), sampai=_waktu(sampai))
        out = io.StringIO()
        w = csv.writer(out)
        zona = zona if zona_sah(zona) else "Asia/Jakarta"
        w.writerow(["waktu", "email", "akun", "aksi", "rincian", "ip", "perangkat", "browser", "sistem"])
        def aman(v):                                   # sel yang dimulai = + - @ bisa dibaca spreadsheet sebagai rumus
            v = "" if v is None else str(v)
            return "'" + v if v[:1] in ("=", "+", "-", "@") else v
        for b in baris:
            off = selisih_zona(zona, b["waktu"])
            tanda = f"{'+' if off >= 0 else '-'}{abs(off) // 3600:02d}:{abs(off) % 3600 // 60:02d}"
            w.writerow([time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(b["waktu"] + off)) + " " + tanda, aman(b["email"]), aman(b["sekolah"]),
                        b["aksi"], aman(b["rincian"]), b["ip"], b["perangkat"], b["browser"], b["sistem"]])
        catat(request, p, "log_ekspor", f"{len(baris)} baris")
        return Response(out.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="log-aktivitas.csv"', "Cache-Control": "no-store"})

    @app.get("/api/super/analitik")
    async def super_analitik(request: Request, rentang: str = "7h", zona: str = "Asia/Jakarta"):
        p, galat = superadmin_dari(request)
        if galat:
            return galat
        hub = getattr(app.state, "hub", None)
        kamera = sum(len(hub.snapshot(a["id"])) for a in toko.daftar_akun()) if hub is not None else 0
        return await run_in_threadpool(toko.aktivitas.analitik, rentang, kamera, zona)

    return app

"""Layanan HTTP cloud SAHABAT: akun, pairing perangkat, dan kejadian. Lapisan data ada di cloud/store.py.

Keamanan yang sengaja dipasang sejak awal (layanan ini menghadap internet dan kelak menerima gambar anak sekolah):
- pendaftaran sekolah butuh KODE UNDANGAN dari pemilik layanan; tanpa kode terpasang pendaftaran ditutup;
- semua titik masuk tanpa login dibatasi lajunya per alamat (masuk, daftar, pairing);
- isi permintaan dibatasi ukurannya, dan jawaban tidak pernah di-cache;
- pesan galat tidak membedakan "email tidak ada" dari "sandi salah";
- sekolah tidak pernah dikirim lewat permintaan: selalu diambil dari token.
"""
from __future__ import annotations

import hmac
import re
import time
from collections import defaultdict, deque
from typing import Callable

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from .store import PAIRING_S, SESI_S, CloudError, Toko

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
    app.state.ai_cloud = ai_cloud                             # cloud.ai_cloud.AiCloud atau None (kunci AI belum dipasang)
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
            toko.daftar_sekolah(body.get("sekolah"), body.get("email"), body.get("sandi"))
        except CloudError as exc:
            return _err(str(exc))
        return JSONResponse({"ok": True}, status_code=201)

    @app.post("/api/masuk")
    async def masuk(request: Request):
        body = await isi(request)
        email = str(body.get("email", "")).strip().lower()[:254]
        if not (batas.boleh("masuk-ip:" + alamat(request), 20, 600) and batas.boleh("masuk-akun:" + email, 8, 600)):
            return _err("Terlalu banyak percobaan. Coba lagi nanti.", 429)
        token = toko.masuk(email, body.get("sandi"))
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
        toko.keluar(token_dari(request) or request.cookies.get(COOKIE_SESI, ""))
        respons = JSONResponse({"ok": True})
        respons.delete_cookie(COOKIE_SESI, path="/")
        return respons

    @app.get("/api/saya")
    async def saya(request: Request):
        p = pengguna_dari(request)
        if p is None:
            return _err("Belum masuk.", 401)
        grup = [{"id": sid, "nama": toko.nama_akun(sid)} for sid in toko.lingkup(p["sekolah_id"])[1:]]
        return {"ok": True, "email": p["email"], "peran": p["peran"], "sekolah": p["sekolah"], "super": p["super"],
                "grup_anggota": grup}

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
            return {"ok": True, **toko.atur_alarm(p["sekolah_id"], body.get("otomatis"))}
        except CloudError as exc:
            return _err(str(exc))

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
        return {"ok": True, **toko.atur_suara(p["sekolah_id"], aktif)}

    @app.post("/api/sekolah/ai")
    async def sekolah_ai(request: Request):
        """Hanya admin. Menyalakan pendapat kedua AI: gambar (kepala sudah dipikselkan) dikirim ke penyedia AI pihak ketiga, jadi
        butuh pernyataan persetujuan orang tua, dan butuh Simpan klip aktif (AI memakai frame klip). AI hanya mencatat pendapat."""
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
                return _err("AI belum dipasang di server (kunci API belum diatur).", 503)
            if body.get("setuju_orang_tua") is not True:
                return _err("Mengirim gambar ke penyedia AI butuh pernyataan bahwa orang tua siswa sudah menyetujui.", 400)
            if not toko.sekolah(p["sekolah_id"])["unggah_klip"]:
                return _err("Nyalakan Simpan klip dulu: AI memakai frame klip kejadian.", 400)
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
        return {"ok": True, "terkirim": ok, "keterangan": ket} if ok or ket else {"ok": True, "terkirim": False, "keterangan": "Gagal."}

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
        """Penyedia AI (tanpa kunci), kecocokan model kita dengan AI 1 dan 7 hari terakhir, dan ukuran bahan latih."""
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
        return ringkas_super()

    @app.post("/api/super/akun/{sekolah_id}/ai")
    async def super_akun_ai(sekolah_id: int, request: Request):
        """{mode: penuh | ragu | catat}: cara AI dipakai akun ini. Berlaku langsung di kamera yang sedang menyala."""
        p, galat = superadmin_dari(request)
        if galat:
            return galat
        body = await isi(request)
        try:
            toko.atur_ai_mode(sekolah_id, body.get("mode"))
        except CloudError as exc:
            return _err(str(exc))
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
            return await run_in_threadpool(_pasang_versi, nomor)
        except (PaketError, BelajarError) as e:
            return _err(str(e))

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
            return await run_in_threadpool(_pasang_versi, None)
        except (PaketError, BelajarError) as e:
            return _err(str(e))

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
        return ringkas_super()

    @app.post("/api/super/grup/{grup_id}/hapus")
    async def super_hapus_grup(grup_id: int, request: Request):
        p, galat = superadmin_dari(request)
        if galat:
            return galat
        if not toko.hapus_grup(grup_id):
            return _err("Grup tidak ditemukan.", 404)
        return ringkas_super()

    return app

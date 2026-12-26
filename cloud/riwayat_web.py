"""Riwayat di web: endpoint yang bentuknya SAMA dengan aplikasi lokal (sahabat/server.py), tetapi per sekolah dan wajib login.

Karena bentuknya sama, halaman memakai skrip lokal apa adanya (history.js, inspeksi.js, inspeksi-hitung.js) dan gaya lokal untuk
Riwayat dan pemutar: pemutar bingkai demi bingkai, jeda, kerangka, sorotan orang terlibat, tanda benar/keliru, dan unduh MP4. Skrip dan
gaya itu dilayani dari sahabat/web lewat /lokal/..., jadi tidak ada salinan yang bisa menyimpang dari yang lokal.

Keamanan:
- sekolah_id selalu diambil dari sesi, tidak dari permintaan; sekolah lain tidak bisa melihat klip atau tanda sekolah ini, KECUALI
  superadmin menggabungkan keduanya dalam satu grup: Riwayat anggota lain ikut tampil dengan nomor berawalan "S<id>_" (cloud/lingkup.py);
- gambar klip dimuat lewat <img> yang tidak bisa membawa header token, jadi endpoint di sini juga menerima cookie sesi (HttpOnly,
  SameSite=Strict). Karena cookie ikut terkirim otomatis, permintaan yang MENGUBAH data wajib datang dari situs yang sama (Origin = Host);
- pembuatan MP4 berat di CPU: satu pada satu waktu.
"""
from __future__ import annotations

import re
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from starlette.concurrency import run_in_threadpool

import sahabat
from sahabat.ai_ringkasan import ringkas_ai

from .app import COOKIE_SESI
from .lingkup import awali, urai
from .pemroses import RegistriRiwayat
from .rekam_suara import SUARA_DIR, baca_info
from .store import Toko

WEB_LOKAL = Path(sahabat.__file__).resolve().parent / "web"
SKRIP_LOKAL = ("history.js", "inspeksi.js", "inspeksi-hitung.js", "ai.js", "sensor.js", "menu.js")
BLOK_CSS = (("/* ---- Riwayat kejadian dan klip bukti ---- */", "/* ---- Zona pantau ---- */"),
            ("/* ---- Pemutar inspeksi klip (Riwayat) ---- */", "/* ---- Panel pendapat kedua AI ---- */"),
            ("/* ---- Panel pendapat kedua AI ---- */", None))          # None = sampai akhir berkas
_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_MP4 = threading.Lock()


def css_riwayat() -> str:
    """Dua blok gaya lokal (Riwayat dan pemutar) diambil dari style.css lokal, supaya tampilannya selalu sama."""
    css = (WEB_LOKAL / "style.css").read_text(encoding="utf-8")
    bagian = []
    for awal, akhir in BLOK_CSS:
        i = css.find(awal)
        j = (len(css) if akhir is None else css.find(akhir, i + 1)) if i >= 0 else -1
        if i < 0 or j < 0:
            raise RuntimeError(f"Penanda gaya '{awal}' tidak ditemukan di sahabat/web/style.css; perbarui BLOK_CSS.")
        bagian.append(css[i:j])
    return "\n".join(bagian)


def _err(pesan: str, status: int) -> JSONResponse:
    return JSONResponse({"ok": False, "error": pesan}, status_code=status)


def pasang_riwayat(app: FastAPI, toko: Toko, registri: RegistriRiwayat) -> None:
    from sahabat.config import Config
    from sahabat.pola import analisis as analisis_pola
    from sahabat.server import CLIP_MISSING, CLIP_SAVING, NO_CACHE, _list_riwayat, _other_cameras, _safe_file_part
    from sahabat.types import SKELETON_EDGES

    def token_dari(request: Request) -> str:
        auth = request.headers.get("authorization", "")
        return auth[7:].strip() if auth.lower().startswith("bearer ") else request.cookies.get(COOKIE_SESI, "")

    def pengguna(request: Request) -> dict | None:
        return toko.pengguna_dari_token(token_dari(request))

    def asal_sah(request: Request) -> bool:
        """Permintaan yang mengubah data: dari halaman situs ini (Origin = Host), atau memakai token Bearer (bukan cookie)."""
        origin = request.headers.get("origin")
        if origin is None:
            return request.headers.get("authorization", "").lower().startswith("bearer ")
        return urlsplit(origin).netloc.lower() == (request.headers.get("host") or "").lower()

    async def pakai(sekolah_id: int, fn):
        """Riwayat milik sekolah (dipakai bersama sesi kamera yang sedang berjalan, atau dibuka sebentar bila tidak ada)."""
        riwayat = await run_in_threadpool(registri.ambil, sekolah_id)
        try:
            return await run_in_threadpool(fn, riwayat)
        finally:
            registri.lepas(sekolah_id)

    def ubah_item(milik: int, sid: int, item: dict) -> dict:
        """Kejadian milik anggota grup lain: nomor berawalan akunnya dan nama kamera menyebut akunnya."""
        if sid == milik:
            return item
        item = dict(item)
        item["id"] = awali(milik, sid, item["id"])
        if "kamera" in item:
            item["kamera"] = awali(milik, sid, item.get("kamera") or "")
        item["kamera_nama"] = f"{toko.nama_akun(sid)} · {item.get('kamera_nama') or 'Kamera'}"
        return item

    def sasaran(p: dict, rid: str) -> tuple[int, str] | None:
        """(akun pemilik, nomor asli) untuk nomor kejadian dari halaman; None bila di luar grup pengguna atau bentuknya aneh."""
        tujuan = urai(toko.lingkup(p["sekolah_id"]), rid)
        if tujuan is None or not _ID.match(tujuan[1]):
            return None
        return tujuan

    # ---- skrip dan gaya lokal, dilayani apa adanya ----
    @app.get("/lokal/{nama}", include_in_schema=False)
    async def lokal(nama: str):
        if nama == "riwayat.css":
            return Response(await run_in_threadpool(css_riwayat), media_type="text/css")
        if nama == "menu.css":
            return FileResponse(WEB_LOKAL / "menu.css", media_type="text/css")
        if nama in SKRIP_LOKAL:
            return FileResponse(WEB_LOKAL / nama, media_type="text/javascript")
        return _err("Tidak ada.", 404)

    # ---- daftar dan pola ----
    @app.get("/api/riwayat")
    async def daftar(request: Request, kamera: str | None = None):
        p = pengguna(request)
        if p is None:
            return _err("Belum masuk.", 401)

        def baca(r):
            if r.disabled:
                return {"ok": False, "kejadian": [], "simpan_klip": False, "hari": 0}
            return {"ok": True, "kejadian": _list_riwayat(r, kamera), "ringkasan": r.ringkasan(kamera),
                    "simpan_klip": bool(r.keep_clips), "hari": r.keep_days, "sebelum": r.before_s, "sesudah": r.after_s}
        lingkup = toko.lingkup(p["sekolah_id"])
        if len(lingkup) == 1:
            return JSONResponse(await pakai(p["sekolah_id"], baca), headers=NO_CACHE)
        hasil = await pakai(p["sekolah_id"], baca)
        for sid in lingkup[1:]:                                   # anggota lain satu grup
            if kamera is not None:
                continue                                          # saringan kamera = kamera akun sendiri
            lain = await pakai(sid, baca)
            if not lain["ok"]:
                continue
            hasil["kejadian"] += [ubah_item(p["sekolah_id"], sid, x) for x in lain["kejadian"]]
            ring = hasil.setdefault("ringkasan", {})
            for k, v in lain["ringkasan"].items():
                ring[k] = ring.get(k, 0) + v
            hasil["ok"] = True
        hasil["kejadian"].sort(key=lambda x: x.get("waktu", 0), reverse=True)
        return JSONResponse(hasil, headers=NO_CACHE)

    @app.get("/api/ai")
    async def panel_ai(request: Request):
        """Bentuk yang sama dengan /api/ai lokal (supaya ai.js lokal dipakai apa adanya), untuk sekolah pengguna. Mode diatur superadmin:
        penuh/ragu tampil sebagai "redam" (alarm model kita menunggu AI), catat sebagai "anotasi"."""
        p = pengguna(request)
        if p is None:
            return _err("Belum masuk.", 401)
        ai, s = getattr(app.state, "ai_cloud", None), toko.sekolah(p["sekolah_id"])
        aktif = ai is not None and bool(s["unggah_klip"]) and bool(s["ai_aktif"])
        items = await pakai(p["sekolah_id"], lambda r: [] if r.disabled else _list_riwayat(r, None))
        return JSONResponse({"ok": True, "aktif": aktif, "ringkas": ringkas_ai(items), "batas": {"ambang": None, "tunggu_s": None},
                             "status": {"model": ai.model, "mode": "anotasi" if toko.ai_mode(p["sekolah_id"]) == "catat" else "redam",
                                        "panggilan_hari": ai.batas.terpakai(p["sekolah_id"]),
                                        "menunggu": 0, "mati_s": 0} if aktif else None}, headers=NO_CACHE)

    @app.get("/api/riwayat/pola")
    async def pola(request: Request, kamera: str | None = None):
        p = pengguna(request)
        if p is None:
            return _err("Belum masuk.", 401)

        lingkup = toko.lingkup(p["sekolah_id"]) if kamera is None else [p["sekolah_id"]]
        items, hari, ada = [], 0, False
        for sid in lingkup:
            def baca(r, sid=sid):
                if r.disabled:
                    return None
                return [ubah_item(p["sekolah_id"], sid, x) for x in _list_riwayat(r, kamera)], r.keep_days
            hasil = await pakai(sid, baca)
            if hasil is not None:
                ada = True
                items += hasil[0]
                hari = max(hari, hasil[1])
        if not ada:
            return JSONResponse({"ok": False}, headers=NO_CACHE)
        return JSONResponse({"ok": True, **analisis_pola(items), "hari": hari}, headers=NO_CACHE)

    def tujuan(r, rid: str):
        """(kejadian, None) atau (None, JSONResponse 404/409) seperti di aplikasi lokal."""
        item = r.find(rid) if _ID.match(rid) else None
        if item is None:
            return None, _err(CLIP_MISSING, 404)
        if item.get("menyimpan"):
            return None, _err(CLIP_SAVING, 409)
        return item, None

    # ---- satu klip ----
    @app.get("/api/riwayat/{rid}/info")
    async def info(rid: str, request: Request):
        p = pengguna(request)
        if p is None:
            return _err("Belum masuk.", 401)

        t = sasaran(p, rid)
        if t is None:
            return _err(CLIP_MISSING, 404)
        sid, asli = t

        def baca(r):
            item, galat = tujuan(r, asli)
            if galat is not None:
                return galat
            klip = r.clip_info(asli)
            if klip is None:
                return _err(CLIP_MISSING, 404)
            lain = [{**x, "id": awali(p["sekolah_id"], sid, x["id"])} for x in _other_cameras(r, item)]
            return JSONResponse({"ok": True, **klip, "jumlah": len(klip["waktu"]), "tulang": [list(e) for e in SKELETON_EDGES],
                                 "kejadian": ubah_item(p["sekolah_id"], sid, item), "ambang_kekerasan": Config().violence_threshold,
                                 "lain": lain, "suara": baca_info(Path(r.folder), asli)}, headers=NO_CACHE)
        return await pakai(sid, baca)

    @app.get("/api/riwayat/{rid}/frame/{n}")
    async def frame(rid: str, n: int, request: Request):
        p = pengguna(request)
        if p is None:
            return _err("Belum masuk.", 401)
        t = sasaran(p, rid)
        jpeg = None if t is None or n < 0 else await pakai(t[0], lambda r: r.clip_frame(t[1], n))
        if not jpeg:
            return _err(CLIP_MISSING, 404)
        return Response(jpeg, media_type="image/jpeg", headers=NO_CACHE)

    @app.get("/api/riwayat/{rid}/suara")
    async def suara(rid: str, request: Request):
        """Suara di sekitar kata kasar untuk klip ini (WAV), bila sekolah menyalakan perekaman suara. Hanya untuk sekolah pemilik."""
        p = pengguna(request)
        if p is None:
            return _err("Belum masuk.", 401)

        t = sasaran(p, rid)
        if t is None:
            return _err(CLIP_MISSING, 404)
        sid, rid = t

        def baca(r):
            item, galat = tujuan(r, rid)
            if galat is not None:
                return galat
            berkas = Path(r.folder) / SUARA_DIR / f"{rid}.wav"
            try:
                data = berkas.read_bytes()
            except OSError:
                return _err("Klip ini tidak punya suara.", 404)
            return Response(data, media_type="audio/wav", headers=NO_CACHE)
        return await pakai(sid, baca)

    @app.get("/api/riwayat/{rid}/unduh")
    async def unduh(rid: str, request: Request):
        p = pengguna(request)
        if p is None:
            return _err("Belum masuk.", 401)

        t = sasaran(p, rid)
        if t is None:
            return _err(CLIP_MISSING, 404)
        sid, rid = t

        def buat(r):
            item, galat = tujuan(r, rid)
            if galat is not None:
                return galat
            frames, klip = r.clip(rid), r.clip_info(rid)
            if not frames or klip is None:
                return _err(CLIP_MISSING, 404)
            if not _MP4.acquire(blocking=False):                  # pembuatan MP4 menyita CPU: satu pada satu waktu
                return _err("Sedang membuat MP4 lain. Coba lagi sebentar lagi.", 429)
            try:
                from sahabat import klip_mp4
                nama = item.get("kamera_nama") or "Kamera"
                cap = f"{nama} - {time.strftime('%d-%m-%Y %H.%M.%S', time.localtime(item['waktu']))} - SAHABAT Sekolah"
                try:
                    data = klip_mp4.render(frames, klip["overlay"], (klip.get("meta") or {}).get("zona"), cap)
                except Exception as exc:                          # termasuk MemoryError: jawab jelas, bukan galat 500
                    return _err("MP4 belum bisa dibuat: " + (str(exc) or type(exc).__name__), 503)
                return Response(data, media_type="video/mp4", headers={
                    **NO_CACHE, "Content-Disposition": f'attachment; filename="SAHABAT-{_safe_file_part(nama)}-{rid}.mp4"'})
            finally:
                _MP4.release()
        return await pakai(sid, buat)

    @app.post("/api/riwayat/{rid}/tindak")
    async def tindak(rid: str, request: Request):
        """Tanda guru: {"tanda": "benar"|"keliru"|"tindak"|"", "catatan": str}. Hanya dari halaman situs ini."""
        p = pengguna(request)
        if p is None:
            return _err("Belum masuk.", 401)
        if not asal_sah(request):
            return _err("Permintaan ditolak: harus dari halaman SAHABAT sendiri.", 403)
        try:
            body = await request.json()
        except ValueError:
            body = None
        t = sasaran(p, rid) if isinstance(body, dict) else None
        if t is None:
            return _err("Isian tidak valid.", 400)
        sid, asli = t

        def tulis(r):
            try:
                item = r.set_tindak(asli, body.get("tanda"), body.get("catatan"))
            except ValueError as exc:
                return _err(str(exc), 400)
            except OSError:
                return _err("Tanda belum tersimpan (folder riwayat tidak bisa ditulis).", 503)
            return _err(CLIP_MISSING, 404) if item is None else JSONResponse({"ok": True, "kejadian": ubah_item(p["sekolah_id"], sid, item)})
        return await pakai(sid, tulis)

    @app.post("/api/riwayat/klip")
    async def klip_hidup(request: Request):
        """Saklar lokal 'Simpan klip' tidak berlaku di web: penyimpanan diatur admin di Pengaturan sekolah (butuh persetujuan orang tua)."""
        return _err("Atur penyimpanan klip di Pengaturan sekolah (butuh pernyataan persetujuan orang tua).", 403)

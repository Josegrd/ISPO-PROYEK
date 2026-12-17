"""Riwayat kejadian dan klip bukti.

Setiap kejadian (jatuh / indikasi kekerasan) dicatat di data/riwayat/riwayat.jsonl, termasuk kejadian yang
muncul saat alarm lain masih menyala. Bila penyimpanan klip hidup, frame layar (dengan kerangka) dari
`before_s` detik sebelum sampai `after_s` detik sesudah kejadian disimpan sebagai satu zip berisi JPEG di
data/riwayat/klip/. Catatan dan klip dihapus otomatis setelah `keep_days` hari. Semua hanya di laptop ini.
"""
from __future__ import annotations

import io
import os
import json
import shutil
import threading
import time
import zipfile
from collections import deque
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

LOG_FILE = "riwayat.jsonl"
CLIP_DIR = "klip"
TIMES_FILE = "waktu.txt"
OVERLAY_FILE = "overlay.json"       # klip versi 2: kerangka, warna, label, dan skor penilai per frame
META_FILE = "meta.json"             # klip versi 2: ukuran, detik kejadian, orang yang terlibat, zona
TANDA = {"benar": "Kejadian benar", "keliru": "Alarm keliru", "tindak": "Perlu tindak lanjut"}
MAX_CATATAN = 300
MIN_FREE_BYTES = 1024 ** 3          # klip tidak disimpan bila disk hampir penuh; catatan tetap ditulis
MAX_LISTED = 200


def _free_bytes(folder: Path) -> int:
    return shutil.disk_usage(folder).free


@dataclass
class Kejadian:
    id: str
    waktu: float                    # detik sejak epoch (jam laptop)
    jenis: str                      # "jatuh" | "kekerasan"
    mode: str                       # "full" | "upper" | "none"
    orang: list[int]
    sumber: str
    klip: bool
    kamera: str = ""                # Mode CCTV: ID kamera; "" = kamera Mode Pameran
    kamera_nama: str = ""
    tanda: str = ""                 # tindak lanjut guru: "" | benar | keliru | tindak (lihat TANDA)
    catatan: str = ""               # catatan singkat guru (teks biasa, maks. MAX_CATATAN huruf)
    ai: dict | None = None          # pendapat kedua AI: {kejadian, keyakinan, alasan, model, diredam, waktu_habis, galat}
    dikenali: list[str] | None = None   # versi cloud: nama orang yang wajahnya dikenali di sekitar kejadian, mis. "Budi (7A)"


@dataclass
class _Capture:
    record: Kejadian
    end_t: float
    frames: list[tuple[float, bytes, dict | None]]
    kamera: str = ""
    event_t: float = 0.0


REPLACE_TRIES = 10                # x 20 ms


class Riwayat:
    accepts_overlay = True          # Engine mengirim frame asli + data kerangka (klip versi 2)

    def __init__(self, folder: Path, *, keep_clips: bool = True, before_s: float = 5.0, after_s: float = 3.0,
                 keep_days: float = 7.0, clock: Callable[[], float] = time.time,
                 free_bytes: Callable[[Path], int] = _free_bytes, min_free: int = MIN_FREE_BYTES,
                 background: bool = True) -> None:
        self.folder = Path(folder)
        self.keep_clips = keep_clips
        self.before_s = before_s
        self.after_s = after_s
        self.keep_days = keep_days
        self._clock = clock
        self._free_bytes = free_bytes
        self.min_free = min_free
        self._background = background
        self._lock = threading.RLock()
        self._rings: dict[str, deque[tuple[float, bytes, dict | None]]] = {}   # per kamera ("" = Mode Pameran)
        self.ring_s = 0.0            # penyangga lebih panjang dari before_s (mis. 30 dtk untuk 'kejadian terlewat'); 0 = sepanjang before_s
        self._open: list[_Capture] = []
        self._writers: list[threading.Thread] = []
        self._writing: set[str] = set()      # klip yang sudah selesai dikumpulkan tetapi zip-nya belum tertulis
        self._used_ids: set[str] = set()
        self.seq = 0                 # naik tiap kejadian baru; layar memakainya untuk angka di tombol Riwayat
        self.disabled = False
        try:
            (self.folder / CLIP_DIR).mkdir(parents=True, exist_ok=True)
        except OSError:              # folder hanya-baca: aplikasi tetap jalan tanpa riwayat
            self.disabled = True
            print("Peringatan: riwayat kejadian tidak bisa disimpan; lanjut tanpa riwayat.")
            return
        self.prune()
        self.seq = len(self._read_all())

    # ---- masukan dari mesin -------------------------------------------------------

    @property
    def wants_frames(self) -> bool:
        return self.keep_clips and not self.disabled

    def set_keep_clips(self, on: bool) -> bool:
        with self._lock:
            self.keep_clips = bool(on)
            if not on:
                self._rings.clear()
            return self.keep_clips

    def frame(self, t: float, jpeg: bytes, kamera: str = "", overlay: dict | None = None) -> None:
        """Frame terbaru satu kamera, tiap putaran penilaian. Dengan overlay: frame asli + data kerangka (versi 2);
        tanpa overlay: frame layar yang sudah berkerangka (versi 1)."""
        if not self.wants_frames:
            return
        with self._lock:
            ring = self._rings.setdefault(kamera, deque())
            ring.append((t, jpeg, overlay))
            while ring and t - ring[0][0] > max(self.before_s, self.ring_s) + 0.5:
                ring.popleft()
            done = []
            for cap in self._open:
                if cap.kamera != kamera:
                    continue
                if t <= cap.end_t + 1e-6:
                    cap.frames.append((t, jpeg, overlay))
                if t >= cap.end_t - 1e-6:
                    done.append(cap)
            for cap in done:
                self._close_capture(cap)

    def event(self, t: float, jenis: str, mode: str, ids, sumber: str = "model", kamera: str = "",
              kamera_nama: str = "", sebelum_s: float | None = None, sesudah_s: float | None = None) -> Kejadian | None:
        """Kejadian baru pada waktu mesin t. Klip mulai dikumpulkan bila penyimpanan klip hidup.
        sebelum_s / sesudah_s: jendela klip khusus kejadian ini (bawaan before_s / after_s); sebelum_s dibatasi oleh ring_s."""
        before = self.before_s if sebelum_s is None else float(sebelum_s)
        after = self.after_s if sesudah_s is None else float(sesudah_s)
        if self.disabled:
            return None
        with self._lock:
            clip = self.wants_frames and self._has_space()
            record = Kejadian(self._new_id(), round(self._clock(), 3), jenis, mode, [int(i) for i in ids],
                              sumber, clip, kamera, kamera_nama)
            self._append(record)
            self.seq += 1
            if clip:
                ring = self._rings.get(kamera, ())
                frames = [f for f in ring if f[0] >= t - before - 1e-6]
                self._open.append(_Capture(record, t + after, frames, kamera, t))
            return record

    def lupakan_kamera(self, kamera: str) -> None:
        """Kamera dibuang dari Mode CCTV: cincin framenya dibuang, dan klip yang masih dikumpulkan disimpan sejauh
        yang ada (frame berikutnya tidak akan datang)."""
        with self._lock:
            self._rings.pop(kamera, None)
            pending = [c for c in self._open if c.kamera == kamera]
            for cap in pending:
                self._close_capture(cap)

    def close(self) -> None:
        """Aplikasi ditutup: klip yang belum lengkap disimpan sejauh yang ada."""
        with self._lock:
            for cap in list(self._open):
                self._close_capture(cap)
            writers = list(self._writers)
        for w in writers:
            w.join(timeout=10.0)

    # ---- dibaca layar --------------------------------------------------------------

    def list(self, limit: int = MAX_LISTED, kamera: str | None = None) -> list[dict]:
        """Kejadian terbaru lebih dulu, bisa disaring per kamera. `klip` hanya benar bila berkasnya sudah tersimpan
        dan masih ada.

        Tidak memegang kunci saat membaca log dan memeriksa berkas: kunci itu dipakai mesin tiap frame, jadi membuka
        panel Riwayat tidak boleh menahan penilaian. Log hanya ditambah baris atau diganti utuh (atomik)."""
        if self.disabled:
            return []
        busy = self._busy_ids()
        records = [r for r in self._read_all() if kamera is None or r.kamera == kamera]
        return [self._item(rec, busy) for rec in reversed(records[-limit:])]

    def _busy_ids(self) -> set[str]:
        """Klip yang masih dikumpulkan atau sedang ditulis ke zip ("sedang disimpan")."""
        return {c.record.id for c in list(self._open)} | set(self._writing)

    def _item(self, rec: "Kejadian", busy: set[str]) -> dict:
        item = asdict(rec)
        item["klip"] = rec.klip and rec.id not in busy and self._clip_path(rec.id).is_file()
        item["menyimpan"] = rec.klip and rec.id in busy
        return item

    def set_tindak(self, record_id: str, tanda: str | None, catatan: str | None) -> dict | None:
        """Tanda tindak lanjut dan catatan guru. None = pertahankan yang lama, "" = hapus. None bila tidak ada."""
        if tanda is not None and (not isinstance(tanda, str) or (tanda and tanda not in TANDA)):
            raise ValueError("Tanda tindak lanjut tidak dikenal.")
        if catatan is not None and (not isinstance(catatan, str) or len(catatan) > MAX_CATATAN):
            raise ValueError(f"Catatan paling panjang {MAX_CATATAN} huruf.")
        if self.disabled or not _safe_id(record_id):
            return None
        with self._lock:
            records = self._read_all()
            target = next((r for r in records if r.id == record_id), None)
            if target is None:
                return None
            if tanda is not None:
                target.tanda = tanda
            if catatan is not None:
                target.catatan = catatan.strip()
            self._rewrite(records, strict=True)        # gagal menyimpan = OSError, bukan diam-diam
        return self._item(target, self._busy_ids())

    def set_ai(self, record_id: str, ai: dict) -> bool:
        """Pendapat kedua AI untuk satu kejadian. Gagal menyimpan tidak boleh mengganggu alarm: False, bukan galat."""
        if self.disabled or not _safe_id(record_id):
            return False
        try:
            with self._lock:
                records = self._read_all()
                target = next((r for r in records if r.id == record_id), None)
                if target is None:
                    return False
                target.ai = dict(ai)
                self._rewrite(records, strict=True)
            return True
        except OSError:
            return False

    def set_dikenali(self, record_id: str, nama: list[str]) -> bool:
        """Nama orang yang dikenali wajahnya di sekitar kejadian. Gagal menyimpan: False, bukan galat."""
        if self.disabled or not _safe_id(record_id):
            return False
        try:
            with self._lock:
                records = self._read_all()
                target = next((r for r in records if r.id == record_id), None)
                if target is None:
                    return False
                target.dikenali = [str(x)[:120] for x in nama][:10]
                self._rewrite(records, strict=True)
            return True
        except OSError:
            return False

    def ambil_frame(self, kamera: str, t0: float, t1: float) -> list[tuple[float, bytes, dict | None]]:
        """Salinan frame penyangga satu kamera pada waktu mesin [t0, t1]: (t, JPEG, overlay). Kosong bila tidak ada."""
        with self._lock:
            return [f for f in self._rings.get(kamera, ()) if t0 <= f[0] <= t1]

    def ringkasan(self, kamera: str | None = None) -> dict:
        """Jumlah tanda tindak lanjut (dan jenis kejadian) atas semua catatan yang masih tersimpan."""
        out = {"benar": 0, "keliru": 0, "tindak": 0, "belum": 0, "jatuh": 0, "kekerasan": 0}
        if self.disabled:
            return out
        with self._lock:
            for r in self._read_all():
                if kamera is not None and r.kamera != kamera:
                    continue
                out[r.tanda or "belum"] += 1
                if r.jenis in out:
                    out[r.jenis] += 1
        return out

    def clip_info(self, record_id: str) -> dict | None:
        """{"versi", "waktu", "overlay", "meta"} klip ini, tanpa gambarnya. None bila klip tidak ada."""
        if self.disabled or not _safe_id(record_id):
            return None
        try:
            with zipfile.ZipFile(self._clip_path(record_id)) as z:
                times = [float(x) for x in z.read(TIMES_FILE).decode("ascii").split()]
                names = set(z.namelist())
                overlay = json.loads(z.read(OVERLAY_FILE)) if OVERLAY_FILE in names else None
                meta = json.loads(z.read(META_FILE)) if META_FILE in names else None
        except (OSError, KeyError, ValueError, zipfile.BadZipFile):
            return None
        return {"versi": 2 if overlay is not None else 1, "waktu": times, "overlay": overlay, "meta": meta}

    def clip_frame(self, record_id: str, n: int) -> bytes | None:
        """Satu JPEG klip (frame ke-n), tanpa membaca seluruh klip."""
        if self.disabled or not _safe_id(record_id) or n < 0:
            return None
        try:
            with zipfile.ZipFile(self._clip_path(record_id)) as z:
                return z.read(f"{n:05d}.jpg")
        except (OSError, KeyError, ValueError, zipfile.BadZipFile):
            return None

    def find(self, record_id: str) -> dict | None:
        """Satu kejadian (bentuk list()) menurut ID, atau None. Tanpa kunci mesin (lihat list())."""
        if self.disabled or not _safe_id(record_id):
            return None
        rec = next((r for r in self._read_all() if r.id == record_id), None)
        return self._item(rec, self._busy_ids()) if rec is not None else None

    def clip(self, record_id: str) -> list[tuple[float, bytes]] | None:
        """Frame klip (detik sejak frame pertama, JPEG). None bila tidak ada."""
        if self.disabled or not _safe_id(record_id):
            return None
        path = self._clip_path(record_id)
        try:
            with zipfile.ZipFile(path) as z:
                times = [float(x) for x in z.read(TIMES_FILE).decode("ascii").split()]
                names = sorted(n for n in z.namelist() if n.endswith(".jpg"))
                return [(t, z.read(n)) for t, n in zip(times, names)]
        except (OSError, KeyError, ValueError, zipfile.BadZipFile):
            return None

    # ---- perawatan -------------------------------------------------------------------

    def prune(self) -> None:
        """Menghapus catatan dan klip yang lebih tua dari keep_days hari, serta klip tanpa catatan."""
        if self.disabled:
            return
        with self._lock:
            cutoff = self._clock() - self.keep_days * 86400
            records = self._read_all()
            keep = [r for r in records if r.waktu >= cutoff]
            if len(keep) != len(records):
                self._rewrite(keep)
            ids = {r.id for r in keep}
            for path in (self.folder / CLIP_DIR).glob("*.zip"):
                if path.stem not in ids:
                    try:
                        path.unlink()
                    except OSError:
                        pass
            for path in (self.folder / "suara").glob("*"):          # suara di sekitar kata kasar (cloud) ikut aturan retensi yang sama
                if path.stem.lstrip(".") not in ids:
                    try:
                        path.unlink()
                    except OSError:
                        pass

    # ---- bagian dalam ---------------------------------------------------------------

    def _has_space(self) -> bool:
        try:
            return self._free_bytes(self.folder) >= self.min_free
        except OSError:
            return False

    def _new_id(self) -> str:
        base = datetime.fromtimestamp(self._clock()).strftime("%Y%m%d-%H%M%S")
        n = 1
        while f"{base}-{n}" in self._used_ids or self._clip_path(f"{base}-{n}").exists():
            n += 1
        self._used_ids.add(f"{base}-{n}")
        return f"{base}-{n}"

    def _clip_path(self, record_id: str) -> Path:
        return self.folder / CLIP_DIR / f"{record_id}.zip"

    def _log_path(self) -> Path:
        return self.folder / LOG_FILE

    def _append(self, record: Kejadian) -> None:
        try:
            with open(self._log_path(), "a", encoding="utf-8") as f:
                f.write(json.dumps(asdict(record), ensure_ascii=False) + "\n")
        except OSError:
            pass

    def _rewrite(self, records: list[Kejadian], strict: bool = False) -> None:
        tmp = self._log_path().with_suffix(".tmp")
        try:
            tmp.write_text("".join(json.dumps(asdict(r), ensure_ascii=False) + "\n" for r in records),
                           encoding="utf-8")
            # Windows menolak mengganti berkas yang sedang dibuka pembaca lain (panel Riwayat di layar lain):
            # tunggu sebentar dan coba lagi.
            for attempt in range(REPLACE_TRIES):
                try:
                    os.replace(tmp, self._log_path())
                    break
                except PermissionError:
                    if attempt == REPLACE_TRIES - 1:
                        raise
                    time.sleep(0.02)
        except OSError:
            if strict:
                raise

    def _read_all(self) -> list[Kejadian]:
        try:
            lines = self._log_path().read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        out = []
        for line in lines:
            try:
                raw = json.loads(line)
                out.append(Kejadian(str(raw["id"]), float(raw["waktu"]), str(raw["jenis"]), str(raw["mode"]),
                                    [int(i) for i in raw["orang"]], str(raw.get("sumber", "model")),
                                    bool(raw.get("klip", False)), str(raw.get("kamera", "")),
                                    str(raw.get("kamera_nama", "")),
                                    raw.get("tanda") if raw.get("tanda") in TANDA else "",
                                    str(raw.get("catatan", ""))[:MAX_CATATAN],
                                    raw.get("ai") if isinstance(raw.get("ai"), dict) else None,
                                    [str(x)[:120] for x in raw["dikenali"][:10]] if isinstance(raw.get("dikenali"), list) else None))
            except (ValueError, KeyError, TypeError):
                continue
        for r in out:
            self._used_ids.add(r.id)
        return out

    def _close_capture(self, cap: _Capture) -> None:
        """Klip selesai dikumpulkan: tandai "sedang ditulis" SEBELUM keluar dari daftar terbuka, supaya pembaca tanpa
        kunci tidak pernah melihatnya sebagai "tanpa klip"."""
        if cap.frames:
            self._writing.add(cap.record.id)
        self._open.remove(cap)
        self._finish(cap)

    def _finish(self, cap: _Capture) -> None:
        if not cap.frames:
            return
        self._writing.add(cap.record.id)
        if self._background:
            w = threading.Thread(target=self._write_clip, args=(cap,), name="klip", daemon=True)
            self._writers = [x for x in self._writers if x.is_alive()] + [w]
            w.start()
        else:
            self._write_clip(cap)

    def _write_clip(self, cap: _Capture) -> None:
        try:
            self._write_clip_file(cap)
        except Exception:                   # mis. memori habis saat menyusun zip: klip hilang, tetapi tidak
            pass                            # "sedang disimpan" selamanya
        finally:
            self._writing.discard(cap.record.id)

    def _write_clip_file(self, cap: _Capture) -> None:
        t0 = cap.frames[0][0]
        buf = io.BytesIO()
        overlays = [ov for _, _, ov in cap.frames]
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:          # JPEG sudah termampatkan
            z.writestr(TIMES_FILE, "\n".join(f"{f[0] - t0:.3f}" for f in cap.frames))
            for i, f in enumerate(cap.frames):
                z.writestr(f"{i:05d}.jpg", f[1])
            if any(ov is not None for ov in overlays):
                first = next(ov for ov in overlays if ov is not None)
                width, height = _frame_size(first, cap.frames[0][1])
                zone = next((ov.get("zona") for ov in overlays if ov is not None and ov.get("zona")), None)
                z.writestr(OVERLAY_FILE, json.dumps(
                    [None if ov is None else {"orang": ov.get("orang", []), "skor": ov.get("skor", {})}
                     for ov in overlays], ensure_ascii=False, separators=(",", ":")))
                z.writestr(META_FILE, json.dumps({"versi": 2, "lebar": width, "tinggi": height,
                                                  "kejadian_t": round(cap.event_t - t0, 3),
                                                  "orang": list(cap.record.orang), "zona": zone}))
        path = self._clip_path(cap.record.id)
        tmp = path.with_suffix(".tmp")
        try:
            tmp.write_bytes(buf.getvalue())
            tmp.replace(path)
        except OSError:
            pass


def _frame_size(overlay: dict, jpeg: bytes) -> tuple[int, int]:
    size = overlay.get("ukuran")
    if size and len(size) == 2:
        return int(size[0]), int(size[1])
    try:
        import cv2
        import numpy as np
        img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        return (int(img.shape[1]), int(img.shape[0])) if img is not None else (0, 0)
    except Exception:
        return 0, 0


def _safe_id(record_id: str) -> bool:
    """Nomor kejadian hanya angka dan tanda hubung, supaya tidak bisa menunjuk berkas lain."""
    return bool(record_id) and len(record_id) <= 40 and all(c.isdigit() or c == "-" for c in record_id)

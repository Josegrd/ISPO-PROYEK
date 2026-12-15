"""Versi model, pemasangan yang bisa dikembalikan, dan paket yang bisa dipindah antar komputer.

    python -m sahabat.paket_model daftar
    python -m sahabat.paket_model pasang N          pasang versi N (diperiksa dulu; model lama tetap tersimpan)
    python -m sahabat.paket_model kembali           pasang versi yang dipakai sebelum yang sekarang
    python -m sahabat.paket_model ekspor N paket.zip
    python -m sahabat.paket_model impor paket.zip   masuk sebagai versi baru; TIDAK otomatis dipasang

Tiap versi ada di models/versi/<N>/ (berkas model + meta.json berisi tanggal, induk, skor uji, versi pustaka, dan
SHA-256 tiap berkas). Yang aktif dicatat di models/aktif.json; aplikasi tetap membaca models/*.joblib seperti dulu.

Keamanan: berkas .joblib adalah pickle, dan memuat pickle dari sumber yang tidak tepercaya bisa menjalankan kode.
Karena itu paket diperiksa SEBELUM ada yang dimuat: hanya nama berkas yang dikenal, ukuran dibatasi, SHA-256 harus cocok
dengan meta.json, dan bila kunci tanda tangan diisi (SAHABAT_MODEL_KEY_FILE) meta.json harus bertanda tangan HMAC yang
sah. Hash saja hanya membuktikan berkasnya utuh, bukan siapa pembuatnya; tanda tangan butuh kunci yang sama di kedua
komputer dan hanya diketahui sekolah. Versi scikit-learn harus sama (model dari versi lain bisa termuat tetapi gagal menilai).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import shutil
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Callable

from .config import MODELS_DIR

VERSI_DIR_NAME = "versi"
AKTIF_NAME = "aktif.json"
META_NAME = "meta.json"
TANDA_NAME = "tanda.txt"
BERKAS = ("fall_model.joblib", "violence_model.joblib", "violence_model_dekat.joblib", "violence_model_setengah.joblib",
          "fall_model_tinggi.joblib", "violence_model_tinggi.joblib")
WAJIB = ("fall_model.joblib", "violence_model.joblib")           # dua model inti tidak pernah dicopot saat memasang
MAKS_BERKAS_BYTE = 200 * 1024 * 1024
MAKS_PAKET_BYTE = 500 * 1024 * 1024


class PaketError(ValueError):
    """Alasan yang boleh ditampilkan ke pengguna (tanpa jalur penuh atau isi rahasia)."""


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def versi_pustaka() -> dict:
    import numpy
    import sklearn
    return {"sklearn": sklearn.__version__, "numpy": numpy.__version__, "python": sys.version.split()[0]}


def _minor(version: str) -> str:
    return ".".join(str(version).split(".")[:2])


def baca_kunci(path: Path | None = None) -> bytes | None:
    """Kunci tanda tangan dari berkas (SAHABAT_MODEL_KEY_FILE); None bila tidak diatur. Tidak pernah dicetak."""
    env = os.environ.get("SAHABAT_MODEL_KEY_FILE")
    path = Path(path) if path else (Path(env) if env else None)
    if path is None:
        return None
    try:
        key = path.read_bytes().strip()
    except OSError:
        raise PaketError("Berkas kunci tanda tangan model tidak bisa dibaca.") from None
    if len(key) < 16:
        raise PaketError("Kunci tanda tangan model terlalu pendek (minimal 16 karakter).")
    return key


def _tanda(meta_bytes: bytes, kunci: bytes) -> str:
    return hmac.new(kunci, meta_bytes, hashlib.sha256).hexdigest()


def cek_muat(nama: str, path: Path) -> bool:
    """Berkas termuat, jumlah cirinya sama dengan aplikasi, dan bisa menilai (aturan yang sama dengan profil_kamera)."""
    from .pair_features import WINDOW_FEATURE_NAMES
    from .person_features import PERSON_FEATURE_NAMES
    from .profil_kamera import _loadable
    jumlah = len(PERSON_FEATURE_NAMES if nama.startswith("fall") else WINDOW_FEATURE_NAMES)
    return _loadable(Path(path), jumlah, upper_only=nama == "violence_model_dekat.joblib")


Cek = Callable[[str, Path], bool]


def _versi_dir(models_dir: Path) -> Path:
    return Path(models_dir) / VERSI_DIR_NAME


def daftar(models_dir: Path = MODELS_DIR) -> list[dict]:
    out = []
    root = _versi_dir(models_dir)
    if root.is_dir():
        for folder in root.iterdir():
            try:
                meta = json.loads((folder / META_NAME).read_text(encoding="utf-8"))
                if folder.is_dir() and folder.name.isdigit() and meta.get("versi") == int(folder.name):
                    out.append(meta)
            except (OSError, ValueError):
                continue
    return sorted(out, key=lambda m: m["versi"])


def aktif(models_dir: Path = MODELS_DIR) -> dict:
    try:
        data = json.loads((Path(models_dir) / AKTIF_NAME).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _tulis_atomik(path: Path, data: bytes) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def buat_versi(models_dir: Path, sumber: dict[str, Path], catatan: str = "", skor: dict | None = None,
               induk: int | None = None, asal: dict | None = None) -> dict:
    """Menyimpan berkas model sebagai versi baru. `sumber`: nama berkas -> jalur; hanya nama yang dikenal."""
    models_dir = Path(models_dir)
    if not sumber or not set(sumber) <= set(BERKAS):
        raise PaketError("Berkas model tidak dikenal.")
    root = _versi_dir(models_dir)
    root.mkdir(parents=True, exist_ok=True)
    nomor = max((m["versi"] for m in daftar(models_dir)), default=0) + 1
    part = root / f"{nomor}.part"
    if part.exists():
        shutil.rmtree(part)
    part.mkdir()
    try:
        hashes = {}
        for nama, path in sumber.items():
            shutil.copyfile(path, part / nama)
            hashes[nama] = _sha(part / nama)
        meta = {"versi": nomor, "dibuat": time.strftime("%Y-%m-%d %H:%M:%S"), "induk": induk, "catatan": str(catatan)[:300],
                "skor": skor or {}, "pustaka": versi_pustaka(), "berkas": hashes, "asal": asal or {}}
        (part / META_NAME).write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
        part.rename(root / str(nomor))
    except BaseException:
        shutil.rmtree(part, ignore_errors=True)
        raise
    return meta


def _meta(models_dir: Path, nomor: int) -> dict:
    for m in daftar(models_dir):
        if m["versi"] == nomor:
            return m
    raise PaketError(f"Versi {nomor} tidak ada.")


def periksa_versi(models_dir: Path, nomor: int, cek: Cek = cek_muat) -> dict:
    """Hash tiap berkas cocok, versi scikit-learn sama, dan semua berkas bisa menilai. PaketError bila tidak."""
    meta = _meta(models_dir, nomor)
    folder = _versi_dir(models_dir) / str(nomor)
    if _minor(meta.get("pustaka", {}).get("sklearn", "")) != _minor(versi_pustaka()["sklearn"]):
        raise PaketError(f"Versi {nomor} dibuat dengan scikit-learn {meta.get('pustaka', {}).get('sklearn', '?')}, "
                         f"sedangkan di sini {versi_pustaka()['sklearn']}. Pasang paket pustaka yang sama dulu.")
    for nama, sha in meta["berkas"].items():
        path = folder / nama
        if nama not in BERKAS or not path.is_file() or _sha(path) != sha:
            raise PaketError(f"Berkas {nama} pada versi {nomor} rusak atau berubah.")
        if not cek(nama, path):
            raise PaketError(f"Berkas {nama} pada versi {nomor} tidak bisa dipakai penilai.")
    return meta


def _catat_yang_terpasang(models_dir: Path) -> int | None:
    """Model di models/ yang belum punya versi disimpan dulu, supaya pemasangan pertama pun bisa dikembalikan."""
    models_dir = Path(models_dir)
    ada = {n: models_dir / n for n in BERKAS if (models_dir / n).is_file()}
    if not ada:
        return None
    sekarang = {n: _sha(p) for n, p in ada.items()}
    for m in reversed(daftar(models_dir)):
        if m["berkas"] == sekarang:
            return m["versi"]
    return buat_versi(models_dir, ada, catatan="Model yang terpasang sebelum pemasangan ini")["versi"]


def pasang(models_dir: Path, nomor: int, cek: Cek = cek_muat) -> dict:
    """Memasang versi `nomor` ke models/. Diperiksa penuh lebih dulu; model sebelumnya tetap ada sebagai versi."""
    models_dir = Path(models_dir)
    meta = periksa_versi(models_dir, nomor, cek)
    sebelumnya = _catat_yang_terpasang(models_dir)
    folder = _versi_dir(models_dir) / str(nomor)
    for nama in meta["berkas"]:
        _tulis_atomik(models_dir / nama, (folder / nama).read_bytes())
    for nama in BERKAS:                           # berkas profil yang tidak ada di versi ini dicopot agar tidak tercampur
        if nama not in meta["berkas"] and nama not in WAJIB:
            (models_dir / nama).unlink(missing_ok=True)
    if sebelumnya == nomor:
        sebelumnya = aktif(models_dir).get("sebelumnya")
    _tulis_atomik(models_dir / AKTIF_NAME, json.dumps(
        {"versi": nomor, "sebelumnya": sebelumnya, "dipasang": time.strftime("%Y-%m-%d %H:%M:%S")}, indent=2).encode("utf-8"))
    return meta


def kembali(models_dir: Path, cek: Cek = cek_muat) -> dict:
    prev = aktif(models_dir).get("sebelumnya")
    if not isinstance(prev, int):
        raise PaketError("Tidak ada versi sebelumnya untuk dikembalikan.")
    return pasang(models_dir, prev, cek)


def ekspor(models_dir: Path, nomor: int, tujuan: Path, kunci: bytes | None = None) -> Path:
    meta = periksa_versi(models_dir, nomor, cek=lambda *_: True)      # hash dan versi saja; tanpa memuat pickle
    folder = _versi_dir(models_dir) / str(nomor)
    meta_bytes = (folder / META_NAME).read_bytes()
    tujuan = Path(tujuan)
    with zipfile.ZipFile(tujuan, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(META_NAME, meta_bytes)
        for nama in meta["berkas"]:
            z.write(folder / nama, nama)
        if kunci:
            z.writestr(TANDA_NAME, _tanda(meta_bytes, kunci))
    return tujuan


def impor(models_dir: Path, paket: Path, kunci: bytes | None = None, cek: Cek = cek_muat) -> dict:
    """Memasukkan paket sebagai versi baru. Tidak memasang. Semua pemeriksaan sebelum ada pickle yang dimuat."""
    models_dir = Path(models_dir)
    try:
        z = zipfile.ZipFile(paket)
    except (OSError, zipfile.BadZipFile):
        raise PaketError("Berkas paket model rusak atau bukan paket.") from None
    with z:
        izin = set(BERKAS) | {META_NAME, TANDA_NAME}
        infos = z.infolist()
        names = [i.filename for i in infos]
        if any(n not in izin for n in names) or len(set(names)) != len(names):
            raise PaketError("Paket berisi berkas yang tidak dikenal.")
        if sum(i.file_size for i in infos) > MAKS_PAKET_BYTE or any(i.file_size > MAKS_BERKAS_BYTE for i in infos):
            raise PaketError("Paket terlalu besar.")
        if META_NAME not in names:
            raise PaketError("Paket tidak punya meta.json.")
        meta_bytes = z.read(META_NAME)
        if kunci:
            if TANDA_NAME not in names:
                raise PaketError("Paket tidak bertanda tangan, padahal kunci tanda tangan diatur di komputer ini.")
            if not hmac.compare_digest(z.read(TANDA_NAME).decode("ascii", "ignore").strip(), _tanda(meta_bytes, kunci)):
                raise PaketError("Tanda tangan paket tidak cocok: paket ditolak.")
        try:
            meta = json.loads(meta_bytes)
            hashes = dict(meta["berkas"])
        except (ValueError, KeyError, TypeError):
            raise PaketError("meta.json rusak.") from None
        if not hashes or set(hashes) != set(names) - {META_NAME, TANDA_NAME}:
            raise PaketError("Daftar berkas di meta.json tidak sama dengan isi paket.")
        if _minor(str(meta.get("pustaka", {}).get("sklearn", ""))) != _minor(versi_pustaka()["sklearn"]):
            raise PaketError("Versi scikit-learn paket berbeda dengan komputer ini; pasang pustaka yang sama dulu.")
        with tempfile.TemporaryDirectory() as tmp:
            sumber = {}
            for nama, sha in hashes.items():
                target = Path(tmp) / nama
                with z.open(nama) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                if _sha(target) != sha:
                    raise PaketError(f"Isi {nama} tidak cocok dengan hash di meta.json: paket ditolak.")
                sumber[nama] = target
            for nama, path in sumber.items():           # baru sekarang aman memuat
                if not cek(nama, path):
                    raise PaketError(f"{nama} tidak bisa dipakai penilai di komputer ini.")
            return buat_versi(models_dir, sumber, catatan=str(meta.get("catatan", ""))[:300], skor=meta.get("skor") or {},
                              asal={"versi": meta.get("versi"), "dibuat": meta.get("dibuat"), "ditandatangani": bool(kunci)})


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        perintah = argv[0] if argv else "daftar"
        kunci = baca_kunci()
        if perintah == "daftar":
            terpasang = aktif().get("versi")
            for m in daftar():
                print(f"{'*' if m['versi'] == terpasang else ' '} v{m['versi']}  {m['dibuat']}  {m['catatan']}  skor={m['skor']}")
            if not daftar():
                print("Belum ada versi.")
        elif perintah == "pasang":
            print("Terpasang: v%d" % pasang(MODELS_DIR, int(argv[1]))["versi"])
        elif perintah == "kembali":
            print("Dikembalikan ke v%d" % kembali(MODELS_DIR)["versi"])
        elif perintah == "ekspor":
            print("Paket:", ekspor(MODELS_DIR, int(argv[1]), Path(argv[2]), kunci))
        elif perintah == "impor":
            print("Masuk sebagai v%d (belum dipasang)" % impor(MODELS_DIR, Path(argv[1]), kunci)["versi"])
        else:
            print(__doc__)
            return 2
    except PaketError as exc:
        print("Gagal:", exc)
        return 1
    except (IndexError, ValueError):
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

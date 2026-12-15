# Dataset publik kekerasan: yang dipakai, yang harus diminta, dan cara menjalankannya

Tujuan: menambah data **pose** (titik tubuh, bukan video) untuk menguji dan memperbaiki deteksi kekerasan fisik, tanpa merekam siswa.
Semua jalur memakai YOLO-pose yang sama dengan aplikasi. Hanya jejak pose yang disimpan; videonya boleh dihapus setelah diekstrak.

| Dataset | Isi | Akses | Status di proyek |
|---|---|---|---|
| **XD-Violence** | film dan YouTube, label Fighting (B1), Abuse (B5), Riot (B4), Normal (A) | Terbuka di Hugging Face (`jherng/xd-violence`, label lisensi MIT) | Skrip siap: `latih/unduh_xd.py` |
| **RLVS** (Real Life Violence Situations) | 2000 klip YouTube | Terbuka (Kaggle, butuh akun) | Skrip lama: `latih/latih_rlvs.py` |
| **NTU RGB+D** | gerak dalam ruangan, kelas pukul/dorong/jatuh | Atas permintaan ke NTU ROSE Lab | Skrip lama: `latih/ntu.py` |
| **RWF-2000** | 2000 klip CCTV 5 detik dari YouTube | **Atas permintaan ke penulis.** README resmi: "video files are currently not available on this website" (alasan privasi). Jangan memakai salinan pihak ketiga yang dilarang pemiliknya | Belum ada: perlu izin |
| **CCTV-Fights** | 1000 video perkelahian dari CCTV dan ponsel, 7,2 GB | Atas permintaan ke NTU ROSE Lab (`rose1.ntu.edu.sg/dataset/cctvFights/`); publikasi wajib memuat pernyataan terima kasih kepada ROSE Lab NTU | Belum ada: perlu izin |

## Cara menjalankan (XD-Violence)
```
.venv/bin/python -m latih.unduh_xd --kekerasan 60 --normal 60        # unduh sebagian ke data/publik/xd (folder ini tidak masuk git)
.venv/bin/python -m latih.uji_eksternal data/publik/xd --keluar data/publik/xd-hasil
```
`uji_eksternal` memutar ulang tiap klip lewat mesin yang sama dengan aplikasi (model dan ambang yang berlaku) dan melaporkan **recall, salah-alarm,
dan AUC dengan selang keyakinan 95%**. Itu uji eksternal: tanpa melatih apa pun, jadi angkanya jujur tentang seberapa jauh model berlaku di luar
data latihnya. Hasil per klip ada di `per_klip.csv` untuk dilihat contoh yang gagal. Ekstraksi pose lambat (YOLO pada tiap frame, ±12 detik per
klip di Mac M2), jadi jalankan di latar belakang; jejak disimpan di sebelah video (`*.jejak_416.npz`) sehingga menjalankan ulang tidak mengulang YOLO.

Dataset lain yang sudah punya susunan folder `kekerasan/` dan `normal/` bisa langsung diuji dengan perintah kedua. Untuk menjadikannya data
latih, ikuti pola `latih/latih_rlvs.py` (bagi per sumber video supaya klip dari film yang sama tidak masuk ke latih dan uji sekaligus).

## Catatan penting
- **Celah domain.** Film dan YouTube berbeda dari kamera kelas (sudut, jarak, cahaya, adegan berlatih). Angka di sini bukan akurasi di sekolah.
  Laporkan sebagai "uji eksternal pada XD-Violence (n klip)", bukan sebagai akurasi sistem.
- **Pisahkan sumber.** Klip dari film yang sama jangan ada di data latih dan uji sekaligus, atau angkanya terlalu bagus.
- **Lisensi.** Label "MIT" di Hugging Face tidak menghapus hak cipta film dan video YouTube di dalamnya. Pakai sebagai bahan penelitian, jangan
  menyebarkan video, simpan jejak pose saja, dan sebut sumbernya di laporan.

## Draf permintaan izin (kirim sendiri dari email resmi sekolah atau pembimbing)
RWF-2000 (kontak penulis ada di halaman GitHub `mchengny/RWF2000-Video-Database-for-Violence-Detection`) dan CCTV-Fights (halaman ROSE Lab NTU):

> Subject: Permohonan akses dataset [RWF-2000 / CCTV-Fights] untuk penelitian pendidikan
>
> Kepada Yth. peneliti [nama],
>
> Kami dari [SMP N 29 Semarang / nama tim] sedang mengembangkan sistem peringatan dini jatuh dan indikasi kekerasan fisik berbasis kamera untuk sekolah
> (proyek SAHABAT Sekolah, ISPO 2027). Sistem kami memakai estimasi pose, bukan wajah. Kami mohon izin mengakses dataset [nama] hanya untuk
> penelitian non-komersial: mengekstrak titik tubuh dan menguji model kami. Kami tidak akan menyebarkan videonya, hanya menyimpan jejak pose, dan
> akan mencantumkan sitasi serta pernyataan terima kasih sebagaimana disyaratkan.
>
> Terima kasih. Hormat kami, [nama, institusi, kontak].

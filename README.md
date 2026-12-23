<p align="center">
  <img src="assets/logo.svg" alt="Logo SAHABAT Sekolah" width="140">
</p>

<h1 align="center">SAHABAT Sekolah</h1>

<p align="center">
  Pendeteksi orang jatuh dan indikasi kekerasan fisik berbasis pose tubuh,<br>
  berjalan sepenuhnya di laptop sekolah tanpa kartu grafis dan tanpa internet.
</p>

<p align="center">
  <img alt="Windows 10/11" src="https://img.shields.io/badge/Windows-10%20%7C%2011-0078D6?logo=windows&logoColor=white">
  <img alt="Python 3.12" src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white">
  <img alt="YOLO11n-pose" src="https://img.shields.io/badge/YOLO11n-pose-111F68">
  <img alt="OpenVINO" src="https://img.shields.io/badge/OpenVINO-CPU-0071C5?logo=intel&logoColor=white">
  <img alt="Lisensi AGPL-3.0" src="https://img.shields.io/badge/lisensi-AGPL--3.0-2E7D32">
  <img alt="ISPO 2027" src="https://img.shields.io/badge/ISPO-2027-F2B233">
</p>

---

SAHABAT Sekolah menonton satu kamera, mengenali gerakan **jatuh** dan gerakan yang menyerupai **kekerasan fisik**
(memukul, menendang, mendorong, mencekik), lalu membunyikan alarm agar guru segera memeriksa. Sistem juga dapat
memberi peringatan ringan bila terdengar **kata kasar** dalam bahasa Indonesia, Inggris, atau Jawa.

Keputusan tetap berada di tangan guru. Sistem tidak mengenali wajah, tidak menentukan pelaku, dan tidak merekam
video terus-menerus; yang disimpan hanya klip pendek di sekitar setiap kejadian, di laptop itu sendiri.

Proyek ini dikembangkan untuk Indonesian Science Project Olympiad (ISPO) 2027, bidang Komputer,
oleh tim SMP Negeri 29 Semarang.

## Daftar isi

- [Menjalankan](#menjalankan)
- [Cara pakai](#cara-pakai)
- [Cara kerja](#cara-kerja)
- [Hasil pengujian](#hasil-pengujian)
- [Kebutuhan perangkat](#kebutuhan-perangkat)
- [Struktur folder](#struktur-folder)
- [Untuk pengembang](#untuk-pengembang)
- [Privasi](#privasi)
- [Batasan](#batasan)
- [Sumber data](#sumber-data)
- [Lisensi](#lisensi)

## Menjalankan

```bash
git clone https://github.com/naufaldenta/ISPO-PROYEK.git
```

Lalu buka folder `ISPO-PROYEK` dan klik dua kali **`Mulai SAHABAT.bat`**. Tidak perlu memasang Python atau
mengatur apa pun.

- **Penyalaan pertama** mengunduh Python dan pustaka sekitar 1 GB ke folder `runtime/`, ditambah model pengenal
  ucapan sekitar 150 MB. Butuh internet dan memakan waktu 10–30 menit, tergantung kecepatan koneksi. Jangan tutup
  jendela hitamnya sampai selesai.
- **Penyalaan berikutnya** langsung jalan dalam beberapa detik dan **tidak butuh internet**.
- Saat pertama menyala di sebuah laptop, SAHABAT mengukur kecepatan laptop beberapa detik, lalu memilih resolusi
  terbaik yang masih mencapai 10 penilaian per detik. Hasilnya disimpan, jadi pengukuran tidak diulang.

Tanpa Git, unduh lewat tombol **Code → Download ZIP**, ekstrak, lalu klik dua kali `Mulai SAHABAT.bat`.

> Bila persiapan pertama terputus, cukup jalankan `Mulai SAHABAT.bat` lagi. Bagian yang sudah selesai dilewati.

## Cara pakai

1. Setelah `Mulai SAHABAT.bat` dijalankan, browser terbuka sendiri dalam mode layar penuh.
2. Klik **Mulai**. Browser hanya mengizinkan bunyi alarm setelah ada satu klik.
3. Arahkan kamera agar **seluruh badan** orang terlihat, idealnya dari jarak **3–4 meter**.
4. Di tempat ramai (misalnya stan pameran), tekan **Zona** lalu klik sudut-sudut area peragaan. Pengunjung yang
   lewat di luar zona tidak akan memicu alarm. Tandai batas zona di lantai dengan lakban.

| Tampilan / tombol | Fungsi |
|---|---|
| Pita hijau **AMAN** | Tidak ada kejadian |
| Pita merah **JATUH TERDETEKSI** / **INDIKASI KEKERASAN TERDETEKSI** | Alarm menyala disertai bunyi |
| Pita abu-abu | Kamera terputus atau tidak ada orang yang bisa dinilai |
| Pita kuning | Peringatan kata kasar; hilang sendiri, kata disensor |
| **Sudah diperiksa** atau tombol **Spasi** | Mematikan alarm setelah guru memeriksa |
| **Senyap** | Mematikan bunyi alarm |
| **Perangkat** | Memilih kamera, mikrofon, video cadangan, dan volume alarm (ada tombol **Coba bunyi**) |
| **Kamera** | Menambah kamera CCTV (IP camera, channel DVR/NVR, HP, webcam, capture card, video simulasi) dan menyalakan **Mode CCTV** |
| **Riwayat** | Daftar kejadian dan pemutar inspeksi klip bukti; angka merah = kejadian baru yang belum dilihat |
| **Zona** | Menggambar area yang dipantau; orang yang titik tengah badannya di luar zona tidak dinilai |
| **HP / laptop lain** | Membuka layar ini dari HP atau laptop lain di WiFi yang sama (kode QR + kode akses) |
| **Kata kasar** atau tombol **M** | Menghidupkan / mematikan peringatan kata kasar |
| **Balik kiri-kanan** atau tombol **C** | Membalik gambar kamera |

**Buka di HP atau laptop lain.** Tekan **HP / laptop lain**, lalu nyalakan **Jaringan lokal**. Pindai kode QR dengan
kamera HP (atau buka alamat yang tertulis dan ketik kode aksesnya). HP harus tersambung ke WiFi yang sama dengan
laptop SAHABAT. Dari HP, guru bisa melihat layar, mendengar alarm, menekan **Sudah diperiksa**, dan membuka
**Riwayat**; pengaturan tetap hanya dari laptop SAHABAT. **Ganti kode akses** langsung memutus semua layar lain.

Bila HP hanya memuat terus:
1. Bila panel menampilkan kotak merah **Windows Firewall masih menutup akses dari HP**, tekan **Izinkan akses dari
   HP** lalu pilih **Ya** di jendela izin Windows. Cukup sekali per laptop. Aturan ini hanya membuka program SAHABAT
   untuk perangkat di jaringan lokal yang sama.
2. Pastikan HP memakai WiFi yang sama, bukan data seluler.
3. WiFi umum (kos, kafe, WiFi tamu sekolah) sering memblokir sesama perangkat. Nyalakan hotspot di HP guru,
   sambungkan laptop SAHABAT ke hotspot itu, lalu pindai kode QR yang baru.

**Menyambungkan CCTV atau IP camera.** Laptop SAHABAT harus tersambung ke jaringan yang sama dengan kamera atau
DVR/NVR, lewat kabel LAN atau WiFi. Tekan **Kamera**, lalu pilih salah satu cara:

- **Cari otomatis**: mencari kamera yang mendukung ONVIF di jaringan. Pilih kameranya, isi nama pengguna dan kata
  sandi, lalu tekan **Ambil alamat stream**. Banyak kamera dan DVR murah tidak mendukung pencarian ini.
- **Pilih merek**: isi IP, channel, nama pengguna, dan kata sandi. Merek yang tersedia: Hikvision/HiLook, Dahua,
  Uniview, TP-Link Tapo/VIGI, EZVIZ, Imou, DVR/NVR murah (XMeye/iCSee), dan HP Android dengan aplikasi
  **IP Webcam** (`http://<ip-hp>:8080/video`). Pilih **Substream** supaya laptop tidak berat.
- **Alamat lengkap**: tempel alamat `rtsp://…` atau `http://…` dari teknisi atau dari aplikasi kamera.
- **Capture card DVR**: untuk DVR tanpa jaringan, sambungkan keluaran HDMI DVR ke capture card USB.

Bila gambar berisi tampilan beberapa kamera sekaligus (mosaik DVR), pilih ukuran grid dan nomor ubinnya. Gambar
satu ubin berukuran kecil, jadi deteksinya kurang akurat dibanding channel kamera langsung.

Tekan **Tes sambungan** untuk melihat cuplikan, ukuran gambar, dan laju kamera, atau alasan gagalnya (misalnya kata
sandi salah, alamat tidak ditemukan, atau kamera tidak menjawab). Lalu tekan **Simpan** dan **Pakai**. Kamera
tersimpan juga muncul di daftar Kamera pada panel **Perangkat**. Kata sandi disimpan terenkripsi di laptop itu
(Windows DPAPI) dan tidak pernah ditampilkan; di laptop atau akun Windows lain, kata sandinya perlu diisi ulang.

Pola alamat tiap merek diambil dari dokumentasi pabrikan dan baru diuji dengan kamera tiruan. Bila satu merek
gagal, coba channel lain, matikan Substream, atau pakai **Alamat lengkap** dari aplikasi kamera.

**Mode CCTV: banyak kamera sekaligus.** Di panel **Kamera**, tandai kamera yang ikut dengan **Aktif di Mode CCTV**,
lalu tekan **Mode CCTV: hidup**. Layar berubah menjadi grid berisi semua kamera aktif. Ketuk satu kamera untuk
memperbesarnya; zona pantau digambar pada kamera yang sedang diperbesar. Untuk simulasi tanpa CCTV, kamera bisa
berupa webcam, HP, atau **Video (simulasi)** dari folder `video/`.

| Status di ubin | Arti |
|---|---|
| **dinilai penuh** | Ada orang: kamera dinilai 10 kali per detik, sama dengan Mode Pameran |
| **siaga** | Tidak ada orang: hanya gerakan yang dicek. Begitu ada gerak, kamera dinilai dalam ≤ 0,5 detik |
| **lambat** | Ada orang, tetapi komputer tidak sanggup menilai 10 kali per detik. Alarm tetap berbunyi, ditandai "(dinilai lambat)" |
| **terputus** | Kamera tidak mengirim gambar; SAHABAT mencoba menyambung lagi sendiri |

Pita alarm menyebut kamera dan jamnya, misalnya `JATUH TERDETEKSI — Kelas 7B — 10.42.13`. Bila beberapa kamera
beralarm, yang paling lama tampil lebih dulu; **Sudah diperiksa** memeriksa kamera itu, **Periksa semua** memeriksa
semuanya. Riwayat mencatat kamera tiap kejadian dan bisa disaring per kamera. Tandai **Prioritas** untuk kamera di
tempat rawan (misalnya tangga): kamera itu didahulukan bila komputer kewalahan.

Di CPU, setiap kamera dinilai dengan model dan pelacak yang sama persis dengan Mode Pameran, jadi akurasi per kamera
tidak berubah selama kamera itu dinilai penuh. Di GPU, model pose yang sama dijalankan lewat ONNX Runtime; hasilnya
setara karena lolos uji kesetaraan (angka deteksi sama), bukan karena jalurnya identik. Yang membatasi adalah tenaga komputer. Saat Mode CCTV dinyalakan, SAHABAT
mengukur komputernya dan menuliskan, misalnya, "CPU (OpenVINO): sanggup menilai 1 kamera penuh sekaligus". Laptop tanpa
kartu grafis biasanya hanya sanggup menilai **satu** kamera penuh sekaligus. Beberapa kamera tetap bisa dipantau karena
kamera kosong hampir tidak memakai tenaga, tetapi bila dua kamera ramai bersamaan, keduanya menjadi **lambat**. Untuk
pemasangan sungguhan dengan lebih dari 2 kamera, pakai komputer dengan kartu grafis.

**Kartu grafis (GPU) untuk Mode CCTV.** Mode CCTV bisa menjalankan model pose di kartu grafis NVIDIA, AMD, atau Intel
lewat DirectML. Mode Pameran tidak berubah dan tetap memakai CPU. Pilihannya ada di panel **Kamera**, **Perangkat hitung**:

| Pilihan | Yang dipakai |
|---|---|
| **Otomatis** (bawaan) | GPU tercepat, hanya bila sudah lolos uji kesetaraan dan memang lebih cepat dari CPU. Selain itu CPU |
| **GPU** | GPU tercepat walau belum lolos uji kesetaraan (ada peringatan). Bila GPU tidak ada, CPU dengan alasannya |
| **CPU** | Selalu CPU (OpenVINO), sama dengan Mode Pameran |

Pilihan berlaku saat Mode CCTV dinyalakan berikutnya. Laptop gaming sering punya dua kartu grafis (bawaan prosesor dan
GPU gaming). SAHABAT mencoba keduanya dan memakai yang tercepat. Bila GPU bermasalah saat berjalan (driver, kabel eGPU
dicabut, memori habis), Mode CCTV pindah ke CPU dan menuliskan alasannya. Saat pindah, penilaian berhenti beberapa
detik selagi model CPU dimuat; alarm yang sudah menyala tetap menyala.

Memasang paket GPU (sekali, sekitar 20 MB): saat penyalaan pertama SAHABAT menanyakannya bila ada kartu grafis
(tanpa jawaban dalam 20 detik dianggap "tidak", supaya persiapan tidak tertahan), atau jalankan
`scripts\siapkan_gpu.ps1`. Laptop pameran tanpa internet: jalankan skrip itu di rumah, lalu salin seluruh
folder SAHABAT lewat flashdisk.

GPU mempercepat langkah pose saja. Penilaian jatuh dan kekerasan (ciri gerak dan model kecil) tetap berjalan di CPU,
sekitar 30 ms per kamera di laptop pengembang. Jadi walau GPU-nya sangat cepat, batasnya sekitar 3 kamera penuh
sekaligus; prosesor yang lebih cepat menaikkan batas itu, dan kamera yang kosong tetap dipantau (siaga). Kartu grafis
bawaan prosesor yang lemah bisa lebih lambat dari CPU. Pilihan Otomatis mengukurnya dan tetap memakai CPU bila begitu.

**Posisi kamera (kamera tinggi).** Setiap kamera punya pilihan **Posisi kamera**: di form panel Kamera untuk
kamera CCTV, dan di **Perangkat** untuk kamera Mode Pameran.

| Posisi | Model yang dipakai |
|---|---|
| Setinggi dada/kepala (sekitar 1,2–1,8 m), bawaan | Model sekarang |
| Tinggi, di pojok atau langit-langit (sekitar 2,2–3 m) | Model kamera tinggi bila sudah lolos uji; bila belum, model sekarang dengan peringatan "Akurasi untuk kamera tinggi belum teruji." |
| Dekat / lomba, setengah badan (sekitar 1–2,5 m) | Model sekarang dengan konfirmasi kekerasan berbasis waktu dan peringatan bila penilaian di bawah 8 per detik. Belum seandal kamera 3–4 m. Bisa dikalibrasi dari rekaman di posisi kamera lomba (`scripts\latih_model_lomba.bat`, butuh dataset pengembang) |

Model kamera tinggi hanya dipasang bila, pada data kamera tinggi yang tidak ikut dilatih, ia menangkap lebih banyak
kejadian tanpa menambah alarm keliru. Uji 20 November dengan dataset terbuka belum meloloskannya. Kandidat kekerasan
menangkap 96 dari 324 kekerasan kamera tinggi, dibanding 66 untuk model sekarang, tetapi alarm keliru di klip biasa
ikut naik. Jadi profil tinggi masih **eksperimen** sampai diuji dengan rekaman sekolah (lihat "Merekam di sekolah").
Untuk jatuh dari kamera tinggi, aturan khusus "turun ke bawah gambar" tetap bekerja di kedua posisi.

**Asisten pemasangan.** Saat memasang kamera, buka **Perangkat** (Mode Pameran) atau perbesar ubin kamera (Mode CCTV).
Baris **Pemasangan** memberi petunjuk dari pose 30 detik terakhir, misalnya "Badan terlihat utuh: 92%", "Orang
terlalu kecil, dekatkan kamera atau pakai lensa lebih sempit", "Kamera terlalu menunduk", atau "Kaki sering terpotong,
naikkan atau mundurkan kamera". Minta satu orang berjalan di depan kamera saat menyetelnya.

Layar HP / laptop lain (jaringan lokal) menampilkan grid yang sama dengan gambar kecil 5 fps supaya WiFi tidak berat.
Menyalakan Mode CCTV, mengubah kamera, dan menggambar zona tetap hanya dari laptop SAHABAT. Mode CCTV yang dinyalakan
diingat dan menyala lagi saat SAHABAT dimulai ulang.

**Melihat ulang kejadian (inspeksi).** Tekan **Riwayat**, lalu pilih kejadian. Klip bukti diputar di pemutar inspeksi:

- **Gerak lambat** 0,25×, 0,5×, 1×; **jeda** dan **maju/mundur satu frame** (tombol atau ← / →, spasi = putar/jeda).
- **Garis waktu**: penanda merah = detik kejadian, penanda jingga = saat penilai di atas ambang. Klik untuk melompat.
- **Perbesar**: gulir atau cubit; seret untuk menggeser; **Ukuran asli** untuk kembali.
- **Kerangka** bisa disembunyikan untuk melihat gambar asli, dan **Sorot orang terlibat** meredupkan orang lain.
- **Kamera lain pada saat itu** (Mode CCTV): membuka klip kamera lain pada detik yang sama.
- **Simpan gambar** (PNG) dan **Unduh MP4**, lengkap dengan nama kamera dan jam, untuk laporan ke wali kelas atau
  kepala sekolah.
- **Tindak lanjut**: tandai **Kejadian benar**, **Alarm keliru**, atau **Perlu tindak lanjut**, dan tulis catatan
  singkat. Ringkasannya tampil di bawah daftar kejadian dan berguna untuk menghitung alarm keliru di pemakaian nyata.

SAHABAT membantu melihat ulang; keputusan tetap di tangan guru. Dari HP / laptop lain, klip bisa diputar, diperlambat,
dan diperbesar, tetapi simpan gambar, unduh MP4, dan tanda tindak lanjut hanya dari laptop SAHABAT. Klip lama (sebelum
fitur ini) tetap bisa diputar; kerangkanya sudah tergambar sehingga tidak bisa disembunyikan.

**Video cadangan.** Bila kamera bermasalah saat demo, buka **Perangkat**, tekan **Tambah video…** (atau salin video
ke folder `video/` lalu **Cari ulang**), pilih videonya di daftar Kamera, lalu **Terapkan**. Video diputar berulang
dan dinilai seperti kamera. Pilihan ini hanya untuk sesi itu; saat dinyalakan ulang, SAHABAT kembali ke kamera.

`Mulai SAHABAT (rekam uji).bat` menyalakan mode uji yang **menyimpan video kamera** di `data/rekaman` untuk
penyetelan. Pakai hanya dengan izin semua orang yang terekam, lalu hapus rekamannya setelah selesai.

**Merekam di sekolah (kamera tinggi).** Rekam uji memakai kamera yang dipilih di **Perangkat**, termasuk IP camera
atau channel DVR dari panel Kamera, jadi CCTV sekolah bisa direkam langsung (dengan izin). Atur **Posisi kamera**
sebelum merekam; posisi dan nama kamera tersimpan di `meta.json` rekaman.

1. `Mulai SAHABAT (rekam uji).bat`: peragakan adegan (jatuh, kekerasan, biasa) dan tekan tanda J/K/B sesudah
   tiap adegan.
2. `Mulai SAHABAT (rekam kegiatan biasa).bat`: rekam 10 menit kegiatan sehari-hari tanpa adegan, untuk mengukur
   alarm keliru per jam.
3. Untuk pengembang:

   ```powershell
   runtime\python\python.exe -m latih.kamera_tinggi sekolah data\rekaman\<sesi> data\rekaman\<sesi2> --latih
   ```

   Perintah ini mengukur model sekarang dan model kamera tinggi pada rekaman itu, melatih ulang model kekerasan
   kamera tinggi dengan rekaman itu (tiap ulangan dinilai model yang tidak melihatnya), lalu menulis laporan di
   `docs/uji/`. Tambahkan `--pasang` untuk memasang model bila lolos.

## Cara kerja

<p align="center">
  <img src="assets/alur-sistem.png" alt="Alur kerja SAHABAT Sekolah" width="620">
</p>

1. **YOLO11n-pose** (diekspor ke OpenVINO agar cepat di CPU) mengambil 17 titik tubuh setiap orang di gambar.
2. **ByteTrack** memberi nomor tetap pada setiap orang selama ia terlihat, sehingga geraknya dapat diikuti.
3. Riwayat gerak dinilai **10 kali per detik** oleh dua penilai *gradient boosting*:
   - **Jatuh** per orang, dari gerak 2 detik terakhir: turunnya pinggul, perubahan sudut badan, dan lamanya bertahan
     di bawah. Aturan tambahan menangani orang yang jatuh keluar dari bagian bawah gambar.
   - **Kekerasan** per pasangan orang yang berdekatan, dari 82 ciri gerak dalam 1 detik. Satu orang yang meninju udara
     sendirian tidak dianggap kekerasan.
4. **Konfirmasi** mencegah alarm berkedip: jatuh menyala bila 3 dari 5 penilaian terakhir melewati ambang 0,9,
   kekerasan bila 6 dari 10 penilaian melewati ambang 0,8.
5. Jalur suara terpisah memakai **Whisper base** secara lokal untuk mengenali ucapan, lalu mencocokkannya dengan
   daftar di `kata-kasar.txt`.

Semua ukuran gerak dihitung relatif terhadap ukuran badan, jadi orang dewasa dan anak dinilai setara dan jarak ke
kamera tidak berpengaruh.

## Hasil pengujian

Hasil model yang terpasang, diukur pada video lewat jalur yang sama dengan siaran langsung.

| Data uji | Tertangkap | Alarm keliru |
|---|---:|---:|
| **Kekerasan** (ambang 0,8) | | |
| RLVS, bagian uji | 27/39 (69%) | 0/21 (0%) |
| AIRTLab, bagian uji | 28/34 (82%) | 10/24 (42%) |
| Rekaman sendiri, kamera 3–4 m | 32/37 (86%) | 4/21 (19%) |
| Bus Violence (kamera CCTV dari atas) | 8/140 (6%) | 2/140 (1%) |
| **Jatuh** (ambang 0,9) | | |
| CAUCAFall, subjek 9–10 | 8/10 (80%) | 3/10 (30%) |
| UR Fall | 78/90 (87%) | 13/120 (11%) |
| GMDCSA-24 (webcam laptop) | 71/77 (92%) | 1/81 (1%) |
| Le2i | 12/12 (100%) | 3/8 (38%) |

UR Fall dan GMDCSA-24 ikut dipakai dalam pelatihan, jadi angkanya cenderung lebih tinggi daripada keadaan sebenarnya.
Kamera yang dipasang tinggi dan melihat dari atas (Bus Violence, AIRTLab) masih menjadi kelemahan.

### Eksperimen A/B/C

Tiga konfigurasi dibandingkan dengan model, data latih, dan ambang yang sama: **A** melihat pose satu frame,
**B** melihat urutan gerak 1–2 detik, **C** adalah B ditambah konfirmasi (alarm baru muncul bila 3 dari 5 penilaian
jatuh atau 6 dari 10 penilaian kekerasan melewati ambang). Diuji pada data yang tidak dipakai melatih: 22 kejadian
jatuh, 250 kejadian kekerasan, dan 28 menit rekaman kegiatan biasa.

| | A | B | C | Aplikasi (C + aturan) |
|---|---:|---:|---:|---:|
| F1 jatuh | 0,25 | 0,73 | 0,77 | 0,83 |
| F1 kekerasan | 0,44 | 0,56 | 0,51 | 0,51 |
| Alarm keliru per jam, jatuh / kekerasan | 222 / 228 | 12,8 / 156 | 6,4 / 29,9 | – / 34,1 |
| Waktu peringatan jatuh (median) | 1,03 dtk | 0,96 dtk | 1,29 dtk | 1,22 dtk |

Urutan gerak (B) jauh lebih baik daripada satu frame (A). Konfirmasi (C) memangkas alarm keliru per jam sekitar
separuh pada jatuh dan lima kali lipat pada kekerasan, dengan harga recall yang turun dan peringatan jatuh sekitar
0,3 detik lebih lambat.

<p align="center">
  <img src="assets/eksperimen-abc.png" alt="Hasil eksperimen A/B/C" width="760">
</p>

### YOLO11n dibandingkan YOLO26n

Seluruh dataset diekstrak ulang dengan YOLO26n, lalu kedua penilai dilatih ulang dengan resep yang sama. Kecepatan
keduanya sama (sekitar 15 frame per detik di CPU), tetapi YOLO26n menurunkan hasil di sebagian besar data uji,
terutama jatuh di UR Fall (78 → 63 dari 90) dan kekerasan di RLVS (28 → 21 dari 39). Karena itu SAHABAT tetap
memakai YOLO11n. YOLO11s juga dicoba, tetapi hanya mencapai 5,9 frame per detik.

<p align="center">
  <img src="assets/benchmark-yolo.png" alt="Perbandingan YOLO11n dan YOLO26n" width="720">
</p>

Rincian lengkap ada di [Laporan Teknis SAHABAT Sekolah](docs/Laporan-Teknis-SAHABAT-Sekolah.docx).

## Kebutuhan perangkat

| | Minimal | Dipakai saat pengembangan |
|---|---|---|
| Sistem operasi | Windows 10/11 64-bit | Windows 11 |
| Prosesor | 4 inti, setara Intel Core i5 / Ryzen 5 | AMD Ryzen 5 3550H |
| RAM | 8 GB | 14 GB |
| Kartu grafis | Tidak perlu. Mode CCTV dengan lebih dari 2 kamera: GPU dengan DirectML (NVIDIA/AMD/Intel) | Radeon Vega 8 terpadu (Mode CCTV, uji GPU) |
| Ruang disk | 3 GB | |
| Kamera | Webcam USB atau bawaan laptop, IP camera, atau channel DVR/NVR (RTSP) | Webcam bawaan |
| Internet | Hanya saat penyalaan pertama | |

Di laptop pengembang, model pose berjalan 18,7 frame per detik pada resolusi 416 dan penilaian kedua model memakan
sekitar 19 ms untuk dua orang. Bila laptop terlalu lambat, layar menampilkan peringatan.

## Struktur folder

```
ISPO-PROYEK/
├── Mulai SAHABAT.bat              Menjalankan aplikasi (dan persiapan pertama)
├── Mulai SAHABAT (rekam uji).bat  Mode uji dengan perekaman video
├── Mulai SAHABAT (rekam kegiatan biasa).bat  Rekam kegiatan biasa untuk alarm keliru per jam
├── kata-kasar.txt                 Daftar kata untuk peringatan kata kasar (Indonesia); kata-kasar-en/zh/th.txt: Inggris, Mandarin, Thai
├── sahabat/                       Kode aplikasi dan halaman layar guru (sahabat/web)
├── models/                        Model pose YOLO11n (OpenVINO) dan penilai jatuh/kekerasan
├── latih/                         Alat ekstraksi pose, pelatihan, dan pengukuran model
├── tests/                         Pengujian otomatis
├── scripts/                       Persiapan runtime dan pembuat paket portabel
├── docs/                          Laporan teknis
└── assets/                        Logo dan gambar README
```

Folder `runtime/`, `data/`, dan `video/` dibuat otomatis dan tidak ikut repositori.

## Untuk pengembang

Semua perintah dijalankan dari folder proyek setelah persiapan pertama selesai.

```bash
runtime\python\python.exe -m pytest -q
```

Membuat folder portabel untuk disalin ke laptop lain lewat flashdisk, tanpa internet di laptop tujuan:

```bash
powershell -ExecutionPolicy Bypass -File scripts\buat_paket.ps1 -Tujuan D:\SAHABAT
```

Alat pelatihan ada di `latih/`. Eksperimen A/B/C diulang dengan `runtime\python\python.exe -m latih.eksperimen_abc latih`
lalu `... ukur` (butuh dataset di `D:\sahabat-data`). Dataset tidak disertakan karena ukuran dan lisensinya; unduh dari sumber aslinya
(lihat [Sumber data](#sumber-data)). Contoh memutar ulang rekaman uji dengan ambang lain:

```bash
runtime\python\python.exe -m latih.putar data\rekaman\<folder-rekaman> --set violence_threshold=0.85
```

### Validator kedua jatuh: sensor WiFi RuView (opsional)

Bila ada node ESP32-S3 dengan [RuView](https://github.com/ruvnet/RuView), SAHABAT bisa memakainya sebagai pembanding
kamera untuk jatuh. Nyalakan dengan mengisi `SAHABAT_RUVIEW_URL` (mis. `ws://192.168.1.20:3001/ws/sensing`, token opsional
di `SAHABAT_RUVIEW_TOKEN`) sebelum menjalankan SAHABAT. Tanpa variabel itu tidak ada yang berubah.

- Jatuh kamera yang juga dinyatakan RuView dalam 6 detik: sumber kejadian di Riwayat menjadi `...+ruview`.
- Jatuh yang hanya dinyatakan RuView: dicatat diam-diam di Riwayat (sumber `ruview`, tanpa alarm) supaya guru bisa menandai
  benar atau keliru.
- RuView tidak pernah membunyikan alarm sendiri. Belum ada angka akurasi jatuh RuView yang tervalidasi, jadi keluarannya
  dianggap indikasi pendukung. Berlaku untuk Mode Pameran; Mode CCTV belum memetakan node ke kamera.

**Hasil uji (Desember 2026; satu ESP32-S3, RuView 0.8.16, satu kamera): belum layak dipakai.** Papan, server, dan sambungan
ke SAHABAT berfungsi (30-40 paket per detik), tetapi: (1) pose tubuh tidak ada karena tidak ada model yang dimuat (semua
titik berkeyakinan 0,0); (2) jumlah orang keliru (2 untuk satu orang); (3) `motion_energy` tidak membedakan berjalan dari
diam (dua putaran bergantian, 29 sampel per tahap, p = 0,40, arah terbalik antar putaran, simpangan baku sekitar 5);
(4) `fall_detected` sendiri **belum diuji** terhadap jatuh terarah. Alat uji ada di `latih/ruview_uji.py`.

### Validator kedua: suara (opsional)

Isi `SAHABAT_SUARA=1` sebelum menjalankan SAHABAT untuk membaca level dan jenis suara dari mikrofon sebagai penguat kamera.
Hanya lonjakan **teriak** (keras, tinggi, bertahan) dan **benturan** (mendadak, cepat reda) yang dikenali, di memori;
tidak ada suara yang direkam dan tidak ada transkrip. Kejadian kamera yang ditemani suara dalam 6 detik diberi akhiran
`+suara` pada sumbernya di Riwayat (jatuh hanya ditemani benturan). Suara tanpa kamera tidak dicatat dan tidak pernah
membunyikan alarm. Selama menyala, mikrofon tetap terbuka walau peringatan kata kasar dimatikan.

Ambang bawaan adalah tebakan awal yang belum divalidasi pada rekaman kelas, dan level mutlaknya bergantung pada
penguatan mikrofon. Ukur gunanya dari Riwayat: bandingkan tanda guru pada kejadian `+suara` dengan yang tanpa suara.

### Pendapat kedua AI untuk kekerasan (opsional, eksperimental)

Mati secara bawaan. Dinyalakan dengan `SAHABAT_AI=1` dan berkas kunci API di `~/.config/sahabat/ai.key` (di luar repo; jangan
pernah dimasukkan ke kode atau pengaturan). Model dan alamat bisa diganti lewat `SAHABAT_AI_MODEL` dan `SAHABAT_AI_URL`
(format Chat Completions, mis. SumoPod). Batas panggilan per hari: `SAHABAT_AI_BATAS_HARI` (bawaan 200).

Yang dikirim hanya beberapa frame di sekitar kejadian dengan **kepala dipikselkan**; frame tanpa orang terdeteksi atau yang
tidak bisa disamarkan tidak dikirim. Penyamaran hanya mencakup yang terdeteksi YOLO-pose, jadi ini mengurangi risiko, bukan
menghapusnya. Layar menampilkan tanda "AI cloud" selama aktif. Gunakan hanya dengan persetujuan sekolah dan orang tua.

- **Mode anotasi (bawaan saat aktif):** alarm tetap berbunyi seketika; pendapat AI dan alasannya dicatat di Riwayat.
- **Mode redam (`SAHABAT_AI_REDAM=1`):** alarm kekerasan ditahan sampai AI menjawab (maksimal `SAHABAT_AI_TUNGGU_S`, bawaan 10
  detik) dan hanya diredam bila AI yakin ini **bukan** kekerasan (`SAHABAT_AI_AMBANG`, bawaan 0,8). Ragu, gagal, terlambat,
  pemutus aktif, batas harian habis, atau kamera terputus **membunyikan alarm**. Kejadian yang diredam tetap tercatat di
  Riwayat. **Jatuh tidak pernah ditahan.** Jangan nyalakan mode ini sebelum diuji pada adegan dua orang (lihat di bawah).

**Menjalankan.** Windows: simpan kunci di `%USERPROFILE%\.config\sahabat\ai.key`, lalu klik dua kali
**`Mulai SAHABAT (AI).bat`**. macOS/Linux: simpan kunci di `~/.config/sahabat/ai.key` (izin 600), lalu
`SAHABAT_AI=1 python -m sahabat`. Setelah menyala, tombol **AI** di layar membuka panel status, pilihan mode (mode redam
butuh centang persetujuan dan hanya bisa diubah dari laptop SAHABAT), pemeriksaan keselamatan yang disilangperiksa dengan
tanda guru, dan pendapat terbaru beserta alasannya. Tabel perbandingan model untuk naskah:
`python -m latih.ai_tabel hasil.json --out tabel.md`.

Uji sebelum memakai: `python -m latih.rekam_adegan KELUAR` (dua pemeran bersetuju, kepala dipikselkan sebelum disimpan), periksa
gambarnya, lalu `python -m latih.ai_uji nilai KELUAR --model ... --out hasil.json`. Aturan lulus yang diusulkan: kejadian benar
yang tetap berbunyi paling sedikit 95% dan alarm keliru yang teredam paling sedikit 50%. Uji awal satu orang (Desember 2026)
hanya membuktikan sambungan dan bahwa model tidak mengarang kekerasan dari gerakan satu orang; sensitivitas pada kekerasan dua
orang **belum teruji**.

## Privasi

- Semua pemrosesan terjadi di laptop. Tidak ada gambar atau suara yang dikirim ke internet.
- Video tidak direkam terus-menerus. Setiap kejadian menyimpan satu klip bukti pendek (8 detik sebelum sampai
  5 detik sesudah, gambar asli ditambah data kerangka tubuh) di `data/riwayat`, hanya di laptop itu sendiri, dan terhapus otomatis
  setelah 7 hari. Penyimpanan klip bisa dimatikan dari panel **Riwayat**; kejadian tetap dicatat tanpa video.
- Log penilaian berupa angka disimpan di `data/log` dan dihapus otomatis setelah 14 hari.
- Daftar kamera CCTV disimpan di `data/kamera.json` dengan kata sandi terenkripsi. Alamat yang tampil di layar
  dan di pesan galat selalu disamarkan (`rtsp://admin:••••@…`).
- Akses dari jaringan lokal mati secara bawaan. Bila dinyalakan, gambar hanya dikirim ke perangkat di jaringan yang
  sama yang memakai kode akses, tidak pernah ke internet.
- Sistem tidak mengenali wajah atau identitas. Nomor orang hanya berlaku selama orang itu terlihat.
- Mode rekam uji menyimpan video; pakai hanya dengan izin semua orang yang terekam.

## Batasan

- Kamera harus melihat seluruh badan dari jarak sekitar 3–4 meter. Kamera yang terlalu dekat atau dari atas
  menurunkan hasil.
- Berbaring dengan sengaja, duduk cepat di lantai, dan push-up dapat terbaca sebagai jatuh.
- Kuncian atau cekikan belum dapat dibedakan dari tepukan bahu atau rangkulan.
- Peringatan kata kasar hanya andal bila pembicara berada sekitar 0,5 meter dari mikrofon di ruangan tenang.
- Pemeran data pelatihan semuanya dewasa; hasil pada siswa SMP belum diuji.

Angka di atas adalah hasil uji, bukan jaminan ketepatan 100% di setiap tempat.

## Sumber data

Model dilatih dan diuji dengan data berikut. Video tidak disertakan di repositori ini.

| Dataset | Pemakaian | Sumber |
|---|---|---|
| NTU RGB+D 120 (titik tubuh 2D) | Latih jatuh dan kekerasan | Shahroudy dkk. (2016); Liu dkk. (2020) |
| UT-Interaction | Latih kekerasan | Ryoo & Aggarwal (2010) |
| RLVS | Latih dan uji kekerasan | Soliman dkk. (2019) |
| AIRTLab | Latih dan uji kekerasan | Bianculli dkk. (2020), *Data in Brief* 33 |
| Bus Violence | Uji kekerasan | Ciampi dkk. (2022) |
| UR Fall Detection | Latih dan uji jatuh | Kwolek & Kepski (2014), CC BY-NC-SA 4.0 |
| GMDCSA-24 | Latih dan uji jatuh | Alam dkk. (2024), CC BY 4.0 |
| CAUCAFall | Latih dan uji jatuh | Eraso dkk. (2022) |
| Le2i Fall Detection | Uji jatuh | Charfi dkk. (2013) |

## Lisensi

Kode SAHABAT Sekolah dirilis di bawah [GNU Affero General Public License v3.0](LICENSE), mengikuti lisensi
[Ultralytics YOLO](https://github.com/ultralytics/ultralytics) yang dipakai sistem ini.

Model penilai di `models/` dilatih sebagian dari data berlisensi non-komersial (UR Fall, CC BY-NC-SA 4.0), sehingga
hanya boleh dipakai untuk pendidikan dan penelitian non-komersial.

<p align="center">
  <sub>Tim ISPO 2027 · SMP Negeri 29 Semarang</sub>
</p>

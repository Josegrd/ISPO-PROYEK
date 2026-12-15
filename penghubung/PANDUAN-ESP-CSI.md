# Sensor WiFi (ESP32-S3 + esp-csi): alur, pemasangan, dan cara mengujinya

> **Baru mulai?** Ikuti panduan awal-sampai-akhir di [docs/SETUP-ESP32.md](../docs/SETUP-ESP32.md) (flash firmware RuView, WiFi, hubungkan ke web, kalibrasi). Dokumen ini lebih teknis.

Sensor ini **menambah** kamera dengan satu parameter lain: seberapa besar sinyal WiFi di ruangan bergoyang karena ada gerakan. Ia
**tidak mendeteksi jatuh**, tidak mendeteksi orang yang diam sempurna, dan **tidak pernah membunyikan alarm**. Nilainya baru dipercaya setelah
lolos uji di ruangan Anda sendiri (lihat bagian 4).

## 1. Alur

```
Router WiFi ──sinyal── ESP32-S3 (firmware esp-csi: csi_recv_router)
                           │  kabel USB (port UART)
                           ▼
              Komputer penghubung  (sama dengan yang membaca CCTV)
              • membaca baris CSI_DATA tiap paket
              • menghitung "turbulensi" tiap 1 detik, membandingkan dengan dasar ruangan tenang
              • mengirim RINGKASAN saja: status, skor, paket/dtk, RSSI
                           │  internet (https, sambungan KELUAR)
                           ▼
                    Server ispo.osaosi.id  ──►  halaman guru (di jaringan mana pun)
```

- Data CSI mentah **tidak pernah keluar** dari komputer penghubung. Yang dikirim hanya ±100 byte per detik per sensor.
- Satu penghubung boleh membawa kamera **dan** sensor sekaligus, atau sensor saja.
- Sensor yang melapor muncul di halaman guru; bila penghubung mati, chip-nya langsung hilang.

## 2. Tampilan di halaman guru
Baris chip di bawah tombol atas, satu per sensor:

| Chip | Arti |
|---|---|
| ● hijau `Wi-Fi Kelas 7A: tenang` | Sinyal stabil sama seperti saat dasar direkam |
| ● kuning `Wi-Fi Kelas 7A: ada gerakan · 6.8σ` | Sinyal bergoyang jauh di atas dasar (skor σ = berapa kali sebaran ruangan tenang) |
| ● abu `belum dikalibrasi` | Dasar ruangan belum direkam: langkah 3.4 |
| ● abu `tanpa data` | Tidak ada paket >3 detik (kabel, port, atau papan mati) atau tidak ada pembaruan >5 detik |

Arahkan kursor ke chip untuk melihat paket per detik dan RSSI. Chip tidak membunyikan apa pun dan tidak mengubah status alarm kamera.

## 3. Pemasangan

**3.1 Perangkat keras.** Satu ESP32-S3 dan kabel USB data. Papan memakai dua port USB: pakai **port UART** (lewat chip penerjemah
USB-serial), **bukan** port USB-JTAG bawaan chip. Dokumentasi esp-csi menyebut hal ini untuk contoh `console_test`.
Router WiFi biasa cukup sebagai pemancar.

**3.2 Firmware.** Gunakan contoh resmi `csi_recv_router` dari repositori esp-csi Espressif:
```
cd esp-csi/examples/get-started/csi_recv_router
idf.py set-target esp32s3
idf.py menuconfig        # isi SSID dan kata sandi WiFi router di menu konfigurasi contoh
idf.py build flash monitor
```
Papan terhubung ke router dan mengirim ping supaya router menjawab; dari jawaban itulah CSI diukur. Keluarannya berupa baris `CSI_DATA,...`
di serial. Versi ESP-IDF yang dipakai contoh lain (`console_test`) adalah 5.0.2 atau lebih baru; cek README contoh yang Anda pakai.
Setelah memastikan baris `CSI_DATA` tampil di `monitor`, tutup monitor (hanya satu program boleh memakai port).

**3.3 Sambungkan ke penghubung.**
```
.venv/bin/pip install pyserial
.venv/bin/python -m penghubung sensor porta                       # cari nama port papan
.venv/bin/python -m penghubung sensor tambah --nama "Kelas 7A" --port /dev/cu.usbserial-0001
.venv/bin/python -m penghubung sensor live --detik 15              # harus tampil paket/dtk > 0
```
Bila `paket/dtk` tetap 0 atau keluaran acak-acakan, coba `--baud 115200` (dokumentasi esp-csi tidak menyebut baud rate pembacaan; bawaan di sini 921600).

**3.4 Kalibrasi dasar.** Kosongkan ruangan atau duduk tanpa bergerak, lalu:
```
.venv/bin/python -m penghubung sensor kalibrasi --detik 30
```
Ulangi bila papan atau router dipindah, atau perabot ruangan berubah banyak.

**3.5 Jalankan.** `python -m penghubung jalan` seperti biasa: kamera dan sensor berjalan bersama, dan chip muncul di halaman guru.
Penghubung hanya untuk sensor (tanpa kamera) juga bisa.

## 3b. Jalur B: papan yang SUDAH berfirmware RuView (tanpa flash ulang)
Firmware RuView `esp32-csi-node` tidak memakai serial untuk CSI: log tampil di serial, tetapi CSI dikirim lewat **WiFi (UDP) ke alamat komputer
yang diset di papan** (`target_ip`, port 5005 pada papan yang diamati). Diamati langsung pada papan v0.8.16: ±32 paket per detik, penanda
`0xC5110001`, 192 subcarrier per paket (404 byte). Adaptor ini bisa membacanya langsung:
```
.venv/bin/python -m penghubung sensor tambah --nama "Papan 1" --port udp:5005@192.168.100.40
.venv/bin/python -m penghubung sensor live --detik 15
```
- `192.168.100.40` = alamat WiFi papan (lihat log papan atau daftar perangkat router); hanya paket dari alamat itu diterima.
- Komputer yang menjalankan penghubung harus **sama dengan `target_ip` di papan**. Kalau penghubung dipindah ke PC sekolah, ubah `target_ip` papan.
- Hanya satu program boleh mendengarkan UDP 5005: matikan server RuView bila sedang berjalan.
- Paket jenis lain dari firmware (vitals dan sebagainya) dihitung dan diabaikan.
- **Jangan membuka port serial papan ini sembarangan:** membuka port bisa mereset papan (DTR/RTS). Adaptor ini sudah mematikannya sebelum membuka.
- Bingkai 192 subcarrier terdiri dari tiga blok 64 (bagian sinyal yang berbeda) dengan tingkat derau sangat berbeda; blok ketiga paling berderau.
  Cara menghitung skor yang terbaik dipilih dari data berlabel (uji di bawah), bukan ditebak.

## 3c. Tampil di aplikasi lokal (satu layar dengan kamera)
Sensor yang sama (daftar dari `sensor tambah`) bisa tampil sebagai chip di aplikasi lokal, dengan teks dan warna yang sama dengan halaman cloud:
```
SAHABAT_SENSOR=1 .venv/bin/python -m sahabat        # Windows: set SAHABAT_SENSOR=1 lalu jalankan seperti biasa
```
- Hanya menampilkan; tidak membunyikan alarm dan tidak mengubah bar kamera.
- Satu sensor hanya boleh dibaca satu program: jangan jalankan `penghubung jalan` dengan sensor yang sama bersamaan (yang kedua dilewati dengan pesan).
- Jalur ujung ke ujung (paket UDP berformat RuView -> penghubung -> chip di halaman web) sudah diuji dengan pengirim SIMULASI, bukan papan asli:
  tenang lalu gerak berubah dari "tenang" ke "ada gerakan". Itu membuktikan kode tampilannya, bukan kemampuan papan atau ambangnya.

## 3d. Port USB papan: pilih yang mana
ESP32-S3 punya dua port. Port **UART** (lewat chip penerjemah) dipakai log dan flash; membuka port ini dari program bisa mereset papan lewat DTR/RTS.
Port **USB** bawaan chip (muncul sebagai "Espressif Device", `/dev/cu.usbmodem...`) tidak punya jalur reset lewat DTR/RTS. Firmware RuView mengirim CSI lewat
WiFi (UDP), jadi papan harus tersambung WiFi dan `target_ip` papan harus alamat komputer ini; tanpa itu chip akan "tanpa data".

## 3e. Deteksi bawaan RuView (paket vitals) di web
Firmware RuView mengolah CSI di dalam papan dan mengirim paket "vitals" 32 byte (penanda `0xC5110002`, ±1 per detik): kehadiran, jumlah orang, gerak,
energi gerak, napas, detak, dan bendera jatuh. Penghubung membacanya sebagai `rv` dan menampilkannya di chip ("RuView: kosong/ada orang") dan di panel
sensor (klik chip; ada grafik energi gerak) berdampingan dengan skor turbulensi buatan kita. Format dibaca dari `edge_processing.h` firmware v0.8.16 dan
dicocokkan dengan paket nyata dari papan.
- Semua ini **estimasi firmware, belum divalidasi di proyek ini.** Pada papan uji, RuView melaporkan "orang 0" sekaligus napas 28/menit dan detak 70/menit:
  angka napas dan detak tidak bermakna tanpa orang dan bukan data medis. Jumlah orang dan bendera jatuh bisa keliru.
- Tidak ada yang membunyikan alarm atau mengubah status kamera.
- `sensor uji` kini juga menilai energi gerak RuView pada fase diam lawan jalan (AUC, nilai p, dan detik "ada orang"), supaya kedua penilai bisa dibandingkan.
- Hanya jalur UDP firmware RuView yang membawa paket vitals; jalur serial esp-csi tidak.

## 4. Uji sebelum dipercaya (wajib)
```
.venv/bin/python -m penghubung sensor uji --detik 30 [--rekam uji.csv]
```
Empat fase berpandu (diam, jalan, jalan, diam; dua putaran bergantian) lalu mencetak AUC, nilai p, dan rata-rata tiap fase.
**Lolos hanya bila** di kedua putaran gerak lebih tinggi dari diam, AUC ≥ 0,85, dan p < 0,01. Kalau tidak lolos, penghubung mengatakannya terus terang
(kode keluar 2); jangan dipakai sebagai dasar keputusan. Ubah posisi papan atau router lalu ulangi. Uji RuView sebelumnya tidak lolos dengan cara serupa.
`--rekam` menyimpan ringkasan per detik ke CSV. `--mentah berkas.npz` menyimpan amplitudo mentah berlabel diam/jalan (hanya angka amplitudo, waktu, dan
label) supaya beberapa cara menghitung skor dibandingkan pada data yang sama.

## 5. Batas yang jujur
- Mendeteksi **gerak** di dekat jalur sinyal antara papan dan router. Orang yang diam akhirnya terbaca "tenang"; jatuh tidak dibedakan dari gerak lain.
- Ambang awal (skor ≥ 4σ dua detik berturut-turut untuk masuk, < 2σ tiga detik untuk keluar) adalah tebakan, belum dikalibrasi pada rekaman Anda.
- Format baris `CSI_DATA` (25 kolom) mengikuti dokumentasi esp-csi; tes dibuat dengan baris sintetis dan **belum diuji dengan papan sungguhan**. Urutan
  pasangan imajiner/real tidak disebut dokumentasi, tetapi tidak berpengaruh karena yang dipakai amplitudo.
- Versi firmware esp-csi berubah; bila kolomnya bergeser, baris dibuang (dihitung sebagai "tak dikenal"), bukan salah dibaca.
- Satu sensor = satu jalur sinyal. Untuk ruangan besar butuh lebih dari satu papan, dan mengatur letaknya adalah bagian terbesar dari pekerjaan ini.
- Ini data tambahan untuk guru dan untuk penelitian. Jangan mengklaim "mendeteksi jatuh dengan WiFi" di laporan lomba tanpa hasil uji yang mendukungnya.

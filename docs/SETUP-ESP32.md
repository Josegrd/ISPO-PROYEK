# Setup ESP32-S3 (sensor WiFi RuView) dari nol, langkah demi langkah

Hasil akhir: papan ESP32-S3 membaca sinyal WiFi di ruangan, dan statusnya ("tenang" / "ada gerakan", plus deteksi RuView) tampil sebagai chip di halaman
SAHABAT (lokal dan cloud). Sensor ini **hanya indikator**: tidak mendeteksi jatuh dan tidak membunyikan alarm.

Dibuktikan pada papan ESP32-S3 (revisi v0.2, flash 16 MB) dengan firmware RuView v0.8.16, Mac, dan WiFi `Djuara.id` (2,4 GHz). ESP32 biasa dan ESP32-C3 tidak didukung.

## Jalur cepat tanpa terminal (disarankan untuk sekolah)
1. Di komputer sekolah, jalankan penghubung (`python -m penghubung jalan`) dan buka SAHABAT sebagai **admin** di **Chrome atau Edge**.
2. Dialog **Kamera**, bagian **Sensor WiFi**, tombol **Pasang papan baru dari browser**. Colok papan (port COM, kabel data yang baik), isi nama dan kata sandi WiFi, lalu tekan Pasang.
   Firmware ditulis langsung dari browser (Web Serial); kata sandi WiFi tidak dikirim ke server. Alamat tujuan terisi otomatis dengan **alamat komputer penghubung**.
3. Tunggu ±30 detik, lalu di dialog yang sama tekan **Cari papan di jaringan** dan **Tambah**. Papan didaftarkan lewat **node ID** (bukan alamat IP), jadi tetap dikenali
   walau alamatnya berganti. Beri node ID berbeda untuk tiap papan di jaringan yang sama.

**Papan yang sudah berisi RuView, pindah WiFi atau komputer:** di halaman yang sama centang **hanya ganti WiFi, alamat, dan nomor papan**. Hanya pengaturan
(24 KB) yang ditulis, programnya tetap; selesai dalam hitungan detik. Pilihan ini juga satu-satunya yang tersedia bila firmware belum ditaruh di server.
Halaman ini harus dibuka di Chrome atau Edge biasa; jendela browser di dalam aplikasi lain sering tidak bisa memilih port COM ("Pemasangan dibatalkan").

**Windows: izinkan UDP 5005 masuk.** Bila WiFi tercatat sebagai jaringan *Publik*, Windows Firewall menolak paket papan walau papan sudah tersambung
(papan "tanpa data", padahal log papan menulis `UDP sender initialized`). Di PowerShell sebagai Administrator:
`New-NetFirewallRule -DisplayName "SAHABAT sensor ESP32 (UDP 5005)" -Direction Inbound -Protocol UDP -LocalPort 5005 -RemoteAddress LocalSubnet -Program "<python penghubung>" -Action Allow`

**WiFi yang sepi:** papan hanya bisa mengukur bingkai WiFi yang sampai kepadanya. Diukur 18 Des 2026 di WiFi rumah yang sepi: tanpa lalu lintas hanya ±0,6 bingkai CSI
per detik. Karena itu penghubung otomatis mengirim paket kecil (1 byte, 50 per detik) ke tiap papan RuView di jaringan lokal; hasilnya ±29 bingkai per detik.
Atur dengan `SAHABAT_PANCING_HZ` (0 = mati, paling tinggi 100).

Catatan jujur: pemasangan dari browser sudah diuji bagian-bagiannya (encoder konfigurasi identik byte demi byte dengan skrip resmi, firmware terverifikasi checksum, penemuan papan dan
pendaftaran diuji dengan papan asli), tetapi **penulisan ke papan lewat Web Serial belum bisa saya uji sendiri** (butuh izin port dari tangan manusia). Bila gagal, jalur terminal di bawah tetap berlaku.
**Jangan memakai alamat siaran (x.x.x.255) sebagai tujuan:** diuji pada papan asli, paket yang sampai turun dari ±10 per detik (alamat komputer) menjadi ±0,2 per detik, sehingga sensor sering "tanpa data" dan kalibrasi gagal. Beri komputer penghubung alamat tetap di router (reservasi DHCP); bila alamatnya berubah, ulangi pemasangan papan.

## Yang dibutuhkan
- 1 papan ESP32-S3 yang punya **dua** port USB: satu berlabel **COM/UART** (lewat chip penerjemah) dan satu berlabel **USB** (bawaan chip). Pakai **COM** untuk flash.
- **Kabel USB data yang baik.** Ini sumber masalah terbesar kami: kabel yang hanya "mengisi daya" atau putus-nyambung membuat papan tampak mati atau hilang. Kalau papan
  tidak muncul, ganti kabel dulu sebelum menyimpulkan papannya rusak.
- Komputer yang akan menjalankan **penghubung** dan ada di WiFi yang sama dengan papan (Mac ini sekarang; nanti sebaiknya komputer sekolah yang selalu menyala).
- Nama dan kata sandi WiFi 2,4 GHz. Kata sandi **diketik sendiri di terminal**, jangan dikirim ke siapa pun.

Alat dan firmware sudah disiapkan di `data/esp32/` (tidak masuk git): `venv` (esptool), `8mb/` dan `4mb/` (firmware RuView v0.8.16, checksum cocok), `provision.py`.
Tanyakan ukuran flash papan Anda dengan langkah 2; papan 16 MB memakai folder `8mb`.

## Langkah 1: colok papan dan cari port-nya
Colok kabel ke port **COM**. Lalu:
```
ls /dev/cu.*
```
Muncul nama baru, misalnya `/dev/cu.usbmodem5D4F1418111`. Itulah `PORT` di bawah. Kalau tidak muncul apa pun: ganti kabel, lalu coba port Mac lain.

## Langkah 2: periksa papan (hanya membaca)
```
cd /Users/user/Projects/djuara/olimpiade/ISPO-PROYEK/data/esp32
./venv/bin/esptool --chip esp32s3 -p PORT flash-id
```
Harus tampil `Chip type: ESP32-S3` dan ukuran flash. Kalau gagal "Failed to connect": tahan tombol **BOOT**, tekan sebentar **RST**, lepas BOOT, lalu ulangi.

## Langkah 3: pasang firmware RuView (menimpa isi papan)
```
cd 8mb
../venv/bin/esptool --chip esp32s3 -p PORT -b 460800 write-flash --flash-mode dio --flash-size 8MB \
  0x0 bootloader.bin 0x8000 partition-table.bin 0xf000 ota_data_initial.bin 0x20000 esp32-csi-node.bin
```
Tunggu sampai `Hash of data verified.` Jangan cabut kabel selama menulis. Kalau terputus di tengah, ulangi dari awal.

## Langkah 4: beri WiFi dan alamat komputer
```
cd ..
./venv/bin/python provision.py --port PORT --chip esp32s3 --ssid "Djuara.id" --target-ip ALAMAT_KOMPUTER --target-port 5005 --node-id 1
```
- Skrip akan menanyakan kata sandi WiFi secara tersembunyi: ketik sendiri.
- `ALAMAT_KOMPUTER` = alamat IP komputer penghubung di WiFi yang sama (Mac: `ipconfig getifaddr en0`; saat ini 192.168.100.37). Papan mengirim datanya ke alamat ini, jadi
  **kalau komputer pindah atau ganti alamat, ulangi langkah ini**. Sebaiknya reservasi alamat komputer di router (DHCP statis).

## Langkah 5: pastikan papan mengirim data
Cabut-colok papan (atau tekan RST), tunggu sekitar 20 detik. Lalu cari alamat papan di WiFi:
```
arp -an | grep -i "MAC_PAPAN"
```
(`MAC_PAPAN` dicetak di awal langkah 4 sebagai "Board MAC".) Tes cepat ada tidaknya data:
```
/Users/user/Projects/djuara/olimpiade/ISPO-PROYEK/.venv/bin/python -m penghubung sensor tambah --nama "Papan 1" --port udp:5005@ALAMAT_PAPAN
/Users/user/Projects/djuara/olimpiade/ISPO-PROYEK/.venv/bin/python -m penghubung sensor live --detik 15
```
Harus tampil `paket/dtk` sekitar 30. Kalau 0: papan belum bergabung ke WiFi (SSID atau sandi salah, atau bukan 2,4 GHz), `ALAMAT_KOMPUTER` salah, atau program lain memakai
port UDP 5005 (hanya satu program boleh: hentikan penghubung atau SAHABAT lain dulu).

## Langkah 6: hubungkan ke web
Penghubung yang sama dengan CCTV (`python -m penghubung jalan`) otomatis membawa sensor ke halaman cloud, dan `SAHABAT_SENSOR=1 python -m sahabat` menampilkannya di aplikasi
lokal. Chip muncul di baris atas; klik untuk grafik. Awalnya "belum dikalibrasi" (abu-abu): itu wajar.

## Langkah 7: kalibrasi dan uji (supaya angkanya berarti)
Hentikan penghubung dan SAHABAT dulu (port 5005 harus bebas). Lalu, di terminal Anda:
```
.venv/bin/python -m penghubung sensor kalibrasi --detik 30        # ruangan kosong atau duduk tanpa bergerak
.venv/bin/python -m penghubung sensor uji --detik 30 --mentah /tmp/uji-baru.npz   # diam, jalan, jalan, diam; ikuti aba-aba di layar
```
Hasil uji berisi dua blok: skor buatan kita dan deteksi bawaan RuView. Lolos hanya bila AUC ≥ 0,85 dan p < 0,01 di kedua putaran. Kalau tidak lolos, geser papan atau
router (1-1,5 m di atas lantai, antena bebas, jauh dari logam, tidak di dalam tanah atau air) lalu ulangi. Jangan dipakai sebagai dasar keputusan sebelum lolos.

Dari web juga bisa: tombol **Kamera** → **Sensor WiFi** → **Setel awal** pada papan (penghubung tetap jalan; aba-aba 8 detik lalu 30 detik tenang).

## Kaitkan papan ke kamera (opsional)
Di dialog **Zona dan posisi** kamera, centang papan di **Sensor WiFi terkait** lalu Simpan. Akibatnya:
- Gerak dari papan membuat AI boleh memindai kamera itu walau hanya ada 1 orang terlihat (tetap berjeda; gambar tanpa orang terdeteksi tidak pernah dikirim).
- **Hemat saat sepi** (bawaan mati): kamera dinilai ±2 kali per detik bila semua papan terkait tenang dan tidak ada orang terlihat selama 30 detik.
  Orang terlihat, alarm, atau gerak dari papan langsung mengembalikan laju penuh. Papan yang putus lebih dari 10 detik atau belum disetel = laju penuh.
- Ringkasan angka papan (10 detik sebelum sampai 2 detik sesudah) ikut tersimpan di data latih penilaian AI.

Papan hanya bisa dikaitkan ke kamera di akun yang sama. Uji di laptop (Desember 2026): saat ruangan sepi laju turun dari ±9,5 ke 2 penilaian per detik,
dan kembali ±9,7 dalam detik yang sama saat papan merasakan orang masuk. Saat menguji dari browser, biarkan tab kamera terlihat: Chrome memperlambat tab tersembunyi
sampai ±1 penilaian per detik.

## Langkah 8 (opsional): dasbor RuView di komputer ini
Dasbor RuView menampilkan peta sinyal dan klasifikasi dari papan, sebagai tampilan tambahan. Butuh Docker (di Mac: OrbStack, `brew install --cask orbstack`, buka aplikasinya sekali).
```
cd /Users/user/Projects/djuara/olimpiade/ISPO-PROYEK
make ruview-lokal                                  # menjalankan server RuView di Docker; dasbor: http://localhost:3000/ui/index.html
SAHABAT_RUVIEW_TERUSKAN=127.0.0.1:5006 .venv/bin/python -m penghubung jalan
```
Penghubung tetap satu-satunya pembaca papan dan meneruskan salinan paketnya ke dasbor (papan tidak bisa mengirim ke dua tujuan). Di panel sensor (klik chip) dan di baris sensor ada tautan **Dasbor RuView**.
Semua port dasbor hanya di `127.0.0.1`. Untuk dasbor di server cloud, lihat bagian "Dasbor RuView di server" di `cloud/DEPLOY.md`.
Catatan: perintah `docker compose` memakai plugin Compose; bila tidak ada, jalankan `docker-compose -f docker-compose.ruview-lokal.yml up -d`.

## Langkah 9 (opsional): ukur seberapa cocok RuView dengan kamera
Hentikan penghubung dan SAHABAT, lalu jalankan protokol berpandu 5 fase (kosong, diam, jalan, kosong, jalan) di ruangan yang sama dengan papan dan kamera:
```
.venv/bin/python -m latih.korelasi_ruview --detik-per-fase 90
```
Kamera menghitung orang (YOLO) sementara paket RuView dicatat bersamaan. Hasilnya AUC tiap sinyal RuView menurut aba-aba dan menurut kamera (0,5 = setara tebakan) dan persen detik
"ada orang" per fase. Yang disimpan hanya angka di `data/korelasi/`; tidak ada gambar. Tanpa kamera: tambahkan `--tanpa-kamera` (aba-aba saja sebagai label).

## Sensor WiFi itu opsional
SAHABAT berjalan penuh tanpa papan ESP32: kamera, alarm, Riwayat, dan notifikasi tidak bergantung padanya. Chip sensor hanya muncul bila penghubung melaporkan sensor,
dan dasbor RuView hanya bila admin server menyalakannya. Sekolah yang tidak punya papan tidak perlu melakukan apa pun.

## Kalau macet
| Gejala | Penyebab dan jalan keluar |
|---|---|
| Papan tidak muncul di `ls /dev/cu.*`, atau sempat muncul lalu hilang | Ganti kabel (paling sering), pindah port Mac, colok langsung tanpa hub |
| `Failed to connect to ESP32-S3` | Port yang salah (pakai COM), atau tahan BOOT lalu tekan RST |
| Port muncul tetapi `No serial data received` | Papan masih berjalan dan tidak mau di-reset dari port USB bawaan: pindah ke port COM |
| `paket/dtk` 0 | Lihat langkah 5 |
| `Address already in use` pada port 5005 | Ada program lain (penghubung, SAHABAT, server RuView) yang sedang membaca; hentikan dulu |
| Chip "tanpa data" | Papan berhenti mengirim: periksa daya, WiFi, dan alamat komputer. Di Windows, periksa juga aturan firewall UDP 5005 (lihat atas) |
| Log papan `WiFi disconnected, reason=201` | Nama WiFi di papan tidak ditemukan (WiFi lain, atau 5 GHz): ganti WiFi lewat halaman pasang papan |
| Paket sampai tetapi sangat sedikit (< 5 per detik) | Pancingan dimatikan (`SAHABAT_PANCING_HZ=0`) atau penghubung versi lama |

## Jangan lakukan
- Jangan membuka port serial papan dari program lain saat papan jalan. Itu bisa me-reset papan.
- Jangan mengirim kata sandi WiFi lewat chat atau menyimpannya di berkas yang masuk git.
- Jangan mengklaim "mendeteksi jatuh dengan WiFi" di laporan tanpa hasil uji yang mendukung.

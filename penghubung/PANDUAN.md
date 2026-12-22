# Menyambungkan CCTV Hikvision ke SAHABAT (langkah demi langkah)

CCTV ada di jaringan sekolah dan tidak terlihat dari internet. **Jangan membuka port kamera atau NVR ke internet** (itu cara CCTV
paling sering dibobol). Sebagai gantinya, satu komputer di jaringan sekolah yang sama menjalankan **program penghubung**: ia membaca
gambar dari kamera lalu mengirimnya ke server lewat sambungan KELUAR, tanpa setelan router.

```
Kamera/NVR Hikvision ──(jaringan sekolah)──▶ Komputer penghubung ──(internet, https)──▶ ispo.osaosi.id ──▶ halaman guru
```

## Alat yang dipakai (dan untuk apa)
| Alat | Untuk apa | Wajib? |
|---|---|---|
| **Browser (Chrome/Edge)** | Membuka halaman web NVR/kamera untuk membuat pengguna, mengatur substream dan audio | Ya |
| **SADP Tool** (unduh gratis dari situs Hikvision, Windows) | Menemukan alamat IP NVR/kamera bila Anda belum tahu | Bila IP belum diketahui |
| **VLC** | Menguji bahwa alamat RTSP benar-benar memutar gambar sebelum dipasang | Sangat disarankan |
| **Komputer penghubung** + **Python 3.12** + terminal | Menjalankan program penghubung | Ya |
| **Halaman web SAHABAT** (`https://ispo.osaosi.id`) | Memasukkan kode pairing dan memantau kamera | Ya |
| iVMS-4200 | Hanya bila Anda lebih suka mengatur kamera lewat aplikasi (hasilnya sama dengan web NVR) | Tidak |

Komputer penghubung: PC lama, mini-PC, atau Raspberry Pi 4/5; tidak perlu GPU. Harus ada di jaringan yang sama dengan NVR/kamera,
menyala terus selama jam sekolah, dan punya upload ±1–2 Mbps per kamera.

---

## Langkah 1. Temukan alamat IP NVR/kamera
Pilih salah satu:
- **SADP Tool**: pasang, buka, tunggu daftar perangkat muncul. Catat kolom *IPv4 Address* (mis. `192.168.1.64`). Di sini Anda juga
  bisa mengaktifkan perangkat yang baru dan mengganti IP-nya bila bentrok.
- **Halaman admin router**: lihat daftar perangkat terhubung, cari yang bernama *Hikvision* / *DS-...*.
- **Layar NVR** (monitor yang tersambung ke NVR): Menu → Configuration → Network → TCP/IP.

Agar IP tidak berubah-ubah, minta teknisi memberi IP tetap (static) untuk NVR/kamera.

## Langkah 2. Masuk ke web NVR/kamera dan siapkan pengguna
1. Di browser komputer yang satu jaringan, buka `http://192.168.1.64` (ganti dengan IP Anda), masuk sebagai admin.
   (Firmware lama meminta plug-in/IE; firmware baru tampil langsung di Chrome/Edge.)
2. **Buat pengguna khusus menonton, jangan pakai admin:**
   Configuration → System → User Management → **Add**. Nama `sahabat`, sandi kuat (huruf+angka, hindari `@ : / #` supaya alamat tidak rancu),
   level **Operator/User**, hak **Remote Live View** saja. Hikvision mengunci akun dan alamat IP bila sandi salah berulang kali, itu sebabnya
   admin sebaiknya tidak dipakai.
3. **Pastikan RTSP hidup:** biasanya aktif secara bawaan. Bila tidak: Configuration → Network → Advanced Settings → **Integration Protocol**
   → aktifkan ONVIF/RTSP (nama menu sedikit berbeda antar firmware).

## Langkah 3. Atur substream (bukan stream utama)
Stream utama terlalu berat untuk dikirim lewat internet sekolah. Yang dipakai adalah substream.
- **NVR:** Configuration → Record → Parameters → pilih kamera → tab **Sub-stream**.
- **Kamera IP langsung:** Configuration → Video/Audio → *Stream Type* = Sub Stream.

Isi: **Video Type H.264**, **resolusi 640×360 / 704×576** (WD1 juga boleh), **8–12 fps**, bitrate 512–1024 Kbps.
Hindari H.265/H.265+ pada substream (lebih banyak yang gagal dibaca).

## Langkah 4. Uji alamat RTSP di VLC (jangan lewati)
1. Buka VLC → Media → **Open Network Stream**.
2. Tempel alamat berikut (ganti IP, pengguna, dan sandi):
   `rtsp://sahabat:SANDI@192.168.1.64:554/Streaming/Channels/102`
3. Jika gambar tampil, lanjut. Jika tidak, penghubung juga tidak akan bisa; periksa sandi, port 554, channel, dan RTSP (Langkah 2).

Pola alamat Hikvision: kamera 1 = `/Streaming/Channels/102` (substream) atau `/101` (utama); kamera 2 = `202`/`201`; kamera 3 = `302`/`301`, dan seterusnya.
Satu IP NVR memberi semua kamera lewat nomor channel.

## Langkah 5. Pasang program penghubung (di komputer penghubung)
Buka terminal (Windows: PowerShell; macOS/Linux: Terminal) di folder proyek SAHABAT, lalu:
```
python3 -m venv .venv
.venv/bin/pip install -r requirements-penghubung.txt          # Windows: .venv\Scripts\pip
.venv/bin/python -m penghubung pasang --server https://ispo.osaosi.id    # Windows: .venv\Scripts\python
```
Layar menampilkan **KODE PAIRING 8 karakter**. Biarkan terminal terbuka, lalu di browser:
1. Buka `https://ispo.osaosi.id`, masuk sebagai admin sekolah.
2. Tombol **Kamera** → *Hubungkan penghubung baru* → masukkan kode. (Kode berlaku 10 menit.)
3. Terminal akan menulis "Terhubung ke <nama sekolah>".

## Langkah 6. Tambahkan kamera
Sandi ditanyakan di terminal (tersembunyi, tidak tampil), dan sambungan diuji otomatis.
```
# NVR/DVR Hikvision, channel 1 sampai 8
.venv/bin/python -m penghubung tambah --merek hikvision --host 192.168.1.64 --pengguna sahabat --nama "Kelas" --channel 1-8

# satu kamera IP
.venv/bin/python -m penghubung tambah --merek hikvision --host 192.168.1.70 --pengguna sahabat --nama "Lorong"

# alamat lengkap dari teknisi (merek lain)
.venv/bin/python -m penghubung tambah --url rtsp://pengguna:sandi@192.168.1.80:554/jalur --nama "Gerbang"

# cari kamera ONVIF otomatis (tidak semua kamera/DVR murah mendukung)
.venv/bin/python -m penghubung cari
.venv/bin/python -m penghubung tambah --onvif http://192.168.1.64/onvif/device_service --pengguna sahabat --nama "Kelas 7A"
```
Merek lain: `--merek dahua|uniview|tapo|ezviz|imou|xmeye|ipwebcam`. Satu penghubung paling banyak 8 kamera (pasang penghubung kedua untuk lebih).
Lihat daftar: `daftar`. Hapus: `hapus NOMOR`. Uji ulang sambungan: `uji`.

## Langkah 7. Jalankan
```
.venv/bin/python -m penghubung jalan
```
Kamera muncul di halaman SAHABAT (Kamera → CCTV sekolah) dan alarmnya berbunyi di halaman guru. Penghubung menyambung ulang sendiri bila
internet putus. Hentikan dengan Ctrl+C.

### Menyala otomatis saat komputer hidup
Satu perintah untuk Windows, Mac, dan Linux (tanpa hak admin, dipasang untuk akun yang sedang dipakai):
```
python -m penghubung otomatis pasang     # menyala sekarang dan setiap kali masuk akun; hidup lagi 10 detik setelah berhenti
python -m penghubung otomatis status     # terpasang atau belum, sedang menyala atau tidak
python -m penghubung otomatis hapus      # berhenti menyala sendiri
```
Jalankan dengan Python yang sama yang dipakai untuk `jalan` (di Windows: `runtime\python\python.exe`), karena alamat Python itu yang dicatat.
Catatan kegiatan ada di `penghubung.log` di folder data Penyambung (`~/.sahabat-penghubung`). Pasang **sesudah** pairing berhasil.
**Mac:** macOS melarang program yang dinyalakan sistem menjangkau jaringan sekolah ("No route to host"), jadi Penyambung dibuka **di dalam jendela Terminal**
saat Anda masuk. Biarkan jendela itu terbuka (boleh diperkecil); menutupnya menghentikan Penyambung. Mac tidak boleh tertidur atau dalam keadaan keluar akun.
Windows dan Linux: pembuatan perintahnya diuji otomatis, tetapi pemasangan sungguhan baru dicoba di macOS.
**Alamat kamera berubah?** Router bisa memberi alamat baru bila kamera dicabut. Minta guru TIK membuat alamat kamera tetap (reservasi DHCP di router).

---

## Mikrofon CCTV (peringatan kata kasar dari suara kamera)
Suara kamera bisa dipakai untuk peringatan kata kasar, **tetapi tidak semua kamera punya mikrofon, dan kualitasnya terbatas.** Langkah:

**A. Nyalakan audio di Hikvision**
1. Kamera harus **punya mikrofon bawaan atau jack audio-in** (kamera bertanda "audio" / seri dengan huruf *M*/*A*; kamera bullet murah biasanya tidak punya).
2. Web kamera: Configuration → Video/Audio → **Audio Input** (MicIn/LineIn), volume 60–90, aktifkan *Noise Filter*.
3. **Stream Type = "Video & Audio"** pada **sub-stream** (Langkah 3). Bila tertulis "Video" saja, tidak ada suara di alamat RTSP.
4. **Audio Encoding: G.711ulaw / G.711alaw atau AAC** (hindari G.722.1/MP2L2). Di NVR: bagian ini diatur per channel pada menu kamera, dan
   channel harus *Audio Input* aktif.
5. Uji di VLC (Langkah 4): saat video tampil, VLC juga harus memutar suara.

**B. Tambahkan dan uji di penghubung**
```
.venv/bin/pip install av                                # sudah ikut requirements-penghubung.txt
.venv/bin/python -m penghubung tambah --merek hikvision --host 192.168.1.70 --pengguna sahabat --nama "Kelas 7A" --audio
.venv/bin/python -m penghubung uji-audio                # bicara dekat kamera selama 4 detik; harus tampil "Audio OK"
```
Hasil `uji-audio`: **OK** (suara masuk), **HENING** (jalur ada tetapi mikrofon mati/volume 0), atau **GAGAL** (kamera tidak punya jalur audio).
Kamera yang sudah ada diubah dengan `hapus NOMOR` lalu `tambah ... --audio`.

**C. Batas jujur**
- Audio kamera biasanya 8 kHz (G.711), lebih rendah dari mikrofon laptop, sehingga pengenalan kata lebih sulit; paling baik bila kamera
  dipasang tidak lebih dari ±3–4 meter dari tempat orang berbicara dan ruangan tidak bergema.
- Suara dikenali di server lalu **dibuang** (tidak direkam, teks ucapan tidak disimpan); hanya kata kasar tersensor yang tampil di halaman guru,
  dengan nama kamera.
- Merekam suara di ruang kelas menyangkut privasi: pastikan **persetujuan orang tua** dan pemberitahuan kepada siswa sebelum `--audio` dinyalakan.
- Server membatasi audio CCTV: 4 kamera total dan 2 per sekolah secara bawaan (CPU server dibagi dengan deteksi gambar).

---

## Keamanan
- Alamat kamera beserta sandinya hanya ada di `~/.sahabat-penghubung/konfig.json` (izin 600) di komputer penghubung. Bila kamera
  ditambah lewat terminal, sandi **tidak lewat server sama sekali**. Bila ditambah dari halaman web (Kamera -> Atur kamera CCTV), sandi diteruskan
  sekali lewat server (sambungan terenkripsi, tidak disimpan, tidak dicatat) lalu disimpan di komputer penghubung. Untuk kendali penuh, tambahkan lewat
  terminal. Yang dikirim terus-menerus hanya nomor, nama kamera, gambar, dan (bila `--audio`) suaranya.
- Sandi tidak pernah diketik di baris perintah (tidak masuk riwayat shell): ditanyakan tersembunyi, atau lewat variabel lingkungan
  (`--sandi-env NAMA`).
- Mencabut penghubung: di web, Kamera → daftar penghubung → *Cabut akses*. Penghubung langsung berhenti dengan pesan jelas.
- Gambar CCTV dinilai di server, jadi persetujuan orang tua dan pemberitahuan kepada siswa tetap diperlukan.

## Masalah umum
| Pesan | Penyebab |
|---|---|
| Kata sandi atau nama pengguna salah | Pengguna `sahabat` belum dibuat atau hak Live View belum diberikan; atau akun terkunci sementara (tunggu 30 menit) |
| Alamat stream tidak ditemukan | Channel salah, atau substream belum dinyalakan di NVR |
| Kamera tidak menjawab | IP salah, atau komputer penghubung tidak di jaringan yang sama dengan NVR |
| Gambar tampil di VLC tetapi tidak di penghubung | Substream memakai H.265; ubah ke H.264 |
| Server menolak: penuh | Kapasitas server habis; coba lagi atau kurangi jumlah kamera |
| Penghubung tidak dikenal / dicabut | Akses dicabut di web; jalankan `pasang` lagi |
| Kamera ini tidak punya jalur audio | Stream Type belum "Video & Audio", mikrofon kamera mati, atau kamera memang tanpa mikrofon |
| Audio ... HENING | Volume audio-in kamera 0, atau tidak ada yang berbicara saat uji |
| Paket 'av' belum terpasang | `pip install av` |

## Bullying yang tidak terdeteksi
Bila guru melihat kejadian yang tidak membunyikan alarm, tekan **Simpan kejadian terlewat** di halaman SAHABAT. Cara merekam adegan peraga untuk melatih ulang model: `docs/ADEGAN-PERAGA.md`.

## Sensor WiFi (ESP32 + esp-csi)
Sensor gerak berbasis sinyal WiFi sebagai tambahan kamera: alur, pemasangan, tampilan, dan uji ada di `penghubung/PANDUAN-ESP-CSI.md`.


## Kelancaran gambar dan beban unggahan
Gambar CCTV di halaman web mengalir sebagai siaran (bukan cuplikan per detik). Penghubung mengirim **tiap frame baru** dari kamera (irama rata) selaju
`SAHABAT_PENGHUBUNG_FPS` (2-15, bawaan 15) dengan mutu JPEG `SAHABAT_PENGHUBUNG_MUTU` (40-90, bawaan 60). Satu frame ±33 KB pada 640 px:

| Laju | Unggahan dari sekolah per kamera |
|---|---|
| 5 fps | ±1,3 Mbps |
| 10 fps | ±2,7 Mbps |
| 15 fps (bawaan) | ±4 Mbps |

Tiga kamera pada 15 fps butuh ±12 Mbps unggah. Bila unggahan sekolah tidak cukup, turunkan laju (`SAHABAT_PENGHUBUNG_FPS=8`) atau mutu
(`SAHABAT_PENGHUBUNG_MUTU=50`): deteksi tetap bekerja, hanya gerakan di layar kurang halus. Tiap 30 detik penghubung mencetak satu baris per kamera
(gambar/dtk terkirim, Mbps, waktu jawab server): bila "gambar/dtk" jauh di bawah laju kamera atau waktu jawab di atas ±300 ms, jaringan yang jadi penyempit.
Gambar tidak melewati penyedia pihak ketiga: penghubung -> server sekolah (ispo.osaosi.id) -> halaman guru.

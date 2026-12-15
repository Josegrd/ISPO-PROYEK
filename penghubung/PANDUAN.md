# Menyambungkan CCTV ke SAHABAT (penghubung)

CCTV ada di jaringan sekolah dan tidak terlihat dari internet. **Jangan membuka port kamera atau NVR ke internet.** Pasang
program penghubung di satu komputer di jaringan sekolah yang sama (PC lama, mini-PC, atau Raspberry Pi 4/5; tidak perlu GPU).
Penghubung membaca gambar dari kamera lalu mengirimnya ke server lewat sambungan KELUAR, tanpa setelan router.

Kebutuhan: Python 3.12, upload ±1–2 Mbps per kamera, dan akses https ke `ispo.osaosi.id`.

## 1. Siapkan Hikvision (NVR/DVR atau kamera IP)
1. **Buat pengguna khusus menonton**, bukan admin: Configuration → System → User Management, hak **Live View** saja.
   Sandi salah berulang kali membuat Hikvision mengunci akun dan alamat IP, jadi jangan pakai admin.
2. **RTSP/ONVIF hidup.** RTSP biasanya aktif; bila tidak: Configuration → Network → Advanced Settings → Integration Protocol.
3. **Atur substream** (bukan stream utama): **H.264, 640×360 atau 704×576, 8–12 gambar per detik.**
4. **Uji di VLC** (Media → Open Network Stream): `rtsp://sahabat:SANDI@192.168.1.64:554/Streaming/Channels/102`.
   Bila VLC tidak bisa memutarnya, penghubung juga tidak bisa. Penyebab biasanya sandi, port, atau RTSP yang mati.

Pola alamat Hikvision: kamera 1 = `/Streaming/Channels/102` (substream) atau `/101` (utama); kamera 2 = `202`/`201`; kamera 3 = `302`/`301`.
Satu alamat IP NVR memberi semua kamera lewat nomor channel.

## 2. Pasang penghubung
```
python3 -m venv .venv
.venv/bin/pip install -r requirements-penghubung.txt          # Windows: .venv\Scripts\pip
.venv/bin/python -m penghubung pasang --server https://ispo.osaosi.id
```
Layar menampilkan **kode 8 karakter**. Di web (`https://ispo.osaosi.id`): tombol **Kamera** → *Hubungkan penghubung baru* → masukkan kode.
Kode berlaku 10 menit.

## 3. Tambahkan kamera
```
# NVR/DVR Hikvision, channel 1 sampai 8 (sandi ditanyakan tersembunyi; uji sambungan otomatis)
.venv/bin/python -m penghubung tambah --merek hikvision --host 192.168.1.64 --pengguna sahabat --nama "Kelas" --channel 1-8

# satu kamera IP, atau alamat lengkap dari teknisi
.venv/bin/python -m penghubung tambah --merek hikvision --host 192.168.1.70 --pengguna sahabat --nama "Lorong"
.venv/bin/python -m penghubung tambah --url rtsp://pengguna:sandi@192.168.1.80:554/jalur --nama "Gerbang"

# cari kamera ONVIF otomatis (tidak semua kamera/DVR murah mendukung)
.venv/bin/python -m penghubung cari
.venv/bin/python -m penghubung tambah --onvif http://192.168.1.64/onvif/device_service --pengguna sahabat --nama "Kelas 7A"
```
Merek lain: `--merek dahua|uniview|tapo|ezviz|imou|xmeye|ipwebcam`. Satu penghubung paling banyak 8 kamera.
Lihat daftar: `daftar`. Hapus: `hapus NOMOR`. Uji ulang sambungan: `uji`.

## 4. Jalankan
```
.venv/bin/python -m penghubung jalan
```
Kamera muncul di halaman SAHABAT (Kamera → CCTV sekolah) dan alarmnya berbunyi di halaman guru. Penghubung menyambung ulang
sendiri bila internet putus. Agar menyala otomatis saat komputer hidup, jalankan perintah itu dari layanan sistem
(systemd di Linux, Task Scheduler di Windows).

## Keamanan
- Alamat kamera beserta sandinya hanya ada di `~/.sahabat-penghubung/konfig.json` (izin 600) di komputer penghubung; **tidak dikirim
  ke server**. Yang dikirim hanya nomor, nama kamera, dan gambar.
- Sandi tidak pernah diketik di baris perintah (tidak masuk riwayat shell): ditanyakan tersembunyi, atau lewat variabel lingkungan
  (`--sandi-env NAMA`).
- Mencabut penghubung: di web, Kamera → daftar penghubung → *Cabut akses*. Penghubung langsung berhenti dengan pesan jelas.
- Gambar CCTV dinilai di server, jadi persetujuan orang tua dan pemberitahuan kepada siswa tetap diperlukan.

## Masalah umum
| Pesan | Penyebab |
|---|---|
| Kata sandi atau nama pengguna salah | Pengguna `sahabat` belum dibuat atau hak Live View belum diberikan |
| Alamat stream tidak ditemukan | Channel salah, atau substream belum dinyalakan di NVR |
| Kamera tidak menjawab | IP salah, atau komputer penghubung tidak di jaringan yang sama dengan NVR |
| Server menolak: penuh | Kapasitas server habis; coba lagi atau kurangi jumlah kamera |
| Penghubung tidak dikenal / dicabut | Akses dicabut di web; jalankan `pasang` lagi |

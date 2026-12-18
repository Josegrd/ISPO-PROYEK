// Halaman "Pasang papan": menulis firmware RuView dan konfigurasi WiFi ke papan ESP32-S3 langsung dari browser lewat Web Serial (esptool-js).
// Firmware diambil dari server (admin saja) dan DIPERIKSA SHA-256-nya sebelum ditulis. Kata sandi WiFi tidak pernah dikirim ke server.
import { ESPLoader, Transport } from "/static/vendor/esptool-js-0.5.7.js";
import { buatNvs, periksaMasukan } from "/static/nvs.js";

const $ = (id) => document.getElementById(id);
const PORT_PAKET = 5005;
let manifes = null, sibuk = false;

const pesan = (t, galat = false) => { $("pesan").textContent = t; $("pesan").dataset.galat = galat ? "1" : "0"; };
const catat = (t) => { const l = $("log"); l.hidden = false; l.textContent += t + "\n"; l.scrollTop = l.scrollHeight; };

async function ambilJson(url, badan) {
  const r = await fetch(url, { method: badan ? "POST" : "GET", credentials: "same-origin", headers: badan ? { "Content-Type": "application/json" } : {}, body: badan ? JSON.stringify(badan) : undefined });
  let d = {}; try { d = await r.json(); } catch (e) { /* kosong */ }
  return { status: r.status, data: d };
}

const heks = (buf) => [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, "0")).join("");
const keStringBiner = (u8) => { let s = ""; for (let i = 0; i < u8.length; i += 0x8000) s += String.fromCharCode(...u8.subarray(i, i + 0x8000)); return s; };

async function ambilBerkas(varian, b) {
  const r = await fetch(`/api/firmware/berkas/${encodeURIComponent(varian)}/${encodeURIComponent(b.nama)}`, { credentials: "same-origin" });
  if (!r.ok) throw new Error(`Berkas ${b.nama} tidak bisa diunduh (${r.status}).`);
  const data = new Uint8Array(await r.arrayBuffer());
  if (data.length !== b.ukuran || heks(await crypto.subtle.digest("SHA-256", data)) !== b.sha256) throw new Error(`Berkas ${b.nama} rusak (checksum tidak cocok). Pemasangan dibatalkan.`);
  return data;
}

// Alamat komputer penghubung di jaringan sekolah (unicast), bila ada yang menyala; admin bisa mengubahnya. Alamat SIARAN (x.x.x.255) sengaja bukan bawaan:
// diuji pada papan asli, paket yang sampai turun dari ±10 per detik (unicast) menjadi ±0,2 per detik, sehingga sensor sering terbaca "tanpa data".
async function isiTujuan() {
  const d = await ambilJson("/api/penghubung");
  const daring = (d.data.daring || [])[0];
  if (!daring) { $("tujuan-info").textContent = "Isi alamat komputer Penyambung (misalnya 192.168.1.20). Penyambung belum menyala, jadi alamatnya belum bisa diisi otomatis."; return; }
  const r = await ambilJson(`/api/penghubung/${daring}/perintah`, { aksi: "info_jaringan" });
  if (r.data.ok && r.data.ip) { $("tujuan").value = r.data.ip; $("tujuan-info").textContent = `Sudah diisi otomatis dari komputer Penyambung (${r.data.ip}). Minta guru TIK membuat alamat komputer ini tidak berubah-ubah. Kalau alamatnya berubah, papan harus dipasang ulang.`; }
}

async function mulai() {
  if (!("serial" in navigator)) { $("status-awal").textContent = "Browser ini tidak bisa dipakai untuk memasang papan. Buka halaman ini di Chrome atau Edge di komputer."; $("status-awal").dataset.galat = "1"; return; }
  const m = await ambilJson("/api/firmware/manifes");
  if (m.status === 401) { $("status-awal").textContent = "Masuk dulu ke SAHABAT sebagai admin sekolah, lalu buka halaman ini lagi."; $("status-awal").dataset.galat = "1"; return; }
  if (m.status === 403) { $("status-awal").textContent = "Hanya admin sekolah yang boleh memasang papan."; $("status-awal").dataset.galat = "1"; return; }
  if (m.status !== 200 || !m.data.ok) { $("status-awal").textContent = m.data.error || "Program untuk papan belum tersedia. Hubungi admin."; $("status-awal").dataset.galat = "1"; return; }
  manifes = m.data; $("versi").textContent = manifes.versi || "?"; $("form").hidden = false; $("status-awal").textContent = "";
  if (!Object.keys(manifes.varian || {}).length) {                               // server tanpa firmware: hanya ganti WiFi
    $("hanya-wifi").checked = true; $("hanya-wifi").disabled = true;
    $("hanya-wifi-info").textContent = "Program papan tidak tersedia di server ini, jadi hanya pengaturan WiFi yang bisa ditulis.";
  }
  aturMode();
  isiTujuan();
}

function aturMode() {
  $("mengerti-teks").textContent = $("hanya-wifi").checked ? "Saya mengerti pengaturan WiFi lama di papan akan diganti."
                                                           : "Saya mengerti isi lama papan akan terhapus.";
  $("pasang-tombol").textContent = $("hanya-wifi").checked ? "Pilih papan lalu ganti WiFi" : "Pilih papan lalu pasang";
}

function pilihVarian(ukuranFlash) {
  const mb = /^(\d+)MB$/.exec(ukuranFlash || "");
  const tersedia = Object.keys(manifes.varian);
  if (mb && Number(mb[1]) >= 8 && tersedia.includes("8mb")) return "8mb";
  if (mb && Number(mb[1]) === 4 && tersedia.includes("4mb")) return "4mb";
  throw new Error(`Jenis papan ini tidak cocok dengan program yang tersedia (${ukuranFlash || "tidak terbaca"}).`);
}

async function pasang(ev) {
  ev.preventDefault();
  if (sibuk) return;
  const masukan = { ssid: $("ssid").value, password: $("sandi").value, target_ip: $("tujuan").value.trim(), target_port: PORT_PAKET, node_id: Number($("node").value) };
  try { periksaMasukan(masukan); } catch (e) { pesan(e.message, true); return; }
  sibuk = true; $("pasang-tombol").disabled = true; $("log").textContent = ""; $("kemajuan").hidden = false; $("kemajuan").value = 0;
  let transport = null;
  try {
    const nvs = buatNvs(masukan);                                                  // dibuat dulu: salah isian ketahuan sebelum menyentuh papan
    pesan("Pilih papan di jendela yang muncul (yang bertuliskan COM)…");
    const port = await navigator.serial.requestPort();
    transport = new Transport(port, false);
    const loader = new ESPLoader({ transport, baudrate: 460800, romBaudrate: 115200, terminal: { clean() {}, writeLine: catat, write: (t) => { if (t.trim()) catat(t.trim()); } } });
    pesan("Menyapa papan…");
    const chip = await loader.main();
    catat(`Chip: ${chip}`);
    if (!/ESP32-S3/i.test(chip)) throw new Error(`Ini bukan papan yang cocok (${chip}). Program ini hanya untuk papan ESP32-S3.`);
    const bagian = [];
    if (!$("hanya-wifi").checked) {
      const ukuranFlash = await loader.getFlashSize();
      const varian = pilihVarian(ukuranFlash);
      catat(`Flash: ${ukuranFlash}; memakai firmware ${varian}.`);
      pesan("Mengambil dan memeriksa program papan…");
      for (const b of manifes.varian[varian]) bagian.push({ address: b.alamat, data: keStringBiner(await ambilBerkas(varian, b)), nama: b.nama });
    } else {
      catat("Hanya mengganti pengaturan WiFi; program papan tidak disentuh.");
    }
    bagian.push({ address: manifes.alamat_nvs, data: keStringBiner(nvs), nama: "konfigurasi WiFi (NVS)" });
    pesan("Sedang mengisi papan. Jangan cabut kabel!");
    await loader.writeFlash({
      fileArray: bagian.map(({ address, data }) => ({ address, data })), flashSize: "keep", flashMode: "dio", flashFreq: "keep", eraseAll: false, compress: true,
      reportProgress: (i, tertulis, total) => { $("kemajuan").value = Math.round(((i + tertulis / total) / bagian.length) * 100); if (tertulis === total) catat(`Selesai: ${bagian[i].nama}`); },
    });
    await loader.after("hard_reset");
    $("kemajuan").value = 100;
    pesan("Selesai! Tunggu sekitar 30 detik sampai papan tersambung ke WiFi. Lalu buka SAHABAT, pilih Kamera, cari bagian Sensor WiFi, dan tekan \"Cari papan\".");
    $("sandi").value = "";                                                          // kata sandi tidak disimpan lebih lama dari perlu
  } catch (e) {
    const t = String(e && e.message ? e.message : e);
    pesan(/No port selected|cancel/i.test(t) ? "Pemasangan dibatalkan." : `Belum berhasil: ${t}. Coba ganti kabel atau pindah lubang USB. Kalau masih gagal, tahan tombol BOOT di papan, tekan tombol RST sebentar, lalu coba lagi.`, true);
  } finally {
    try { if (transport) await transport.disconnect(); } catch (e) { /* port sudah tertutup */ }
    sibuk = false; $("pasang-tombol").disabled = !$("mengerti").checked;
  }
}

$("form").addEventListener("submit", pasang);
$("mengerti").addEventListener("change", () => { $("pasang-tombol").disabled = !$("mengerti").checked || sibuk; });
$("hanya-wifi").addEventListener("change", aturMode);
mulai();

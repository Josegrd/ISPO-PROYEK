// Membuat citra partisi NVS (24 KB) berisi konfigurasi papan RuView (namespace "csi_cfg": ssid, password, target_ip, target_port, node_id), persis seperti
// keluaran esp_idf_nvs_partition_gen yang dipakai provision.py resmi. Dipakai halaman "Pasang papan" untuk menulis WiFi ke papan langsung dari browser.
// Format (ESP-IDF NVS v2): halaman 4096 byte = header 32 byte (status, nomor urut, versi 0xFE, CRC) + bitmap status entri 32 byte + 126 entri x 32 byte.
// Keabsahan: tests/test_nvs_js.py membandingkan keluaran fungsi ini dengan berkas acuan hasil generator resmi, byte demi byte.
const UKURAN_PARTISI = 0x6000, MAKS_ENTRI = 126, VERSI = 0xfe;
const TIPE_U8 = 0x01, TIPE_U16 = 0x02, TIPE_STRING = 0x21;
const TABEL = (() => {
  const t = new Uint32Array(256);
  for (let i = 0; i < 256; i++) { let c = i; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; t[i] = c >>> 0; }
  return t;
})();

// Sama dengan zlib.crc32(data, nilai) di Python (generator resmi memanggilnya dengan nilai awal 0xFFFFFFFF).
export function crc32(data, nilai = 0xffffffff) {
  let c = (nilai ^ 0xffffffff) >>> 0;
  for (const b of data) c = (TABEL[(c ^ b) & 0xff] ^ (c >>> 8)) >>> 0;
  return (c ^ 0xffffffff) >>> 0;
}

function entriDasar(ns, tipe, span, kunci) {
  const e = new Uint8Array(32).fill(0xff);
  e[0] = ns; e[1] = tipe; e[2] = span; e[3] = 0xff;
  const bytes = new TextEncoder().encode(kunci);
  if (bytes.length === 0 || bytes.length > 15) throw new Error("kunci NVS harus 1-15 byte");
  e.fill(0x00, 8, 24);                                  // kunci diisi nol di sisanya (sama dengan generator resmi)
  e.set(bytes, 8);
  return e;
}

function segel(e) {                                      // CRC entri atas byte 0-3 dan 8-31
  const bahan = new Uint8Array(28); bahan.set(e.subarray(0, 4), 0); bahan.set(e.subarray(8, 32), 4);
  new DataView(e.buffer, e.byteOffset).setUint32(4, crc32(bahan), true);
  return e;
}

function entriAngka(ns, kunci, tipe, nilai) {
  const e = entriDasar(ns, tipe, 1, kunci);
  const v = new DataView(e.buffer, e.byteOffset);
  if (tipe === TIPE_U8) v.setUint8(24, nilai); else v.setUint16(24, nilai, true);
  return segel(e);
}

function entriString(ns, kunci, teks) {
  const isi = new Uint8Array([...new TextEncoder().encode(teks), 0]);       // termasuk penutup nol
  if (isi.length > 4000) throw new Error("string NVS terlalu panjang");
  const blok = Math.ceil(isi.length / 32), kepala = entriDasar(ns, TIPE_STRING, 1 + blok, kunci);
  const v = new DataView(kepala.buffer, kepala.byteOffset);
  v.setUint16(24, isi.length, true); v.setUint16(26, 0xffff, true); v.setUint32(28, crc32(isi), true);
  const entri = [segel(kepala)];
  for (let i = 0; i < blok; i++) {
    const b = new Uint8Array(32).fill(0xff);
    b.set(isi.subarray(i * 32, i * 32 + 32));
    entri.push(b);
  }
  return entri;
}

export function periksaMasukan(a) {
  const enc = new TextEncoder();
  const ssid = enc.encode(String(a.ssid ?? "")).length, sandi = enc.encode(String(a.password ?? "")).length;
  if (ssid < 1 || ssid > 32) throw new Error("Nama WiFi harus 1-32 karakter.");
  if (sandi !== 0 && (sandi < 8 || sandi > 63)) throw new Error("Kata sandi WiFi harus 8-63 karakter (kosong hanya untuk WiFi terbuka).");
  const ip = String(a.target_ip ?? "").split(".");
  if (ip.length !== 4 || ip.some((x) => !/^\d{1,3}$/.test(x) || Number(x) > 255)) throw new Error("Alamat tujuan harus berbentuk 192.168.1.255.");
  if (!Number.isInteger(a.target_port) || a.target_port < 1024 || a.target_port > 65535) throw new Error("Port tujuan harus 1024-65535.");
  if (!Number.isInteger(a.node_id) || a.node_id < 0 || a.node_id > 255) throw new Error("Node ID harus 0-255.");
}

export function buatNvs(a) {
  periksaMasukan(a);
  const ns = entriDasar(0, TIPE_U8, 1, "csi_cfg");
  ns[24] = 1;                                             // entri namespace: nilai = indeks namespace (1); byte 25-31 tetap 0xFF
  const entri = [segel(ns), ...entriString(1, "ssid", a.ssid), ...entriString(1, "password", a.password ?? ""), ...entriString(1, "target_ip", a.target_ip),
                 entriAngka(1, "target_port", TIPE_U16, a.target_port), entriAngka(1, "node_id", TIPE_U8, a.node_id)];
  if (entri.length > MAKS_ENTRI) throw new Error("Konfigurasi terlalu besar untuk satu halaman NVS.");
  const hasil = new Uint8Array(UKURAN_PARTISI).fill(0xff);
  const v = new DataView(hasil.buffer);
  v.setUint32(0, 0xfffffffe, true); v.setUint32(4, 0, true); hasil[8] = VERSI;     // halaman aktif, nomor urut 0, versi 2
  v.setUint32(28, crc32(hasil.subarray(4, 28)), true);
  const bitmap = hasil.subarray(32, 64);
  entri.forEach((e, i) => { bitmap[i >> 2] &= ~(1 << ((i & 3) * 2)); hasil.set(e, 64 + i * 32); });   // status entri 0b10 = tertulis
  return hasil;
}

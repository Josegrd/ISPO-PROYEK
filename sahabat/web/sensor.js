// Sensor WiFi: chip di baris atas, dan klik chip membuka panel dengan grafik skor beberapa menit terakhir. Dipakai aplikasi lokal dan cloud.
// Sensor ini menunjukkan GERAK di sekitar jalur sinyal (bukan orang diam, bukan jatuh) dan tidak pernah membunyikan alarm.
// Dua penilai berdampingan: (1) skor turbulensi buatan kita (penghubung/csi.py) dan (2) deteksi BAWAAN firmware RuView di dalam papan (kehadiran,
// jumlah orang, gerak, energi gerak, napas, detak) yang dilaporkan sebagai `rv`. Keduanya masih belum divalidasi di proyek ini.
// Riwayat grafik hanya di memori browser (hilang saat halaman ditutup). Teks dari server hanya lewat textContent.
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const TEKS = { belum_kalibrasi: "belum dikalibrasi", tenang: "tenang", ada_gerak: "ada gerakan", tanpa_data: "tanpa data" };
  const WARNA = { tenang: "#34c759", ada_gerak: "#f2c46d", belum_kalibrasi: "#a0a0a0", tanpa_data: "#a0a0a0" };
  const Z_MASUK = 4, Z_KELUAR = 2;                       // sama dengan penghubung/csi.py
  const BASI_MS = 5000, MAKS_TITIK = 180, MIN_SUMBU = 12, MAKS_SUMBU = 20;      // sumbu 12-20σ: nilai ekstrem dipotong di atas supaya ambang tetap terbaca
  const riwayat = new Map();                              // kunci -> {nama, titik: [{t, skor}], terima}
  let terbuka = null, dialog = null, kanvas = null, kanvasRv = null, daftarTerakhir = [];

  function el(tag, teks, kelas) {
    const e = document.createElement(tag);
    if (teks !== undefined) e.textContent = teks;
    if (kelas) e.className = kelas;
    return e;
  }

  function buatDialog() {
    dialog = el("dialog"); dialog.id = "sensor-dialog"; dialog.setAttribute("aria-labelledby", "sensor-judul");
    const kepala = el("div", undefined, "history-head dlg-kepala"), judul = el("h2", "Sensor WiFi"); judul.id = "sensor-judul";
    const tutup = el("button", "Tutup"); tutup.type = "button"; tutup.addEventListener("click", () => dialog.close());
    kepala.append(judul, tutup);
    kanvas = el("canvas"); kanvas.id = "sensor-grafik"; kanvas.width = 720; kanvas.height = 220;
    kanvas.setAttribute("aria-label", "Grafik skor sensor WiFi beberapa menit terakhir");
    const status = el("p"); status.id = "sensor-status";
    kanvasRv = el("canvas"); kanvasRv.id = "sensor-grafik-rv"; kanvasRv.width = 720; kanvasRv.height = 130;
    kanvasRv.setAttribute("aria-label", "Grafik energi gerak menurut RuView");
    const rv = el("p", undefined, "catatan"); rv.id = "sensor-rv";
    const rvCatatan = el("p", "Deteksi RuView dihitung di dalam papan oleh firmware RuView. Ini estimasi yang belum divalidasi di proyek ini: napas dan detak dari WiFi "
      + "bukan data medis, jumlah orang dan indikasi jatuh bisa keliru, dan tidak satu pun dari ini membunyikan alarm.", "catatan");
    const rinci = el("p", undefined, "catatan"); rinci.id = "sensor-rinci";
    const arti = el("p", `Skor = berapa kali sebaran sinyal dibanding saat ruangan tenang. Di atas ${Z_MASUK}σ selama 2 detik dianggap ada gerakan, di bawah ${Z_KELUAR}σ selama 3 detik kembali tenang. `
      + "Sensor ini hanya menunjukkan gerak di dekat jalur sinyal antara papan dan router. Ia tidak mendeteksi jatuh, tidak mendeteksi orang yang diam, dan tidak membunyikan alarm.", "catatan");
    const tautanDasbor = el("a", "Buka dasbor RuView", "tombol-ruview"); tautanDasbor.id = "sensor-ruview-link";
    tautanDasbor.target = "_blank"; tautanDasbor.rel = "noopener noreferrer";
    dialog.append(kepala, kanvas, status, rinci, el("h3", "Deteksi RuView (di dalam papan)"), kanvasRv, rv, rvCatatan, tautanDasbor, arti);
    dialog.addEventListener("close", () => { terbuka = null; });
    document.body.append(dialog);
  }

  function gambar() {
    const r = terbuka && riwayat.get(terbuka);
    if (!r || !dialog || !dialog.open) return;
    const c = kanvas.getContext("2d"), w = kanvas.width, h = kanvas.height, p = 28;
    const puncak = Math.min(MAKS_SUMBU, Math.max(MIN_SUMBU, ...r.titik.map((t) => t.skor)));
    const y = (v) => h - p - (Math.min(v, puncak) / puncak) * (h - p - 8);
    c.clearRect(0, 0, w, h);
    c.fillStyle = "#0b0f15"; c.fillRect(0, 0, w, h);
    c.fillStyle = "rgba(242,196,109,0.10)"; c.fillRect(p, y(puncak), w - p - 6, y(Z_MASUK) - y(puncak));      // zona "ada gerakan"
    c.font = "12px system-ui, sans-serif"; c.lineWidth = 1;
    for (const [v, warna, label] of [[Z_MASUK, "#f2c46d", `${Z_MASUK}σ masuk`], [Z_KELUAR, "#7d7d7d", `${Z_KELUAR}σ keluar`]]) {
      c.strokeStyle = warna; c.setLineDash([5, 4]); c.beginPath(); c.moveTo(p, y(v)); c.lineTo(w - 6, y(v)); c.stroke();
      c.fillStyle = warna; c.fillText(label, p + 4, v === Z_MASUK ? y(v) - 4 : y(v) + 13);          // label masuk di atas garisnya, keluar di bawahnya
    }
    c.setLineDash([]); c.strokeStyle = "#555"; c.beginPath(); c.moveTo(p, 8); c.lineTo(p, h - p); c.lineTo(w - 6, h - p); c.stroke();
    c.fillStyle = "#a0a0a0"; c.fillText("0", 12, h - p + 4); c.fillText(String(Math.round(puncak)), 6, 16);
    const n = r.titik.length;
    if (n > 1) {
      const x = (i) => p + (i / (MAKS_TITIK - 1)) * (w - p - 6), mulai = MAKS_TITIK - n;
      c.lineWidth = 2.5; c.lineJoin = "round"; c.strokeStyle = "#e6edf7"; c.beginPath();
      r.titik.forEach((t, i) => { const px = x(mulai + i), py = y(t.skor); i ? c.lineTo(px, py) : c.moveTo(px, py); });
      c.stroke();
    }
    c.fillStyle = "#a0a0a0"; c.fillText(`${Math.round(Math.min(n, MAKS_TITIK) / 60 * 10) / 10} menit terakhir`, w - 130, h - 8);
    gambarRv(r);
    const tautan = $("sensor-ruview-link"), alamat = urlDasbor();
    tautan.hidden = !alamat; if (alamat) tautan.href = alamat;
    const z = daftarTerakhir.find((d) => d.kunci === terbuka);
    $("sensor-judul").textContent = "Sensor WiFi: " + r.nama;
    if (z) {
      $("sensor-status").textContent = `${TEKS[z.tingkat] || z.tingkat}` + (z.tingkat === "ada_gerak" ? ` · ${z.skor}σ` : "");
      $("sensor-status").style.color = WARNA[z.tingkat] || "#fff";
      const rv = z.rv;
      $("sensor-rv").textContent = !rv ? "Belum ada data RuView." : `${rv.hadir ? "Ada orang" : "Kosong"} (skor kehadiran ${rv.skor_hadir}) · orang: ${rv.orang} · gerak: ${rv.gerak ? "ya" : "tidak"} · energi gerak ${rv.energi}`
        + ` · napas ${rv.napas > 0 ? rv.napas + "/menit" : "-"} · detak ${rv.detak > 0 ? rv.detak + "/menit" : "-"}` + (rv.jatuh ? " · RuView menandai INDIKASI JATUH (tidak membunyikan alarm)" : "");
      $("sensor-rinci").textContent = `${z.paket} paket/dtk · RSSI ${z.rssi} dBm` + (z.tingkat === "belum_kalibrasi" ? " · dasar ruangan belum direkam (python -m penghubung sensor kalibrasi)" : "");
    }
  }

  // Energi gerak menurut RuView: garis sederhana dengan sumbu otomatis; titik tanpa data RuView dilewati.
  function gambarRv(r) {
    const c = kanvasRv.getContext("2d"), w = kanvasRv.width, h = kanvasRv.height, p = 28;
    c.clearRect(0, 0, w, h); c.fillStyle = "#0b0f15"; c.fillRect(0, 0, w, h);
    const ada = r.titik.filter((t) => t.energi !== null);
    c.font = "12px system-ui, sans-serif"; c.fillStyle = "#a0a0a0";
    if (ada.length < 2) { c.fillText("Belum ada data RuView dari papan ini (firmware RuView mengirim paket vitals ±1 per detik).", p, h / 2); return; }
    const puncak = Math.max(10, ...ada.map((t) => t.energi)) * 1.1;
    const y = (v) => h - p - (v / puncak) * (h - p - 8), x = (i) => p + (i / (MAKS_TITIK - 1)) * (w - p - 6), mulai = MAKS_TITIK - r.titik.length;
    c.strokeStyle = "#555"; c.beginPath(); c.moveTo(p, 8); c.lineTo(p, h - p); c.lineTo(w - 6, h - p); c.stroke();
    c.fillText("0", 12, h - p + 4); c.fillText(String(Math.round(puncak)), 4, 16); c.fillText("energi gerak (RuView)", w - 150, h - 8);
    c.lineWidth = 2.5; c.lineJoin = "round"; c.strokeStyle = "#7cc4ff"; c.beginPath();
    let buka = false;
    r.titik.forEach((t, i) => { if (t.energi === null) { buka = false; return; } const px = x(mulai + i), py = y(t.energi); buka ? c.lineTo(px, py) : c.moveTo(px, py); buka = true; });
    c.stroke();
  }

  function teksRv(rv) {
    if (!rv) return "RuView: belum ada data";
    return `RuView: ${rv.hadir ? "ada orang" : "kosong"}` + (rv.hadir && rv.orang ? ` (${rv.orang})` : "") + (rv.gerak ? " · gerak" : "");
  }

  // Alamat dasbor RuView (server RuView terpisah): diisi halaman lewat window.SahabatRuViewUrl. Kosong = tombol tidak tampil.
  // Hanya alamat http(s): nilai lain (mis. javascript:) tidak pernah dipakai.
  function urlDasbor() {
    const u = String(window.SahabatRuViewUrl || "");
    return /^https?:\/\//i.test(u) ? u : "";
  }

  function tampilkan(daftar) {
    const box = $("sensor-strip");
    if (!box) return;
    box.hidden = !daftar.length;
    const tanda = daftar.map((z) => z.kunci).join("|");
    if (box.dataset.tanda !== tanda) {                     // tombol dibuat ulang hanya bila daftar berubah, supaya klik tidak hilang
      box.textContent = ""; box.dataset.tanda = tanda;
      for (const z of daftar) {
        const b = el("button", undefined, "cip"); b.type = "button"; b.dataset.kunci = z.kunci; b.title = "Klik untuk grafik";
        b.addEventListener("click", () => { if (!dialog) buatDialog(); terbuka = z.kunci; dialog.showModal(); gambar(); });
        box.append(b);
      }
    }
    let jalan = box.querySelector("a.tombol-ruview-chip");
    const alamat = urlDasbor();
    if (alamat && !jalan) { jalan = el("a", "Dasbor RuView ↗", "cip tombol-ruview-chip"); jalan.target = "_blank"; jalan.rel = "noopener noreferrer"; box.append(jalan); }
    if (jalan) { jalan.hidden = !alamat; if (alamat) jalan.href = alamat; }
    for (const z of daftar) {
      const b = box.querySelector(`[data-kunci="${CSS.escape(z.kunci)}"]`);
      if (!b) continue;
      const basi = z.tingkat === "tanpa_data";
      b.dataset.sensor = basi ? "tanpa_data" : (z.tingkat === "ada_gerak" || (z.rv && z.rv.hadir) ? "ada_gerak" : z.tingkat);     // kuning bila salah satu penilai melihat orang atau gerak
      b.textContent = `Wi-Fi ${z.nama}: ${TEKS[z.tingkat] || z.tingkat}` + (z.tingkat === "ada_gerak" ? ` · ${z.skor}σ` : "") + (z.rv ? ` · ${teksRv(z.rv)}` : "");
    }
  }

  // daftar: [{kunci?, id?, nama, tingkat, skor, paket, rssi, terima?}]; terima = waktu (ms) data diterima; tanpa itu dianggap baru saja.
  function masuk(daftar) {
    const sekarang = Date.now(), hasil = [];
    for (const z of daftar || []) {
      const kunci = String(z.kunci ?? z.id ?? z.nama), terima = z.terima ?? sekarang;
      const basi = sekarang - terima > BASI_MS;
      let r = riwayat.get(kunci);
      if (!r) { r = { nama: z.nama, titik: [], terima: 0 }; riwayat.set(kunci, r); }
      r.nama = z.nama;
      if (terima !== r.terima && !basi) {                  // satu titik per data baru, bukan per penggambaran ulang
        r.terima = terima; r.titik.push({ t: terima, skor: Number(z.skor) || 0, energi: z.rv ? Number(z.rv.energi) || 0 : null });
        if (r.titik.length > MAKS_TITIK) r.titik.shift();
      }
      hasil.push({ ...z, kunci, tingkat: basi ? "tanpa_data" : z.tingkat, paket: basi ? 0 : z.paket });
    }
    for (const k of [...riwayat.keys()]) if (!hasil.some((z) => z.kunci === k)) riwayat.delete(k);
    daftarTerakhir = hasil;
    tampilkan(hasil); gambar();
  }

  window.SahabatSensor = { masuk };
})();

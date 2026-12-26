// Atur kamera CCTV dari halaman web (padanan "Cari otomatis / Pilih merek / Alamat lengkap / Tes sambungan" di aplikasi lokal).
// Server tidak bisa melihat jaringan sekolah, jadi tiap perintah diteruskan ke penghubung (POST /api/penghubung/{id}/perintah).
// Semua teks dari penghubung/server hanya lewat textContent. Kata sandi hanya dikirim sekali dan dikosongkan dari isian setelahnya.
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  let token = null, mode = "cari", merek = [], dipilih = null, sibuk = false, ulangiBuka = 0, antri = new Set(), kejadianBuka = null, adaPenyambung = false;

  function node(tag, teks, kelas) {
    const e = document.createElement(tag);
    if (teks !== undefined) e.textContent = teks;
    if (kelas) e.className = kelas;
    return e;
  }

  async function api(url, body) {
    const opsi = { method: body ? "POST" : "GET", headers: { "Content-Type": "application/json", Authorization: "Bearer " + token } };
    if (body) opsi.body = JSON.stringify(body);
    try {
      const r = await fetch(url, opsi);
      let data = {};
      try { data = await r.json(); } catch (e) { /* kosong */ }
      return { status: r.status, data };
    } catch (e) {
      return { status: 0, data: { error: "Server tidak terjangkau." } };
    }
  }

  const idPenghubung = () => Number($("kc-penghubung").value) || 0;
  const perintah = (isi) => api(`/api/penghubung/${idPenghubung()}/perintah`, isi);

  function tampilkanMode() {
    document.querySelectorAll("[data-kc-mode]").forEach((b) => { b.dataset.aktif = b.dataset.kcMode === mode ? "1" : "0"; });
    const bentuk = mode === "cari" ? (dipilih ? "onvif" : "") : mode;
    document.querySelectorAll("[data-kc-hanya]").forEach((e) => { e.hidden = !e.dataset.kcHanya.split(" ").includes(bentuk); });
    $("kc-cari").hidden = mode !== "cari";
    $("kc-form").hidden = mode === "cari" && !dipilih;
  }

  function aturPesanUji(teks, ok, cuplikan) {
    const p = $("kc-uji-pesan"); p.textContent = teks || ""; p.dataset.ok = ok ? "1" : "0";
    const g = $("kc-cuplikan");
    if (cuplikan) { g.src = "data:image/jpeg;base64," + cuplikan; g.hidden = false; } else { g.removeAttribute("src"); g.hidden = true; }
  }

  function kunci(sibukBaru) {
    sibuk = sibukBaru;
    for (const id of ["kc-tes", "kc-simpan"]) $(id).disabled = sibukBaru || !adaPenyambung;      // tombol cari tidak pernah dimatikan: tombol itu juga "muat ulang"
    if (!sibukBaru && antri.size) { const f = antri.values().next().value; antri.delete(f); setTimeout(f, 0); }              // tekanan yang tertunda dijalankan setelah pekerjaan selesai
  }

  // Tombol cari selalu bisa ditekan. Penyambung belum tersambung: periksa ulang sambungan. Masih ada pekerjaan lain: ingat, jalankan setelah selesai.
  async function bisaCari(fungsi, infoId) {
    if (sibuk) { antri.add(fungsi); $(infoId).textContent = "Masih ada pekerjaan lain. Pencarian ini jalan sendiri setelah selesai."; return false; }
    if (!adaPenyambung) {
      $(infoId).textContent = "Memeriksa Penyambung…";
      if (kejadianBuka) await buka(kejadianBuka);           // buka() mencari sendiri bila Penyambung sudah tersambung
      return false;
    }
    return true;
  }

  function badanForm(aksi) {
    const isi = { aksi, cara: mode === "cari" ? "onvif" : mode, nama: $("kc-nama").value.trim(), pengguna: $("kc-pengguna").value, sandi: $("kc-sandi").value,
                  substream: $("kc-sub").checked, audio: $("kc-audio").checked };
    if (isi.cara === "merek") {
      isi.merek = $("kc-merek").value; isi.host = $("kc-host").value.trim(); isi.channel = $("kc-channel").value.trim() || "1";
      if ($("kc-port").value) isi.port = Number($("kc-port").value);
    } else if (isi.cara === "onvif") {
      isi.xaddr = dipilih ? dipilih.xaddr : ""; isi.channel = Number($("kc-onvif-channel").value) || 1;
    } else {
      isi.alamat = $("kc-alamat").value.trim();
    }
    return isi;
  }

  async function muatDaftar() {
    const r = await perintah({ aksi: "daftar" });
    const ul = $("kc-daftar"); ul.textContent = "";
    if (!r.data.ok) { ul.append(node("li", r.data.error || "Daftar kamera belum bisa dimuat.")); return; }
    if (!r.data.kamera.length) ul.append(node("li", "Belum ada kamera yang terdaftar."));
    for (const k of r.data.kamera) {
      const li = node("li");
      li.append(node("div", k.nama + (k.audio ? " (dengan suara)" : ""), "judul"), node("div", k.alamat, "rinci"));
      const b = node("button", "Hapus"); b.type = "button";
      b.addEventListener("click", async () => {
        if (sibuk) return;
        kunci(true); $("kc-info").textContent = "Menghapus…";
        const h = await perintah({ aksi: "hapus", id: k.id });
        $("kc-info").textContent = h.data.ok ? "Kamera sudah dihapus." : (h.data.error || "Gagal menghapus.");
        kunci(false); setTimeout(muatDaftar, h.data.ok ? 4000 : 0);
      });
      li.append(b); ul.append(li);
    }
  }

  async function cari() {
    if (!(await bisaCari(cari, "kc-info"))) return;
    kunci(true); $("kc-info").textContent = "Mencari kamera di jaringan sekolah…"; $("kc-ditemukan").textContent = ""; dipilih = null; tampilkanMode();
    const r = await perintah({ aksi: "cari" });
    kunci(false);
    if (!r.data.ok) { $("kc-info").textContent = r.data.error || "Pencarian gagal."; return; }
    const hasil = r.data.ditemukan || [];
    $("kc-info").textContent = hasil.length ? `Ketemu ${hasil.length} alat di jaringan sekolah.` : "Kamera tidak ketemu. Kalau kamu tahu alamat kameranya, pilih Ketik alamat kamera.";
    $("kc-cari-tombol").textContent = "Cari ulang";
    for (const d of hasil) {
      const li = node("li");
      li.append(node("div", d.host, "judul"), node("div", d.xaddr ? (d.nama || "Kamera") : "Mungkin kamera atau alat rekam: pilih merek kamera", "rinci"));
      const b = node("button", "Pilih"); b.type = "button";
      b.addEventListener("click", d.xaddr ? () => {
        dipilih = d; $("kc-onvif-judul").textContent = "Kamera dipilih: " + d.host + (d.nama ? " (" + d.nama + ")" : "");
        if (!$("kc-nama").value) $("kc-nama").value = d.nama || d.host;
        tampilkanMode(); $("kc-pengguna").focus();
      } : () => {                                                       // tanpa ONVIF: IP sudah diketahui, guru memilih merek
        mode = "merek"; dipilih = null; $("kc-host").value = d.host; aturPesanUji("", true, ""); tampilkanMode(); $("kc-merek").focus();
      });
      li.append(b); $("kc-ditemukan").append(li);
    }
  }

  async function tes() {
    kunci(true); aturPesanUji("Mencoba menyambungkan…", true, "");
    const r = await perintah(badanForm("uji"));
    kunci(false);
    aturPesanUji(r.data.ok ? r.data.pesan : (r.data.error || "Belum berhasil disambungkan."), !!r.data.ok, r.data.cuplikan || "");
  }

  async function simpan(ev) {
    ev.preventDefault();
    if (sibuk) return;
    kunci(true); aturPesanUji("Mencoba menyambungkan lalu menyimpan…", true, "");
    const r = await perintah(badanForm("tambah"));
    kunci(false);
    aturPesanUji(r.data.ok ? "Kamera sudah disimpan. Tunggu beberapa detik sampai kameranya muncul di halaman ini." : (r.data.error || "Gagal menyimpan."),
                 !!r.data.ok, r.data.cuplikan || "");
    if (r.data.ok) { $("kc-sandi").value = ""; $("kc-nama").value = ""; dipilih = null; setTimeout(() => { muatDaftar(); tampilkanMode(); }, 4000); }
  }

  function sesuaikanMerek() {
    const m = merek.find((x) => x.id === $("kc-merek").value);
    if (!m) return;
    $("kc-port").placeholder = String(m.port); $("kc-channel-bungkus").hidden = !m.channel;
  }

  function isiMerek() {
    const s = $("kc-merek"); s.textContent = "";
    for (const m of merek) { const o = node("option", m.nama); o.value = m.id; s.append(o); }
    sesuaikanMerek();
  }

  // ---- Sensor WiFi (papan ESP32): daftar, cari di jaringan, tambah lewat node ID, hapus ----
  async function muatSensor() {
    const r = await perintah({ aksi: "daftar_sensor" });
    const ul = $("ks-daftar"); ul.textContent = "";
    if (!r.data.ok) { ul.append(node("li", r.data.error || "Daftar sensor belum bisa dimuat.")); return; }
    if (!r.data.sensor.length) ul.append(node("li", "Belum ada papan yang dipasang."));
    for (const s of r.data.sensor) {
      const li = node("li");
      li.append(node("div", s.nama, "judul"),
                node("div", (s.node !== null ? `nomor papan ${s.node}` : (s.ip ? `alamat ${s.ip}` : "papan mana pun")) + (s.dikalibrasi ? " · sudah disetel" : " · belum disetel (tulisan abu-abu)"), "rinci"));
      const kal = node("button", s.dikalibrasi ? "Setel ulang" : "Setel awal"); kal.type = "button"; kal.disabled = sibuk;
      kal.addEventListener("click", () => kalibrasi(s));
      li.append(kal);
      const b = node("button", "Hapus"); b.type = "button"; b.disabled = sibuk;
      b.addEventListener("click", async () => {
        if (sibuk) return;
        kunci(true); $("ks-info").textContent = "Menghapus…";
        const h = await perintah({ aksi: "hapus_sensor", id: s.id });
        $("ks-info").textContent = h.data.ok ? "Papan sudah dihapus." : (h.data.error || "Gagal menghapus.");
        kunci(false); setTimeout(muatSensor, h.data.ok ? 4000 : 0);
      });
      li.append(b); ul.append(li);
    }
  }

  // Kalibrasi dasar: papan merekam seberapa "tenang" ruangan, sebagai pembanding untuk gerakan. Orang di area papan harus diam atau keluar selama perekaman,
  // kalau tidak, dasarnya terlalu longgar dan gerakan kecil tidak terbaca.
  const DETIK_KALIBRASI = 30, ABA_ABA_S = 8;
  async function kalibrasi(s) {
    if (sibuk) { $("ks-info").textContent = "Sedang ada pencarian lain yang berjalan. Tunggu beberapa detik, lalu tekan lagi."; return; }
    kunci(true);
    for (let n = ABA_ABA_S; n > 0; n--) { $("ks-info").textContent = `Setel awal "${s.nama}": kosongkan area papan atau duduk diam. Mulai dalam ${n} detik…`; await new Promise((r) => setTimeout(r, 1000)); }
    const mulai = Date.now();
    const hitung = setInterval(() => { $("ks-info").textContent = `Papan sedang mengenali suasana tenang… jangan bergerak. Sisa ${Math.max(0, DETIK_KALIBRASI - Math.round((Date.now() - mulai) / 1000))} detik.`; }, 500);
    const r = await perintah({ aksi: "kalibrasi_sensor", id: s.id, detik: DETIK_KALIBRASI });
    clearInterval(hitung);
    kunci(false);
    $("ks-info").textContent = r.data.ok ? `Selesai! Papan sudah mengenali suasana tenang. Coba berjalan di dekat papan.`
                                         : (r.data.error || "Belum berhasil. Coba lagi.");
    muatSensor();
  }

  async function cariSensor() {
    if (!(await bisaCari(cariSensor, "ks-info"))) return;
    kunci(true); $("ks-info").textContent = "Mencari papan di sekitar… (sekitar 6 detik)"; $("ks-ditemukan").textContent = "";
    const r = await perintah({ aksi: "cari_sensor" });
    kunci(false);
    if (!r.data.ok) { $("ks-info").textContent = r.data.error || "Pencarian gagal."; return; }
    const papan = r.data.papan || [];
    $("ks-info").textContent = papan.length ? `Ketemu ${papan.length} papan.` : "Papan tidak ketemu. Pastikan papan menyala dan sudah diberi WiFi sekolah (pakai tombol Pasang papan baru).";
    for (const p of papan) {
      const li = node("li");
      li.append(node("div", `Papan nomor ${p.node} · alamat ${p.ip}`, "judul"),
                node("div", `Terdengar ${p.paket} kiriman data` + (p.vitals ? " · alat pintar di dalam papan aktif" : "") + (p.terdaftar ? ` · sudah dipasang sebagai "${p.nama}"` : ""), "rinci"));
      if (!p.terdaftar) {
        const nama = node("input"); nama.type = "text"; nama.maxLength = 40; nama.value = `Papan ${p.node}`; nama.setAttribute("aria-label", "Nama papan");
        const b = node("button", "Tambah"); b.type = "button";
        b.addEventListener("click", async () => {
          if (sibuk) return;
          kunci(true); $("ks-info").textContent = "Menambahkan…";
          const h = await perintah({ aksi: "tambah_sensor", nama: nama.value.trim(), node: p.node });
          $("ks-info").textContent = h.data.ok ? "Papan sudah ditambahkan. Tunggu beberapa detik sampai tulisan sensornya muncul." : (h.data.error || "Gagal menambahkan.");
          kunci(false); if (h.data.ok) setTimeout(() => { muatSensor(); $("ks-ditemukan").textContent = ""; }, 4000);
        });
        li.append(nama, b);
      }
      $("ks-ditemukan").append(li);
    }
  }

  async function buka(ev) {
    const d = ev.detail || {}; token = d.token; kejadianBuka = ev;
    $("kelola-cctv").hidden = !d.admin; $("kelola-sensor").hidden = !d.admin;
    if (!d.admin) return;
    const r = await api("/api/penghubung");
    const pilih = $("kc-penghubung"); pilih.textContent = "";
    if (r.status !== 200) { $("kc-info").textContent = r.data.error || "Daftar Penyambung belum bisa dimuat."; return; }
    merek = r.data.merek || []; isiMerek();
    const daring = new Set(r.data.daring || []);
    const sem = await api("/api/perangkat");
    const daftar = ((sem.data && sem.data.perangkat) || []).filter((p) => p.nama !== "Browser" && !p.dicabut);
    for (const p of daftar) { const o = node("option", p.nama + (daring.has(p.id) ? " (tersambung)" : " (belum tersambung)")); o.value = p.id; pilih.append(o); }   // tidak dimatikan: Chrome menampilkan kotak kosong bila semua pilihan mati
    const ada = daftar.some((p) => daring.has(p.id));
    if (ada) pilih.value = String(daftar.find((p) => daring.has(p.id)).id);
    else if (daftar.length) pilih.value = String(daftar[daftar.length - 1].id);
    adaPenyambung = ada;
    for (const id of ["kc-tes", "kc-simpan"]) $(id).disabled = !ada || sibuk;
    $("kc-mati").hidden = ada;                                // alasan tombol abu-abu tampil di dekat tombolnya, bukan hanya di atas dialog
    const belum = daftar.length ? "Belum ada Penyambung yang tersambung. Nyalakan program Penyambung di komputer sekolah, lalu tekan tombol cari lagi (halaman ini juga mencoba sendiri tiap 5 detik)."
      : "Belum ada Penyambung di akun ini (atau aksesnya sudah dicabut). Unduh program Penyambung lewat tombol Unduh di atas, pasang di komputer sekolah, lalu kembali ke sini.";
    $("kc-info").textContent = ada ? "" : belum;
    $("ks-info").textContent = ada ? "" : belum;
    clearTimeout(ulangiBuka);
    if (!ada && $("dlg-kamera").open) ulangiBuka = setTimeout(() => buka(ev), 5000);          // penghubung baru dinyalakan: tombol aktif sendiri tanpa menutup dialog
    tampilkanMode();
    if (ada) { await muatDaftar(); await muatSensor(); cari(); }                            // pencarian otomatis saat dialog dibuka; berurutan: penghubung menerima satu perintah sekaligus
  }

  document.addEventListener("sahabat-kamera-dibuka", buka);
  document.querySelectorAll("[data-kc-mode]").forEach((b) => b.addEventListener("click", () => { mode = b.dataset.kcMode; dipilih = null; aturPesanUji("", true, ""); tampilkanMode(); }));
  $("kc-cari-tombol").addEventListener("click", cari);
  $("ks-cari").addEventListener("click", cariSensor);
  $("kc-tes").addEventListener("click", tes);
  $("kc-form").addEventListener("submit", simpan);
  $("kc-merek").addEventListener("change", sesuaikanMerek);
  $("kc-penghubung").addEventListener("change", muatDaftar);
  tampilkanMode();
})();

// SAHABAT Sekolah (cloud): tampilan layar penuh seperti aplikasi lokal. Masuk, pilih sumber (webcam perangkat atau CCTV lewat
// penghubung), gambar kerangka dari data server, bar status besar, dan alarm bersuara dari kamera mana pun.
// Semua teks dari server hanya lewat textContent. Token sesi hanya di sessionStorage (hilang saat tab ditutup).
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const TOKEN_KEY = "sahabat-token", KAMERA_KEY = "sahabat-kamera-id";
  let FRAME_MS = 100;                                     // jarak antar frame; diganti dari laju yang diumumkan server saat sambung (SAHABAT_CLOUD_FPS)
  // laju dari server: 5 sampai 30 per detik; angka lain diabaikan (tetap 10)
  const aturLaju = (fps) => { if (typeof fps === "number" && fps >= 5 && fps <= 30) FRAME_MS = Math.round(1000 / fps); };
  const TERTUNDA_MAKS = 3;                                // frame yang boleh terkirim tanpa jawaban: jarak jauh ke server tidak lagi membatasi laju (sama dengan Penyambung CCTV)
  const WARNA = { green: "#34c759", red: "#ff3b30", gray: "#a0a0a0", out: "#7d7d7d" };     // sama dengan warna di mesin
  const TINGKAT = { kamera_terputus: 0, aman: 1, tidak_dinilai: 2, jatuh: 3, kekerasan: 4 };
  const JENIS = { jatuh: "Jatuh", kekerasan: "Indikasi kekerasan" };
  const TEKS_BAR = { kamera_terputus: "KAMERA BELUM DINYALAKAN", menyiapkan: "MENYIAPKAN PENILAI…" };

  let token = null, ws = null, wsPantau = null, stream = null, jalan = false, siap = false, admin = false;
  let tertunda = 0, jadwalKirim = 0, waktuKirim = [], emaProses = 0, emaJeda = 0;
  let kunciSendiri = "", tulang = [], kirimMulai = 0, galatServer = "", ctxAudio = null, kunciLayar = null, kerangkaTerakhir = null;
  const sumber = new Map();                               // kunci -> {nama, jenis, status}
  const sensorWifi = new Map();                           // kunci -> {nama, tingkat, skor, paket, rssi, terima}
  const alarmTerakhir = new Map();
  const tambahan = new Map();                              // deviceId -> kamera tambahan perangkat ini {id, nama, stream, video, ws, kunci, d, ...}

  const simpan = (k, v) => { try { v === null ? sessionStorage.removeItem(k) : sessionStorage.setItem(k, v); } catch (e) { /* diabaikan */ } };
  const baca = (k) => { try { return sessionStorage.getItem(k); } catch (e) { return null; } };

  function node(tag, teks, kelas) {
    const e = document.createElement(tag);
    if (teks !== undefined) e.textContent = teks;
    if (kelas) e.className = kelas;
    return e;
  }

  async function api(url, body, method) {
    const opsi = { method: method || (body ? "POST" : "GET"), headers: { "Content-Type": "application/json" } };
    if (token) opsi.headers.Authorization = "Bearer " + token;
    if (body) opsi.body = JSON.stringify(body);
    const r = await fetch(url, opsi);
    let data = {};
    try { data = await r.json(); } catch (e) { /* kosong */ }
    return { status: r.status, data };
  }

  // ------------------------------------------------------------------ masuk dan keluar
  function layar(nama) {
    document.body.dataset.layar = nama;
    $("masuk").hidden = nama !== "masuk";
    $("sambutan").hidden = nama !== "sambutan";
    $("utama").hidden = nama !== "utama";
  }

  async function masuk(ev) {
    ev.preventDefault();
    $("pesan-masuk").textContent = "Memeriksa…";
    const r = await api("/api/masuk", { email: $("email").value, sandi: $("sandi").value });
    if (r.status === 200 && r.data.token) {
      token = r.data.token; simpan(TOKEN_KEY, token); $("sandi").value = ""; $("pesan-masuk").textContent = "";
      await bukaUtama();
    } else {
      $("pesan-masuk").textContent = r.data.error || "Gagal masuk.";
    }
  }

  async function bukaUtama() {
    const saya = await api("/api/saya");
    if (saya.status !== 200) { keluar(false); return; }
    admin = saya.data.peran === "admin";
    const grup = (saya.data.grup_anggota || []).map((g) => g.nama);
    $("nama-sekolah").textContent = saya.data.sekolah + (grup.length ? " + " + grup.join(", ") : "");
    $("sambutan-sekolah").textContent = saya.data.sekolah;
    $("sambutan-nama").textContent = saya.data.nama || "Sahabat";          // pengguna tanpa nama dipanggil "Sahabat"
    $("nama-sekolah").title = grup.length ? "Satu grup: kamera dan Riwayat akun-akun ini dipantau bersama" : "";
    window.SahabatSaya = { token, super: !!saya.data.super, email: saya.data.email, nama: saya.data.nama || "", tingkat: saya.data.tingkat,
                           sekolah: saya.data.sekolah };          // juga untuk skrip yang dimuat sesudah peristiwa ini
    document.dispatchEvent(new CustomEvent("sahabat-saya", { detail: window.SahabatSaya }));
    $("btn-atur").hidden = !admin;
    $("paket-penyambung").hidden = false;                                  // admin sekolah dan guru kelas boleh memasang Penyambung
    $("btn-pengguna").hidden = !(admin || saya.data.super);           // admin sekolah dan superadmin mengelola pengguna; guru hanya membuka
    layar("sambutan");                                   // setelah masuk, sambutan dulu; kamera baru tampil setelah Mulai
    hubungkanPantau();
    muatRingkasRiwayat(); clearInterval(timerRiwayat); timerRiwayat = setInterval(muatRingkasRiwayat, 20000);
    perbaruiAi(); clearInterval(timerAi); timerAi = setInterval(perbaruiAi, 120000);
    perbaruiTampilan();
  }

  // Penanda status pemeriksa di baris atas: aktif / mati / butuh klip / belum dipasang di server, beserta sisa kuota hari ini.
  async function perbaruiAi() {
    const chip = $("ai-chip");
    const r = await api("/api/sekolah");
    if (r.status !== 200) { chip.hidden = true; return; }
    const d = r.data; let teks, status;
    window.SahabatRuViewUrl = d.ruview_url || "";                // tombol dasbor RuView (admin dan relay menyala); kosong = tersembunyi
    if (!d.ai_tersedia) { teks = "Pemeriksa: belum tersedia"; status = "mati"; }
    else if (!d.unggah_klip) { teks = "Pemeriksa: mati (nyalakan dulu Simpan rekaman)"; status = "mati"; }
    else if (!d.ai_aktif) { teks = "Pemeriksa: dimatikan admin"; status = "mati"; }
    else { teks = "Pemeriksa: aktif" + (d.ai_kuota ? " · sisa " + d.ai_kuota.sisa + " dari " + d.ai_kuota.maks + " hari ini" : ""); status = d.ai_kuota && d.ai_kuota.sisa === 0 ? "habis" : "hidup"; }
    chip.textContent = teks; chip.dataset.status = status; chip.hidden = false;
  }

  function keluar(beritahu = true) {
    clearInterval(timerAi); $("ai-chip").hidden = true;
    hentikan(); bongkarSuara(); lepasSemuaTambahan();
    if (wsPantau) { try { wsPantau.close(); } catch (e) { /* sudah tertutup */ } wsPantau = null; }
    if (beritahu && token) api("/api/keluar", {}).catch(() => {});
    for (const k of kartuGrid.values()) tutupSiaran(k);
    window.SahabatSaya = { token: null, super: false };
    document.dispatchEvent(new CustomEvent("sahabat-saya", { detail: window.SahabatSaya }));
    token = null; simpan(TOKEN_KEY, null); sumber.clear(); alarmTerakhir.clear(); clearInterval(timerRiwayat);
    layar("masuk");
  }

  // ------------------------------------------------------------------ alarm dan status gabungan
  // Pilihan perangkat ini (volume, mikrofon, balik gambar): diingat di localStorage; bila tak tersedia, bawaan dipakai.
  const lokal = { baca: (k, b) => { try { const v = localStorage.getItem(k); return v === null ? b : v; } catch (e) { return b; } },
                  simpan: (k, v) => { try { localStorage.setItem(k, v); } catch (e) { /* diabaikan */ } } };
  let volume = Math.min(100, Math.max(0, parseInt(lokal.baca("sahabat-volume", "100"), 10) || 0)), senyap = false;
  const faktorVolume = () => 0.3 * volume / 100;
  let balik = lokal.baca("sahabat-balik", "0") === "1";

  function bunyi() {
    if (senyap) return;
    try {
      if (!ctxAudio) ctxAudio = new (window.AudioContext || window.webkitAudioContext)();
      for (let i = 0; i < 3; i++) {
        const o = ctxAudio.createOscillator(), g = ctxAudio.createGain();
        o.type = "square"; o.frequency.value = i % 2 ? 660 : 880; g.gain.value = faktorVolume();
        o.connect(g); g.connect(ctxAudio.destination);
        o.start(ctxAudio.currentTime + i * 0.35); o.stop(ctxAudio.currentTime + i * 0.35 + 0.3);
      }
    } catch (e) { /* tanpa suara: tampilan tetap berubah */ }
  }

  function periksaAlarm(kunci, st) {
    if (alarmTerakhir.has(kunci) && st.alarm_seq > alarmTerakhir.get(kunci)) { senyap = false; bunyi(); setTimeout(muatRingkasRiwayat, 3000); }
    alarmTerakhir.set(kunci, st.alarm_seq);
  }

  function terparah() {
    let paling = null;
    for (const [kunci, s] of sumber) {
      if (!s.status) continue;
      const t = TINGKAT[s.status.bar] ?? 0;
      if (paling === null || t > paling.t) paling = { t, kunci, s };
    }
    return paling;
  }

  function perbaruiTampilan() {
    // Grid: CCTV, kamera tambahan perangkat ini, dan kamera browser perangkat lain (HP/laptop lain di akun atau grup yang sama)
    const cctv = [...sumber.entries()].filter(([k, s]) => s.jenis === "cctv" || (s.jenis === "browser" && k !== kunciSendiri));
    $("utama").dataset.adaCctv = cctv.length ? "1" : "0";
    // bar: kamera yang paling parah; untuk CCTV disertai namanya
    const p = terparah();
    const bar = p ? p.s.status.bar : "kamera_terputus";
    document.body.dataset.bar = bar;
    let teks = p ? p.s.status.text : (jalan ? TEKS_BAR.menyiapkan : TEKS_BAR.kamera_terputus);   // kamera menyala, penilaian pertama belum datang
    if (p && p.kunci !== kunciSendiri && (bar === "jatuh" || bar === "kekerasan")) teks += " — " + p.s.nama;
    $("bar-text").textContent = teks;
    $("ack").hidden = !(bar === "jatuh" || bar === "kekerasan");
    $("ack").dataset.kunci = p ? p.kunci : "";
    const merah = [...sumber.entries()].filter(([, s]) => s.status && (s.status.bar === "jatuh" || s.status.bar === "kekerasan"));
    if (!merah.length) senyap = false;
    $("senyap").hidden = !merah.length; $("senyap").textContent = senyap ? "Bunyikan" : "Senyap";
    $("ack-semua").hidden = merah.length < 2;
    // chip: kamera browser bila ada, selain itu jumlah dari semua kamera
    const sendiri = sumber.get(kunciSendiri);
    const st = sendiri && sendiri.status;
    $("fps").textContent = st ? st.fps : 0;
    $("people").textContent = st ? st.people : [...sumber.values()].reduce((n, s) => n + (s.status ? s.status.people : 0), 0);
    $("info").textContent = galatServer || (st && st.slow_text) || (st && st.hemat ? "Hemat: ruangan sepi, sensor WiFi tenang" : "") ||
      (jalan && !st ? "Kamera sudah menyala. Tunggu sebentar, server sedang bersiap menilai…" : "");
    // CCTV: grid saat kamera browser mati, deretan chip kecil saat hidup
    const hidup = $("utama").dataset.kamera === "hidup";
    if (fokusCctv && !sumber.has(fokusCctv)) fokusCctv = "";           // kamera yang dipilih terputus: kembali ke tampilan biasa
    $("grid").hidden = hidup ? !fokusCctv : !cctv.length;
    $("grid-kembali").hidden = !fokusCctv;
    $("grid-kembali").textContent = hidup ? "Kembali ke webcam" : "Semua kamera";
    $("strip").hidden = !hidup || !cctv.length;
    renderGrid(cctv); renderStrip(cctv); renderDaftarCctv(cctv); renderTerlewat(); renderSensor();
    $("btn-zona").hidden = !admin || !sumber.size;
  }

  // Sensor WiFi (ESP32 + esp-csi): satu chip per sensor. Menunjukkan GERAK di sekitar jalur sinyal, bukan orang diam dan bukan jatuh; tambahan
  // bagi kamera, tidak pernah membunyikan alarm. Data lebih dari 5 detik tanpa pembaruan ditandai "tanpa data".
  // Chip dan grafik dikerjakan sahabat/web/sensor.js (dipakai bersama aplikasi lokal): klik chip untuk grafik skor beberapa menit terakhir.
  function renderSensor() {
    SahabatSensor.masuk([...sensorWifi.entries()].map(([kunci, z]) => ({ ...z, kunci })));
  }
  setInterval(() => { if (sensorWifi.size) renderSensor(); }, 2000);

  // Tombol "kejadian terlewat": guru melihat bullying yang tidak dibunyikan alarm, lalu ±30 detik terakhir kamera itu disimpan sebagai data latih.
  // Dibuat ulang hanya bila daftar kamera berubah (bukan tiap pembaruan status), supaya klik tidak hilang.
  let tandaTerlewat = "";
  function renderTerlewat() {
    const daftar = [...sumber.entries()];
    const box = $("terlewat");
    box.hidden = !daftar.length;
    const tanda = daftar.map(([k, s]) => k + "|" + s.nama).join(";");
    if (tanda === tandaTerlewat) return;
    tandaTerlewat = tanda; box.textContent = "";
    for (const [kunci, s] of daftar) {
      const b = node("button", daftar.length > 1 ? "Terlewat: " + s.nama : "Simpan kejadian terlewat");
      b.type = "button"; b.title = "Ada bullying yang tidak membunyikan alarm? Simpan ±30 detik terakhir sebagai data latih.";
      b.addEventListener("click", () => kirimTerlewat(kunci));
      box.append(b);
    }
  }

  function kabari(teks) {
    galatServer = teks; perbaruiTampilan();
    setTimeout(() => { if (galatServer === teks) { galatServer = ""; perbaruiTampilan(); } }, 5000);
  }

  function kirimTerlewat(kunci) {
    if (wsPantau && wsPantau.readyState === WebSocket.OPEN) wsPantau.send(JSON.stringify({ aksi: "terlewat", kunci }));
    else kabari("Belum tersambung ke server. Coba lagi sebentar.");
  }

  // Kartu grid bertahan antar pembaruan status (hanya teksnya diganti), supaya gambar tidak berkedip. Gambar = satu cuplikan terakhir dari
  // kamera, diambil sekitar sekali per detik selama grid terlihat (bukan siaran video; cukup untuk memastikan kamera mana yang mengirim).
  let fokusCctv = "";                                   // kunci CCTV yang dipilih guru sebagai tampilan utama ("" = webcam, atau grid bila webcam mati)
  function setFokus(kunci) {
    const webcamMati = !!kunci && jalan;
    fokusCctv = kunci;
    if (!kunci) for (const k of kartuGrid.values()) k.el.classList.remove("besar");
    if (webcamMati) {                                     // CCTV jadi tampilan utama: webcam dimatikan (mikrofon Kata kasar punya jalur sendiri dan tetap menyala)
      hentikan();
      galatServer = "Webcam dimatikan karena CCTV ditampilkan." + (kataAktif ? " Mikrofon Kata kasar tetap aktif." : "");
      setTimeout(() => { galatServer = ""; perbaruiTampilan(); }, 5000);
    }
    perbaruiTampilan();
  }

  // Baris (chip dan daftar di dialog) dibuat ulang hanya bila daftar kamera berubah; selebihnya hanya teksnya diperbarui. Status datang
  // beberapa kali per detik: kalau tombolnya diganti terus, klik guru bisa hilang di tengah jalan.
  function sinkronBaris(box, cctv, buat, ubah) {
    const tanda = cctv.map(([k, s]) => k + "|" + s.nama).join(";");
    if (box.dataset.tanda !== tanda) {
      box.textContent = ""; box.dataset.tanda = tanda;
      box._ref = cctv.map(([k, s]) => { const e = buat(k, s); box.append(e); return e; });
    }
    cctv.forEach(([, s], i) => ubah(box._ref[i], s));
  }

  // Grid mulai tepat di bawah baris tombol, berapa pun barisnya (tombol turun baris di layar sempit, tombol Terlewat, sensor).
  if (window.ResizeObserver) new ResizeObserver(() => document.documentElement.style.setProperty("--atas-h", $("atas").offsetHeight + "px")).observe($("atas"));

  const kartuGrid = new Map();                           // kunci -> {el, h3, teks, rinci, img, url, ambil}
  const JEDA_GAMBAR_MS = 1000;

  function renderGrid(cctv) {
    const g = $("grid"), ada = new Set();
    for (const [kunci, s] of cctv) {
      ada.add(kunci);
      let k = kartuGrid.get(kunci);
      if (!k) {
        const el = node("div", undefined, "kartu-cctv"), kanvas = node("canvas", undefined, "cuplikan");
        kanvas.hidden = true; kanvas.setAttribute("aria-label", "Cuplikan kamera dengan kerangka");
        k = { el, h3: node("h3"), teks: node("div", undefined, "teks"), rinci: node("div", undefined, "rinci"), kanvas, ambil: false,
              ws: null, kerangka: null, tulang: [], terakhir: 0, menggambar: false, antre: [], kenal: node("div", undefined, "kenal") };
        k.kenal.setAttribute("aria-live", "polite");
        el.append(kanvas, k.h3, k.teks, k.rinci, k.kenal);
        // Kartu besar: klik orang di gambar = kenali wajahnya. Klik di luar orang (atau kartu kecil) = perbesar/perkecil seperti biasa.
        el.addEventListener("click", (ev) => { if (el.classList.contains("besar") && kenaliKlik(kunci, k, ev)) return; el.classList.toggle("besar"); });
        kartuGrid.set(kunci, k); g.append(el);
      }
      k.lokal = lokalDari(kunci);                                      // kamera tambahan perangkat ini: digambar dari videonya sendiri
      k.el.hidden = !!fokusCctv && fokusCctv !== kunci;                 // dipilih satu kamera: hanya itu yang tampil, besar
      if (fokusCctv === kunci) k.el.classList.add("besar");
      k.el.dataset.bar = s.status ? s.status.bar : "kamera_terputus";
      k.h3.textContent = s.nama;
      k.teks.textContent = s.status ? s.status.text : "MENUNGGU GAMBAR";
      k.rinci.textContent = s.status ? `${s.status.people} orang · ${s.status.fps} penilaian per detik` +
        (s.status.dikenali && s.status.dikenali.length ? ` · Terlihat: ${s.status.dikenali.join(", ")}` : "") +
        (s.status.hemat ? " · hemat (sepi)" : "") : "";
    }
    for (const [kunci, k] of kartuGrid) if (!ada.has(kunci)) { tutupSiaran(k); k.el.remove(); kartuGrid.delete(kunci); }
  }

  // ---- kenali wajah orang yang diklik (nama hanya tampil di layar ini; tidak disimpan)
  function orangDiKlik(k, ev) {
    const c = k.kanvas, d = k.kerangka;
    if (c.hidden || !d || !d.orang || !d.ukuran || ev.target !== c) return null;
    const r = c.getBoundingClientRect(), tampil = Math.min(r.width / c.width, r.height / c.height);
    const px = (ev.clientX - r.left - (r.width - c.width * tampil) / 2) / tampil, py = (ev.clientY - r.top - (r.height - c.height * tampil) / 2) / tampil;
    const [uw, uh] = d.ukuran, skala = Math.min(c.width / uw, c.height / uh);
    const x = (px - (c.width - uw * skala) / 2) / skala, y = (py - (c.height - uh * skala) / 2) / skala;
    let pilih = null, jarak = Infinity;
    for (const o of d.orang) {
      const t = o.kp.filter((_, i) => o.conf[i] >= 0.3);
      if (t.length < 3) continue;
      const xs = t.map((p) => p[0]), ys = t.map((p) => p[1]);
      const x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = Math.min(...ys), y1 = Math.max(...ys), pad = 0.2 * Math.max(x1 - x0, y1 - y0, 20);
      if (x < x0 - pad || x > x1 + pad || y < y0 - pad || y > y1 + pad) continue;
      const j = Math.hypot(x - (x0 + x1) / 2, y - (y0 + y1) / 2);
      if (j < jarak) { jarak = j; pilih = o; }
    }
    return pilih;
  }

  function kenaliKlik(kunci, k, ev) {
    const o = orangDiKlik(k, ev);
    if (!o) return false;
    k.kenal.textContent = "Mengenali wajah…";
    clearTimeout(k.hapusKenal);
    api("/api/kamera/kenali?kunci=" + encodeURIComponent(kunci), { id: o.id }).then(({ data }) => {
      k.kenal.textContent = data.ok ? (data.nama ? `${o.label || "Orang"}: ${data.label}` : `${o.label || "Orang"}: ${data.alasan}`)
                                    : (data.error || "Gagal mengenali.");
      k.hapusKenal = setTimeout(() => { k.kenal.textContent = ""; }, 10000);
    }).catch(() => { k.kenal.textContent = "Gagal mengenali (jaringan)."; });
    return true;
  }

  // ---- siaran: tiap kartu membuka satu sambungan WebSocket selama grid terlihat; gambar mengalir selaju kamera (gerak mulus) dan kerangka
  // mengikuti penilaian terakhir. Frame yang datang saat frame sebelumnya masih digambar dilewati (yang terbaru yang dipakai).
  const SIARAN_BASI_MS = 3000;

  function gambarKartu(k, bitmap) {
    const c = k.kanvas;
    if (c.width !== bitmap.width || c.height !== bitmap.height) { c.width = bitmap.width; c.height = bitmap.height; }
    const cx = c.getContext("2d");
    cx.drawImage(bitmap, 0, 0);
    if (k.kerangka && k.kerangka.orang && k.tulang.length) lukisOrang(cx, k.kerangka, c.width, c.height, k.tulang);
    c.hidden = false;
  }

  function bukaSiaran(kunci, k) {
    const ws = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws/siaran");
    k.ws = ws; ws.binaryType = "blob";
    ws.onopen = () => ws.send(JSON.stringify({ token, kunci }));
    ws.onmessage = async (ev) => {
      if (typeof ev.data === "string") {
        let d; try { d = JSON.parse(ev.data); } catch (e) { return; }
        if (d.tulang) k.tulang = d.tulang;
        if (d.orang) k.kerangka = d;
        return;
      }
      k.terakhir = Date.now();
      k.antre.push({ blob: ev.data, t: performance.now() });
      if (k.antre.length > 30) k.antre.shift();                   // tab di latar: jangan menumpuk
    };
    ws.onclose = () => { if (k.ws === ws) k.ws = null; };       // kelolaSiaran membukanya lagi bila grid masih terlihat
  }

  // Penyangga jitter: frame diputar TUNDA_MS setelah tiba, jadi selang antar-gambar yang tidak rata di jaringan tidak terlihat sebagai gerak tersendat.
  // Tiap putaran layar hanya frame paling baru yang sudah "matang" yang digambar; yang lebih lama dilewati.
  const TUNDA_MS = 150;
  function putarSiaran(sekarang) {
    for (const k of kartuGrid.values()) {
      if (k.lokal) { gambarLokal(k, sekarang); continue; }
      if (!k.ws || k.menggambar || !k.antre.length) continue;
      let pilih = null;
      while (k.antre.length && k.antre[0].t + TUNDA_MS <= sekarang) pilih = k.antre.shift();
      if (!pilih) continue;
      k.menggambar = true;
      createImageBitmap(pilih.blob).then((bmp) => { gambarKartu(k, bmp); bmp.close(); }).catch(() => { /* frame rusak: dilewati */ }).finally(() => { k.menggambar = false; });
    }
    requestAnimationFrame(putarSiaran);
  }
  requestAnimationFrame(putarSiaran);

  function tutupSiaran(k) {
    if (k.ws) { const w = k.ws; k.ws = null; try { w.close(); } catch (e) { /* sudah tertutup */ } }
    k.kerangka = null; k.antre.length = 0;
  }

  function kelolaSiaran() {
    const perlu = !!token && !document.hidden && !$("grid").hidden;
    for (const [kunci, k] of kartuGrid) {
      if (k.lokal) continue;                                      // kamera tambahan perangkat ini tidak perlu siaran dari server
      if (perlu && !k.ws) bukaSiaran(kunci, k);
      else if (!perlu && k.ws) tutupSiaran(k);
    }
  }
  setInterval(kelolaSiaran, 1000);
  document.addEventListener("visibilitychange", kelolaSiaran);

  async function segarkanGambar() {
    if (document.hidden || $("grid").hidden || !token) return;
    for (const [kunci, k] of kartuGrid) {
      if (k.lokal || k.ambil || Date.now() - k.terakhir < SIARAN_BASI_MS) continue;   // siaran sedang mengalir: tidak perlu cuplikan cadangan
      k.ambil = true;
      try {
        const r = await fetch("/api/kamera/bingkai?kunci=" + encodeURIComponent(kunci), { headers: { Authorization: "Bearer " + token }, cache: "no-store" });
        if (r.status === 200) {
          const d = await r.json(), gambar = new Image();
          gambar.src = "data:image/jpeg;base64," + d.jpeg;
          await gambar.decode();
          const c = k.kanvas, cx = c.getContext("2d");
          c.width = gambar.naturalWidth; c.height = gambar.naturalHeight;
          cx.drawImage(gambar, 0, 0);
          lukisOrang(cx, d, c.width, c.height, d.tulang);                 // kerangka dari frame yang sama dengan gambarnya
          c.hidden = false;
        }
      } catch (e) { /* jaringan putus sesaat: coba lagi di putaran berikutnya */ }
      k.ambil = false;
    }
  }
  setInterval(segarkanGambar, JEDA_GAMBAR_MS);

  function renderStrip(cctv) {
    sinkronBaris($("strip"), cctv, (kunci) => {
      const c = node("button", undefined, "cip"); c.type = "button"; c.title = "Tampilkan kamera ini di layar utama";
      c.addEventListener("click", () => setFokus(fokusCctv === kunci ? "" : kunci));
      return c;
    }, (c, s) => { c.textContent = `${s.nama}: ${s.status ? s.status.text : "…"}`; c.dataset.bar = s.status ? s.status.bar : "kamera_terputus"; });
  }

  function renderDaftarCctv(cctv) {
    $("cctv-kosong").hidden = cctv.length > 0;
    sinkronBaris($("daftar-cctv"), cctv, (kunci, s) => {
      const kartu = node("div", undefined, "kartu-cctv");
      const b = node("button", "Tampilkan di layar utama"); b.type = "button";
      b.addEventListener("click", () => { $("dlg-kamera").close(); setFokus(kunci); });
      kartu.append(node("h3", s.nama), node("div", undefined, "teks"), b);
      return kartu;
    }, (kartu, s) => { kartu.dataset.bar = s.status ? s.status.bar : "kamera_terputus"; kartu.querySelector(".teks").textContent = s.status ? s.status.text : "MENUNGGU GAMBAR"; });
  }

  // ------------------------------------------------------------------ pantau: status semua kamera sekolah
  function hubungkanPantau() {
    if (wsPantau || !token) return;
    const s = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws/pantau");
    wsPantau = s;
    s.onopen = () => s.send(JSON.stringify({ token }));
    s.onmessage = (ev) => {
      let d; try { d = JSON.parse(ev.data); } catch (e) { return; }
      if (d.tipe === "keluar") { $("pesan-masuk").textContent = d.error || ""; keluar(false); return; }
      if (d.tipe === "daftar") {
        sensorWifi.clear();
        for (const z of d.sensor || []) sensorWifi.set(z.kunci, { ...z, terima: Date.now() });
        const ada = new Set(d.kamera.map((k) => k.kunci));
        for (const kunci of [...sumber.keys()]) if (!ada.has(kunci) && kunci !== kunciSendiri) sumber.delete(kunci);
        for (const k of d.kamera) {
          if (k.kunci === kunciSendiri) continue;
          const lama = sumber.get(k.kunci);
          sumber.set(k.kunci, { nama: k.nama, jenis: k.jenis, status: k.status || (lama && lama.status) || null });
        }
      } else if (d.tipe === "status") {
        if (d.kunci === kunciSendiri) return;               // kamera ini sudah dilaporkan langsung oleh sambungannya sendiri
        const s2 = sumber.get(d.kunci) || { nama: d.nama, jenis: d.jenis, status: null };
        s2.status = d; sumber.set(d.kunci, s2); periksaAlarm(d.kunci, d);
      } else if (d.tipe === "hilang") {
        sumber.delete(d.kunci); alarmTerakhir.delete(d.kunci);
      } else if (d.tipe === "sensor") {
        sensorWifi.set(d.kunci, { nama: d.nama, tingkat: d.tingkat, skor: d.skor, paket: d.paket, rssi: d.rssi, rv: d.rv || null, terima: Date.now() });
      } else if (d.tipe === "sensor_hilang") {
        sensorWifi.delete(d.kunci);
      } else if (d.tipe === "terlewat") {
        kabari(d.pesan || "Selesai.");
      } else if (d.tipe === "kata") {
        tampilKata((d.nama ? d.nama + ": " : "") + d.teks);      // suara kamera CCTV; teksnya sudah tersensor di server
      }
      perbaruiTampilan();
    };
    s.onclose = () => { wsPantau = null; if (token) setTimeout(hubungkanPantau, 3000); };
  }

  // ------------------------------------------------------------------ kamera perangkat ini
  async function daftarWebcam() {
    const pilih = $("pilih-webcam"); pilih.textContent = "";
    let perangkat = [];
    try { perangkat = (await navigator.mediaDevices.enumerateDevices()).filter((d) => d.kind === "videoinput"); } catch (e) { /* tak didukung */ }
    if (!perangkat.length) { pilih.append(node("option", "Kamera tidak ditemukan")); return; }
    const tersimpan = baca(KAMERA_KEY);
    perangkat.forEach((d, i) => {
      const o = node("option", d.label || `Kamera ${i + 1}`); o.value = d.deviceId;
      if (d.deviceId && d.deviceId === tersimpan) o.selected = true;
      pilih.append(o);
    });
  }

  function izinRekam() { return $("setuju-rekam").checked; }
  function sinkronIzin(dari) {
    const nilai = dari.checked;
    $("setuju-rekam").checked = nilai; $("setuju-rekam-2").checked = nilai;
    $("mulai").disabled = !nilai; $("pakai-webcam").disabled = !nilai;
  }

  function jadwalkanKirim(ms) {
    if (jadwalKirim) return;                                                    // satu jadwal saja; jawaban yang datang tidak menumpuk jadwal
    jadwalKirim = setTimeout(() => { jadwalKirim = 0; kirimFrame(); }, ms);
  }

  function kirimFrame() {
    if (!jalan || !ws || ws.readyState !== WebSocket.OPEN) return;
    if (tertunda >= TERTUNDA_MAKS) return;                                      // penuh: jawaban berikutnya yang menjadwalkan lagi
    const v = $("video"), k = $("kanvas");
    if (!v.videoWidth) { jadwalkanKirim(100); return; }
    const lebar = Math.min(640, v.videoWidth);
    k.width = lebar; k.height = Math.round(v.videoHeight * lebar / v.videoWidth);
    const cx = k.getContext("2d");
    cx.setTransform(balik ? -1 : 1, 0, 0, 1, balik ? k.width : 0, 0);                  // gambar yang dikirim, dilihat, dan dinilai sama
    cx.drawImage(v, 0, 0, k.width, k.height);
    kirimMulai = performance.now();
    k.toBlob((blob) => { if (blob && jalan && ws && ws.readyState === WebSocket.OPEN) { ws.send(blob); tertunda++; waktuKirim.push(performance.now()); } }, "image/jpeg", 0.7);
    jadwalkanKirim(FRAME_MS);
  }

  function terimaPesan(ev) {
    let d;
    try { d = JSON.parse(ev.data); } catch (e) { return; }
    if (d.ack !== undefined) return;
    if (d.ok === false && d.error) {
      galatServer = d.error; perbaruiTampilan();
      if (!siap) { hentikan(); return; }
      tertunda = Math.max(0, tertunda - 1); jadwalkanKirim(FRAME_MS);               // frame ditolak (mis. rusak): jangan macet menunggu jawaban
      return;
    }
    if (!siap) {
      siap = true; kunciSendiri = d.kunci || ""; tulang = d.tulang || []; aturLaju(d.fps);
      galatServer = d.klip ? "Terhubung. Klip kejadian disimpan" + " (apa adanya, sebagai barang bukti)." : "Terhubung. Klip tidak disimpan.";
      perbaruiTampilan(); tertunda = 0; kirimFrame();
      setTimeout(() => { if (jalan) { galatServer = ""; perbaruiTampilan(); } }, 4000);
      return;
    }
    if (d.bar) {
      sumber.set(kunciSendiri, { nama: "Kamera browser", jenis: "browser", status: d });
      periksaAlarm(kunciSendiri, d); kerangkaTerakhir = d; gambarKerangka(); perbaruiTampilan();
    }
    tertunda = Math.max(0, tertunda - 1);
    const t0 = waktuKirim.shift();
    if (t0 !== undefined && d.ms !== undefined) {                                   // pengukuran untuk mencari penyebab FPS rendah (proses server / jeda jaringan)
      const jeda = performance.now() - t0;
      emaProses = emaProses ? emaProses * 0.8 + d.ms * 0.2 : d.ms; emaJeda = emaJeda ? emaJeda * 0.8 + jeda * 0.2 : jeda;
      $("lat").textContent = `· ${Math.round(emaProses)}/${Math.round(emaJeda)} ms`;
    }
    jadwalkanKirim(Math.max(0, FRAME_MS - (performance.now() - kirimMulai)));
  }

  async function mulai(deviceId) {
    if (jalan) hentikan();
    if (!izinRekam()) { galatServer = "Centang pernyataan persetujuan dulu."; perbaruiTampilan(); return; }
    // Di dalam klik (sebelum await apa pun): konteks audio dibuat dan dibuka. iPhone menolak membukanya setelah izin ditanyakan.
    ctxAudio = ctxAudio || buatKonteks();
    if (ctxAudio.state === "suspended") ctxAudio.resume();
    const konteksSuara = kataAktif ? buatKonteks({ sampleRate: 16000 }) : null;
    galatServer = "Meminta izin kamera…"; perbaruiTampilan();
    const video = { width: { ideal: 640 }, height: { ideal: 360 } };
    if (deviceId) video.deviceId = { exact: deviceId };
    let tanpaMik = false;
    try {
      try {
        stream = await navigator.mediaDevices.getUserMedia({ video, audio: kataAktif ? syaratAudio() : false });   // gambar dan suara: satu izin
      } catch (e) {
        if (!kataAktif) throw e;
        stream = await navigator.mediaDevices.getUserMedia({ video, audio: false });                              // tanpa mikrofon: kamera tetap jalan
        tanpaMik = true;
      }
    } catch (e) {
      if (konteksSuara) konteksSuara.close().catch(() => {});
      galatServer = "Kamera tidak bisa dibuka. Pastikan izin kamera diberikan dan kamera tidak dipakai aplikasi lain.";
      perbaruiTampilan(); return;
    }
    if (deviceId) simpan(KAMERA_KEY, deviceId);
    const v = $("video"); v.srcObject = stream; await v.play().catch(() => {});
    try { if (navigator.wakeLock) kunciLayar = await navigator.wakeLock.request("screen"); } catch (e) { /* tidak wajib */ }
    jalan = true; siap = false; kerangkaTerakhir = null; galatServer = ""; tertunda = 0; waktuKirim = []; emaProses = emaJeda = 0; clearTimeout(jadwalKirim); jadwalKirim = 0;
    $("utama").dataset.kamera = "hidup"; $("btn-henti").hidden = false; perbaruiTampilan();
    ws = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws/kamera");
    ws.onopen = () => ws.send(JSON.stringify({ token }));
    ws.onmessage = terimaPesan;
    ws.onclose = () => { if (jalan) { galatServer = galatServer || "Sambungan ke server terputus."; const g = galatServer; hentikan(); galatServer = g; perbaruiTampilan(); } };
    daftarWebcam();                                                                         // nama kamera baru tampil setelah izin
    if (kataAktif && stream.getAudioTracks().length && konteksSuara) sambungSuara(new MediaStream(stream.getAudioTracks().map((t) => t.clone())), konteksSuara);
    else if (konteksSuara) konteksSuara.close().catch(() => {});
    if (tanpaMik) { labelKata("Kata kasar: izin mikrofon ditolak", "mati"); galatServer = "Izin mikrofon ditolak: kamera tetap berjalan, kata kasar tidak aktif."; perbaruiTampilan(); }
  }

  function hentikan() {
    jalan = false; siap = false;
    if (ws) { try { ws.close(); } catch (e) { /* sudah tertutup */ } ws = null; }
    if (stream) { stream.getTracks().forEach((t) => t.stop()); stream = null; }
    if (kunciLayar) { kunciLayar.release().catch(() => {}); kunciLayar = null; }
    if (kunciSendiri) { sumber.delete(kunciSendiri); alarmTerakhir.delete(kunciSendiri); kunciSendiri = ""; }
    kerangkaTerakhir = null; gambarKerangka();
    $("utama").dataset.kamera = "mati"; $("btn-henti").hidden = true; galatServer = "";
    perbaruiTampilan();
  }

  // ------------------------------------------------------------------ kamera tambahan di perangkat yang sama
  // Laptop dengan kamera internal + USB, atau beberapa kamera USB: tiap kamera membuka sesi sendiri di server (/ws/kamera dengan id tetap dan
  // nama), dinilai terpisah, dan tampil sebagai kartu di grid yang digambar langsung dari videonya (tanpa siaran balik dari server).
  // Statusnya juga datang lewat pantau seperti kamera lain, jadi alarm, "Sudah diperiksa", dan Riwayat bekerja sama persis.
  function idAlat(deviceId) {
    let h = 0x811c9dc5;
    for (let i = 0; i < deviceId.length; i++) { h ^= deviceId.charCodeAt(i); h = Math.imul(h, 16777619) >>> 0; }
    return "k" + h.toString(36);
  }

  function lokalDari(kunci) {
    for (const t of tambahan.values()) if (t.kunci === kunci) return t;
    return null;
  }

  function gambarLokal(k, sekarang) {
    const t = k.lokal, v = t.video;
    if (!v.videoWidth || sekarang - (k.gambarT || 0) < 66) return;                 // ±15 gambar per detik di layar
    k.gambarT = sekarang;
    const c = k.kanvas;
    if (c.width !== v.videoWidth || c.height !== v.videoHeight) { c.width = v.videoWidth; c.height = v.videoHeight; }
    const cx = c.getContext("2d");
    cx.drawImage(v, 0, 0, c.width, c.height);
    if (t.d && t.d.orang && t.d.ukuran && tulang.length) lukisOrang(cx, t.d, c.width, c.height, tulang);
    c.hidden = false;
  }

  function jadwalkanTambahan(t, ms) {
    if (t.jadwal) return;
    t.jadwal = setTimeout(() => { t.jadwal = 0; kirimTambahan(t); }, ms);
  }

  function kirimTambahan(t) {
    if (!t.jalan || !t.ws || t.ws.readyState !== WebSocket.OPEN) return;
    if (t.tertunda >= TERTUNDA_MAKS) return;
    const v = t.video;
    if (!v.videoWidth) { jadwalkanTambahan(t, 100); return; }
    const lebar = Math.min(640, v.videoWidth), k = t.kanvas;
    k.width = lebar; k.height = Math.round(v.videoHeight * lebar / v.videoWidth);
    k.getContext("2d").drawImage(v, 0, 0, k.width, k.height);
    t.kirimMulai = performance.now();
    k.toBlob((blob) => { if (blob && t.jalan && t.ws && t.ws.readyState === WebSocket.OPEN) { t.ws.send(blob); t.tertunda++; } }, "image/jpeg", 0.7);
    jadwalkanTambahan(t, FRAME_MS);
  }

  async function tambahKamera(deviceId, nama) {
    if (tambahan.has(deviceId)) return;
    if (!izinRekam()) { kabari("Centang pernyataan persetujuan dulu."); return; }
    let aliran;
    try {
      aliran = await navigator.mediaDevices.getUserMedia({ video: { deviceId: { exact: deviceId }, width: { ideal: 640 }, height: { ideal: 360 } }, audio: false });
    } catch (e) {
      kabari(`${nama} tidak bisa dibuka. Di HP biasanya hanya satu kamera yang bisa menyala; di laptop pastikan kamera tidak dipakai aplikasi lain.`);
      return;
    }
    const video = document.createElement("video");
    video.muted = true; video.playsInline = true; video.srcObject = aliran;
    await video.play().catch(() => {});
    const t = { id: idAlat(deviceId), nama, stream: aliran, video, kanvas: document.createElement("canvas"), ws: null, kunci: "", d: null, jalan: true, kirimMulai: 0, tertunda: 0, jadwal: 0 };
    tambahan.set(deviceId, t);
    const w = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws/kamera");
    t.ws = w;
    w.onopen = () => w.send(JSON.stringify({ token, id: t.id, nama }));
    w.onmessage = (ev) => {
      let d; try { d = JSON.parse(ev.data); } catch (e) { return; }
      if (d.ack !== undefined) return;
      if (d.ok === false && d.error && !t.kunci) { kabari(`${nama}: ${d.error}`); lepasKamera(deviceId); return; }
      if (!t.kunci) {
        t.kunci = d.kunci || ""; if (d.tulang) tulang = d.tulang; aturLaju(d.fps);
        sumber.set(t.kunci, { nama, jenis: "browser", status: null });
        perbaruiTampilan(); renderTambahan(); kirimTambahan(t); return;
      }
      if (d.bar) {
        t.d = d;
        const s2 = sumber.get(t.kunci) || { nama, jenis: "browser", status: null };
        s2.status = d; sumber.set(t.kunci, s2); periksaAlarm(t.kunci, d); perbaruiTampilan();
      }
      t.tertunda = Math.max(0, t.tertunda - 1);
      jadwalkanTambahan(t, Math.max(0, FRAME_MS - (performance.now() - t.kirimMulai)));
    };
    w.onclose = () => { if (t.jalan) { kabari(`${nama}: sambungan ke server terputus.`); lepasKamera(deviceId); } };
    renderTambahan();
  }

  function lepasKamera(deviceId) {
    const t = tambahan.get(deviceId);
    if (!t) return;
    t.jalan = false; tambahan.delete(deviceId);
    if (t.ws) { try { t.ws.close(); } catch (e) { /* sudah tertutup */ } }
    t.stream.getTracks().forEach((x) => x.stop());
    if (t.kunci) { sumber.delete(t.kunci); alarmTerakhir.delete(t.kunci); }
    perbaruiTampilan(); renderTambahan();
  }

  function lepasSemuaTambahan() { for (const id of [...tambahan.keys()]) lepasKamera(id); }

  async function renderTambahan() {
    const ul = $("daftar-tambahan");
    if (!ul) return;
    let alat = [];
    try { alat = (await navigator.mediaDevices.enumerateDevices()).filter((d) => d.kind === "videoinput" && d.deviceId); } catch (e) { /* tak didukung */ }
    ul.textContent = "";
    if (!alat.length) { ul.append(node("li", "Belum ada kamera yang terbaca. Nyalakan kamera utama dulu supaya browser memberi izin.", "rinci")); return; }
    const utama = stream && stream.getVideoTracks()[0] ? stream.getVideoTracks()[0].getSettings().deviceId : null;
    alat.forEach((d, i) => {
      const nama = (d.label || `Kamera ${i + 1}`).slice(0, 40), li = node("li");
      li.append(node("div", nama, "judul"));
      const t = tambahan.get(d.deviceId);
      li.append(node("div", d.deviceId === utama ? "Sedang dipakai sebagai kamera utama" : t ? (t.kunci ? "Menyala sebagai kamera tambahan" : "Menyambung…") : "Belum dipakai", "rinci"));
      if (d.deviceId !== utama) {
        const b = node("button", t ? "Matikan" : "Nyalakan sebagai kamera tambahan"); b.type = "button";
        b.addEventListener("click", () => (t ? lepasKamera(d.deviceId) : tambahKamera(d.deviceId, nama)));
        li.append(b);
      }
      ul.append(li);
    });
  }

  // ------------------------------------------------------------------ kerangka di atas gambar kamera
  function gambarKerangka() {
    const c = $("kerangka"), v = $("video");
    const lebar = c.clientWidth, tinggi = c.clientHeight, dpr = window.devicePixelRatio || 1;
    if (c.width !== Math.round(lebar * dpr) || c.height !== Math.round(tinggi * dpr)) { c.width = Math.round(lebar * dpr); c.height = Math.round(tinggi * dpr); }
    const ctx = c.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0); ctx.clearRect(0, 0, lebar, tinggi);
    const d = kerangkaTerakhir;
    if (!d || !d.orang || !d.ukuran || !v.videoWidth) return;
    lukisOrang(ctx, d, lebar, tinggi, tulang);
  }

  // Kerangka tiap orang (garis, titik, label) pada area lebar x tinggi; gambar sumber berukuran d.ukuran ditaruh di tengah (object-fit: contain).
  // Dipakai webcam (di atas video) dan kartu CCTV (di atas cuplikan).
  function lukisOrang(ctx, d, lebar, tinggi, tulang) {
    const [uw, uh] = d.ukuran, skala = Math.min(lebar / uw, tinggi / uh);
    const ox = (lebar - uw * skala) / 2, oy = (tinggi - uh * skala) / 2;
    for (const o of d.orang) {
      const warna = WARNA[o.warna] || WARNA.gray, tebal = o.warna === "red" ? 4 : (o.warna === "out" ? 1.5 : 3);
      const titik = (i) => [ox + o.kp[i][0] * skala, oy + o.kp[i][1] * skala];
      ctx.strokeStyle = warna; ctx.fillStyle = warna; ctx.lineWidth = tebal; ctx.lineCap = "round";
      for (const [a, b] of tulang) {
        if (o.conf[a] >= 0.5 && o.conf[b] >= 0.5) { const [x1, y1] = titik(a), [x2, y2] = titik(b); ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke(); }
      }
      let atas = null;
      for (let i = 0; i < o.kp.length; i++) {
        if (o.conf[i] < 0.5) continue;
        const [x, y] = titik(i); ctx.beginPath(); ctx.arc(x, y, 4, 0, Math.PI * 2); ctx.fill();
        if (atas === null || y < atas[1]) atas = [x, y];
      }
      if (atas && o.label) {
        ctx.font = "600 16px system-ui, sans-serif"; ctx.lineWidth = 4; ctx.strokeStyle = "#000"; ctx.fillStyle = warna;
        const x = Math.max(4, atas[0] - 20), y = Math.max(20, atas[1] - 12);
        ctx.strokeText(o.label, x, y); ctx.fillText(o.label, x, y);
      }
    }
  }

  // ------------------------------------------------------------------ mikrofon: peringatan kata kasar
  // Bawaannya HIDUP: menyala sendiri bersama kamera (pilihan "mati" diingat). Di iPhone, konteks audio harus dibuat di dalam klik dan suara
  // lebih andal diminta bersama gambar dalam satu izin, jadi keduanya dilakukan di awal mulai().
  const KATA_KEY = "sahabat-kata";
  let wsSuara = null, ctxSuara = null, streamSuara = null, suaraNyala = false, timerKata = null, kataAktif = baca(KATA_KEY) !== "0";
  let hentiSuara = 0, terakhirBersuara = 0, mulaiSuara = 0;
  const SYARAT_DASAR = { channelCount: 1, echoCancellation: false, noiseSuppression: true, autoGainControl: true };
  const syaratAudio = () => { const id = lokal.baca("sahabat-mik", ""); return id ? { ...SYARAT_DASAR, deviceId: { ideal: id } } : SYARAT_DASAR; };

  function labelKata(teks, status) { const b = $("btn-kata"); b.textContent = teks; b.dataset.status = status; }
  labelKata(kataAktif ? "Kata kasar: aktif bersama kamera" : "Kata kasar: MATI", kataAktif ? "memuat" : "mati");

  function buatKonteks(opsi) {
    const AC = window.AudioContext || window.webkitAudioContext;
    try { return new AC(opsi); } catch (e) { return new AC(); }           // peramban yang menolak sampleRate: worklet mengecilkannya sendiri
  }

  function bunyiPendek() {
    try {
      if (!ctxAudio) ctxAudio = buatKonteks();
      if (ctxAudio.state === "suspended") ctxAudio.resume();
      for (let i = 0; i < 2; i++) {
        const o = ctxAudio.createOscillator(), g = ctxAudio.createGain();
        o.type = "sine"; o.frequency.value = i ? 523 : 659; g.gain.value = Math.min(0.12, faktorVolume());
        o.connect(g); g.connect(ctxAudio.destination);
        o.start(ctxAudio.currentTime + i * 0.18); o.stop(ctxAudio.currentTime + i * 0.18 + 0.15);
      }
    } catch (e) { /* tanpa suara: pita kuning tetap tampil */ }
  }

  function tampilKata(teks) {
    const el = $("words-notice"); el.textContent = teks; el.hidden = false;
    bunyiPendek();
    clearTimeout(timerKata); timerKata = setTimeout(() => { el.hidden = true; }, 6000);
  }

  function terimaSuara(ev) {
    let d; try { d = JSON.parse(ev.data); } catch (e) { return; }
    if (d.ok === false && d.error) { galatServer = d.error; perbaruiTampilan(); bongkarSuara(); labelKata("Kata kasar: gagal", "mati"); return; }
    if (d.tipe === "kata") { tampilKata(d.teks); return; }
    if (d.label) labelKata(d.label, d.status || "mati");
  }

  function tampilLevel(rms) {
    const dB = 20 * Math.log10(Math.max(rms, 1e-5));
    $("meter-isi").style.width = Math.round(Math.min(1, Math.max(0, (dB + 60) / 50)) * 100) + "%";
    const sekarang = performance.now();
    if (rms > 0.002) terakhirBersuara = sekarang;
    if (suaraNyala && sekarang - mulaiSuara > 8000 && sekarang - terakhirBersuara > 8000 && !galatServer) {
      galatServer = "Mikrofon tidak menangkap suara. Periksa izin mikrofon, atau mikrofon tidak dibisukan.";
      perbaruiTampilan();
      setTimeout(() => { if (galatServer.startsWith("Mikrofon tidak menangkap")) { galatServer = ""; perbaruiTampilan(); } }, 6000);
    }
  }

  async function sambungSuara(aliranAudio, konteks) {
    bongkarSuara();
    streamSuara = aliranAudio;
    ctxSuara = konteks || buatKonteks({ sampleRate: 16000 });
    try {
      if (ctxSuara.state === "suspended") await ctxSuara.resume();
      await ctxSuara.audioWorklet.addModule("/static/suara-worklet.js");
      const sumberAudio = ctxSuara.createMediaStreamSource(streamSuara);
      const simpul = new AudioWorkletNode(ctxSuara, "pcm16", { processorOptions: { target: 16000 } });
      const bisu = ctxSuara.createGain(); bisu.gain.value = 0;                            // simpul harus tersambung agar diproses, tanpa suara keluar
      sumberAudio.connect(simpul); simpul.connect(bisu); bisu.connect(ctxSuara.destination);
      suaraNyala = true; mulaiSuara = performance.now(); terakhirBersuara = mulaiSuara;
      labelKata("Kata kasar: memuat…", "memuat"); $("meter").hidden = false;
      const s = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws/suara");
      wsSuara = s;
      s.onopen = () => s.send(JSON.stringify({ token }));
      s.onmessage = terimaSuara;
      s.onclose = () => { if (wsSuara === s) { bongkarSuara(); if (kataAktif) labelKata("Kata kasar: terputus", "mati"); } };
      simpul.port.onmessage = (ev) => {
        tampilLevel(ev.data.rms);
        if (wsSuara && wsSuara.readyState === WebSocket.OPEN && wsSuara.bufferedAmount < 262144) wsSuara.send(ev.data.pcm);
      };
    } catch (e) {
      galatServer = "Peramban ini belum mendukung penangkapan suara. Coba Chrome, Edge, atau Safari terbaru.";
      bongkarSuara(); labelKata("Kata kasar: tidak didukung", "mati"); perbaruiTampilan();
    }
  }

  function bongkarSuara() {
    suaraNyala = false;
    const s = wsSuara; wsSuara = null;
    if (s) { try { s.close(); } catch (e) { /* sudah tertutup */ } }
    if (streamSuara) { streamSuara.getTracks().forEach((t) => t.stop()); streamSuara = null; }
    if (ctxSuara) { ctxSuara.close().catch(() => {}); ctxSuara = null; }
    $("words-notice").hidden = true; $("meter").hidden = true;
  }

  // Tombol: menyalakan/mematikan dan MENGINGAT pilihannya. Dipanggil dari klik, jadi konteks audio dibuat dulu sebelum menunggu izin.
  async function gantiKata() {
    if (kataAktif) { kataAktif = false; simpan(KATA_KEY, "0"); bongkarSuara(); labelKata("Kata kasar: MATI", "mati"); return; }
    if (!izinRekam()) { galatServer = "Centang pernyataan persetujuan dulu (termasuk suara)."; perbaruiTampilan(); return; }
    kataAktif = true; simpan(KATA_KEY, "1");
    const konteks = buatKonteks({ sampleRate: 16000 });
    labelKata("Kata kasar: meminta izin…", "memuat");
    try {
      const adaAudio = stream && stream.getAudioTracks().length;
      const aliran = adaAudio ? new MediaStream(stream.getAudioTracks().map((t) => t.clone()))
                              : await navigator.mediaDevices.getUserMedia({ audio: syaratAudio(), video: false });
      await sambungSuara(aliran, konteks);
    } catch (e) {
      galatServer = "Mikrofon tidak bisa dibuka. Pastikan izin mikrofon diberikan dan tidak dipakai aplikasi lain.";
      kataAktif = false; simpan(KATA_KEY, "0"); konteks.close().catch(() => {}); labelKata("Kata kasar: izin ditolak", "mati"); perbaruiTampilan();
    }
  }

  // ------------------------------------------------------------------ dialog
  function buka(id) { const d = $(id); if (!d.open) d.showModal(); }

  // Perangkat: kamera, mikrofon, volume di perangkat ini. Kamera: CCTV sekolah lewat Penyambung. Dua panel terpisah seperti di aplikasi lokal.
  async function bukaPerangkat() {
    await daftarWebcam(); await daftarMikrofon(); buka("dlg-perangkat"); renderTambahan();
  }

  async function bukaKamera() {
    $("pesan-pairing").textContent = "";
    buka("dlg-kamera"); muatPerangkat();
    document.dispatchEvent(new CustomEvent("sahabat-kamera-dibuka", { detail: { admin, token } }));     // kamera-cctv.js mengisi bagian Atur kamera CCTV
  }

  async function muatPerangkat() {
    const r = await api("/api/perangkat"); const ul = $("daftar-perangkat"); ul.textContent = "";
    if (r.status !== 200) return;
    for (const p of r.data.perangkat.filter((x) => x.nama !== "Browser")) {
      const li = node("li"); li.dataset.jenis = "";
      li.append(node("div", p.nama + (p.dicabut ? " (dicabut)" : ""), "judul"));
      li.append(node("div", p.terakhir ? "Terakhir terlihat: " + new Date(p.terakhir * 1000).toLocaleString("id-ID") : "Belum pernah tersambung", "rinci"));
      if (admin && !p.dicabut) {
        const b = node("button", "Cabut akses"); b.type = "button";
        b.addEventListener("click", async () => { await api(`/api/perangkat/${p.id}/cabut`, {}); muatPerangkat(); });
        li.append(b);
      }
      ul.append(li);
    }
  }

  async function hubungkanPenghubung() {
    const kode = $("kode-pairing").value.trim();
    if (!kode) { $("pesan-pairing").textContent = "Isi kode dari layar Penyambung."; return; }
    const r = await api("/api/pairing/klaim", { kode });
    $("pesan-pairing").textContent = r.status === 200 ? `Tersambung: ${r.data.perangkat || "Penyambung"}. Penyambung akan mulai mengirim gambar.` : (r.data.error || "Gagal menyambungkan.");
    if (r.status === 200) { $("kode-pairing").value = ""; muatPerangkat(); }
  }

  // Riwayat memakai history.js dan inspeksi.js lokal. Skrip itu menunggu dua peristiwa dari halaman: jumlah kejadian (untuk lencana dan
  // tombolnya) dan daftar kamera (untuk saringan). Keduanya dihitung dari /api/riwayat.
  window.SahabatLokasiKlip = "di server";
  let timerAi = null, timerRiwayat = null;
  async function muatRingkasRiwayat() {
    const r = await api("/api/riwayat");
    if (r.status !== 200 || !r.data.ok) return;
    const k = r.data.kejadian || [];
    document.dispatchEvent(new CustomEvent("sahabat-riwayat", { detail: { seq: k.length, klip: !!r.data.simpan_klip } }));
    const unik = new Map();
    k.forEach((it) => { if (it.kamera) unik.set(it.kamera, it.kamera_nama || it.kamera); });
    document.dispatchEvent(new CustomEvent("sahabat-cctv", { detail: { cctv: { kamera: [...unik].map(([id, nama]) => ({ id, nama })) }, enlarged: null } }));
  }

  // Zona waktu sekolah: daftar zona umum (nama IANA); zona lain yang sudah tersimpan tetap muncul.
  const ZONA_UMUM = ["Asia/Jakarta", "Asia/Pontianak", "Asia/Makassar", "Asia/Jayapura", "Asia/Bangkok", "Asia/Shanghai", "Asia/Hong_Kong", "Asia/Taipei",
    "Asia/Singapore", "Asia/Kuala_Lumpur", "Asia/Manila", "Asia/Ho_Chi_Minh", "Asia/Tokyo", "Asia/Seoul", "Asia/Kolkata", "Asia/Dubai",
    "Europe/London", "Europe/Paris", "Europe/Berlin", "America/New_York", "America/Chicago", "America/Los_Angeles", "Australia/Sydney", "Pacific/Auckland", "UTC"];
  function isiZona(pilih) {
    const s = $("atur-zona"); s.textContent = "";
    const daftar = ZONA_UMUM.includes(pilih) || !pilih ? ZONA_UMUM : [pilih, ...ZONA_UMUM];
    for (const z of daftar) s.append(new Option(z.replace(/_/g, " "), z));
    s.value = pilih || "Asia/Jakarta";
  }
  async function simpanRegional() {
    const r = await api("/api/sekolah/regional", { bahasa: $("atur-bahasa").value, zona_waktu: $("atur-zona").value });
    $("atur-regional-pesan").textContent = r.status === 200 ? "Bahasa dan zona waktu disimpan. Berlaku untuk pesan WhatsApp dan sesi kamera berikutnya." : (r.data.error || "Gagal menyimpan.");
  }

  async function bukaAtur() {
    const r = await api("/api/sekolah");
    if (r.status === 200) { $("atur-klip").checked = !!r.data.unggah_klip; $("atur-suara").checked = !!r.data.rekam_suara; $("atur-alarm").checked = !!r.data.alarm_otomatis; $("atur-hari").value = r.data.retensi_hari;
      $("ai-aktif").checked = !!r.data.ai_aktif; $("ai-ortu").checked = false; $("ai-aktif").disabled = !r.data.ai_tersedia;
      isiZona(r.data.zona_waktu); $("atur-bahasa").value = r.data.bahasa || "id"; $("atur-regional-pesan").textContent = "";
      $("ai-pesan").textContent = r.data.ai_tersedia ? "" : "Kunci layanan pemeriksa belum dipasang di server, jadi fitur ini belum bisa dinyalakan."; }
    $("atur-pesan").textContent = ""; $("wa-pesan").textContent = "";
    const w = await api("/api/sekolah/wa");
    if (w.status === 200) {
      $("wa-aktif").checked = !!w.data.aktif; $("wa-nomor").value = (w.data.nomor || []).map((n) => "0" + n.slice(2)).join("\n");
      if (!w.data.tersedia) $("wa-pesan").textContent = "Token Fonnte belum dipasang di server, jadi pesan belum bisa terkirim.";
    }
    buka("dlg-atur");
  }

  async function simpanAi() {
    const r = await api("/api/sekolah/ai", { aktif: $("ai-aktif").checked, setuju_orang_tua: $("ai-ortu").checked });
    $("ai-pesan").textContent = r.status === 200 ? (r.data.ai_aktif ? "Pemeriksa aktif." : "Pemeriksa dimatikan.") : (r.data.error || "Gagal menyimpan.");
    if (r.status === 200) { $("ai-ortu").checked = false; $("ai-aktif").checked = !!r.data.ai_aktif; if (!$("atur-klip").checked && r.data.ai_aktif) $("atur-klip").checked = true; }
    else if ($("ai-aktif").checked) $("ai-aktif").checked = false;
    perbaruiAi();
  }

  function daftarNomor() { return $("wa-nomor").value.split(/[\n,;]+/).map((s) => s.trim()).filter(Boolean); }

  async function simpanWa() {
    const r = await api("/api/sekolah/wa", { nomor: daftarNomor(), aktif: $("wa-aktif").checked });
    $("wa-pesan").textContent = r.status === 200 ? "Tersimpan." : (r.data.error || "Gagal menyimpan.");
    if (r.status === 200) $("wa-nomor").value = r.data.nomor.map((n) => "0" + n.slice(2)).join("\n");
  }

  async function tesWa() {
    $("wa-pesan").textContent = "Menyimpan dan mengirim tes…";
    const s = await api("/api/sekolah/wa", { nomor: daftarNomor(), aktif: $("wa-aktif").checked });
    if (s.status !== 200) { $("wa-pesan").textContent = s.data.error || "Gagal menyimpan."; return; }
    const r = await api("/api/sekolah/wa/tes", {}, "POST");
    $("wa-pesan").textContent = r.status !== 200 ? (r.data.error || "Gagal mengirim tes.")
      : r.data.terkirim ? "Pesan tes terkirim. Periksa WhatsApp Anda." : "Belum terkirim: " + (r.data.keterangan || "alasan tidak diketahui");
  }

  // Mencentang Simpan klip = persetujuan orang tua untuk wajah terlihat, suara kata kasar, dan pemeriksa: pilihan bawaannya ikut berubah
  // (admin masih bisa mengubahnya sebelum menyimpan).
  $("atur-klip").addEventListener("change", () => {
    $("atur-suara").checked = $("atur-klip").checked;
  });

  async function simpanAtur() {
    const setuju = $("atur-ortu").checked, suara = $("atur-suara").checked;
    const r = await api("/api/sekolah/pengaturan", { unggah_klip: $("atur-klip").checked,
      retensi_hari: parseInt($("atur-hari").value, 10), setuju_orang_tua: setuju });
    let pesan = r.status === 200 ? "Tersimpan." : (r.data.error || "Gagal menyimpan.");
    if (r.status === 200) {
      const al = await api("/api/sekolah/alarm", { otomatis: $("atur-alarm").checked });
      if (al.status !== 200) pesan = al.data.error || "Pilihan alarm belum tersimpan.";
      let akhir = r.data;
      if (suara !== !!r.data.rekam_suara) {                  // pilihan suara berbeda dari hasil otomatis: kirim sendiri
        const u = await api("/api/sekolah/suara", { aktif: suara, setuju_orang_tua: setuju });
        if (u.status === 200) akhir = u.data; else pesan = u.data.error || "Suara belum tersimpan.";
      }
      $("atur-ortu").checked = false; $("ai-aktif").checked = !!akhir.ai_aktif; $("atur-suara").checked = !!akhir.rekam_suara; perbaruiAi();
    }
    $("atur-pesan").textContent = pesan;
  }

  function tutupDialog(ev) { const id = ev.currentTarget.dataset.tutup; $(id).close(); }

  // ------------------------------------------------------------------ tampilan dan suara perangkat ini
  async function daftarMikrofon() {
    const pilih = $("pilih-mik"); pilih.textContent = "";
    let mik = [];
    try { mik = (await navigator.mediaDevices.enumerateDevices()).filter((d) => d.kind === "audioinput"); } catch (e) { /* tak didukung */ }
    const tersimpan = lokal.baca("sahabat-mik", "");
    const o0 = node("option", "Mikrofon bawaan"); o0.value = ""; pilih.append(o0);
    mik.forEach((d, i) => { if (!d.deviceId || d.deviceId === "default") return; const o = node("option", d.label || `Mikrofon ${i + 1}`); o.value = d.deviceId; if (d.deviceId === tersimpan) o.selected = true; pilih.append(o); });
  }

  function pasangOpsiPerangkat() {
    const aturBalik = (nilai) => {
      balik = !!nilai; lokal.simpan("sahabat-balik", balik ? "1" : "0"); $("video").dataset.balik = balik ? "1" : "0";
      $("opsi-balik").checked = balik; $("btn-balik").textContent = "Balik kiri-kanan: " + (balik ? "hidup" : "mati");
    };
    aturBalik(balik);
    $("btn-balik").addEventListener("click", () => aturBalik(!balik));
    $("opsi-balik").checked = balik; $("opsi-volume").value = String(volume); $("volume-nilai").textContent = volume + "%";
    $("opsi-balik").addEventListener("change", (e) => aturBalik(e.currentTarget.checked));
    $("opsi-volume").addEventListener("input", (e) => { volume = parseInt(e.currentTarget.value, 10) || 0; $("volume-nilai").textContent = volume + "%"; lokal.simpan("sahabat-volume", String(volume)); });
    $("tes-bunyi").addEventListener("click", () => { const s = senyap; senyap = false; bunyi(); senyap = s; });
    $("pilih-mik").addEventListener("change", (e) => lokal.simpan("sahabat-mik", e.currentTarget.value));
    $("video").dataset.balik = balik ? "1" : "0";
    $("senyap").addEventListener("click", () => { senyap = !senyap; perbaruiTampilan(); });
    $("ack-semua").addEventListener("click", () => {
      if (!wsPantau || wsPantau.readyState !== WebSocket.OPEN) return;
      for (const [kunci, s] of sumber) if (s.status && (s.status.bar === "jatuh" || s.status.bar === "kekerasan")) wsPantau.send(JSON.stringify({ aksi: "ack", kunci }));
    });
  }
  pasangOpsiPerangkat();

  // ------------------------------------------------------------------ pasang
  $("form-masuk").addEventListener("submit", masuk);
  $("btn-keluar").addEventListener("click", () => keluar(true));
  $("sambutan-mulai").addEventListener("click", () => layar("utama"));
  $("sambutan-keluar").addEventListener("click", () => keluar());
  $("mulai").addEventListener("click", () => mulai($("pilih-webcam").value || undefined));
  $("pakai-webcam").addEventListener("click", () => { $("dlg-perangkat").close(); mulai($("pilih-webcam").value || undefined); });
  $("pilih-sumber").addEventListener("click", bukaPerangkat);
  $("btn-perangkat").addEventListener("click", bukaPerangkat);
  $("pilih-cctv").addEventListener("click", bukaKamera);
  $("perangkat-cari-ulang").addEventListener("click", async () => { await daftarWebcam(); await daftarMikrofon(); renderTambahan(); });
  $("btn-kamera").addEventListener("click", bukaKamera);
  $("btn-henti").addEventListener("click", hentikan);
  $("btn-atur").addEventListener("click", bukaAtur);
  $("grid-kembali").addEventListener("click", () => setFokus(""));
  $("btn-zona").addEventListener("click", () => {
    document.dispatchEvent(new CustomEvent("sahabat-zona-dibuka", { detail: { token, kamera: [...sumber.entries()].map(([kunci, s]) => ({ kunci, nama: s.nama })) } }));
    buka("dlg-zona");
  });
  $("ai-chip").addEventListener("click", () => $("ai").click());          // ai.js lokal memasang pembukaan dialog pada tombol #ai
  $("atur-simpan").addEventListener("click", simpanAtur);
  $("ai-simpan").addEventListener("click", simpanAi);
  $("atur-regional-simpan").addEventListener("click", simpanRegional);
  // Paket Penyambung (Windows, Mac, Linux): ekstrak lalu buka "Mulai Penyambung". Tombol komputer yang sedang dipakai ditonjolkan.
  const sistemIni = /Mac/i.test(navigator.platform) ? "mac" : (/Linux|X11/i.test(navigator.platform) && !/Android/i.test(navigator.userAgent) ? "linux" : "windows");
  document.querySelectorAll("[data-unduh-os]").forEach((b) => { b.classList.toggle("utama", b.dataset.unduhOs === sistemIni); b.addEventListener("click", () => unduhPenyambung(b)); });
  async function unduhPenyambung(tombol) {
    const pesan = $("unduh-penyambung-pesan"), sistem = tombol.dataset.unduhOs;
    tombol.disabled = true; pesan.textContent = "Menyiapkan berkas…";
    try {
      const r = await fetch("/api/penyambung.zip?sistem=" + sistem, { headers: { Authorization: "Bearer " + token } });
      if (!r.ok) { let d = {}; try { d = await r.json(); } catch (e) { /* kosong */ } pesan.textContent = d.error || "Gagal mengunduh."; return; }
      const u = URL.createObjectURL(await r.blob());
      const a = document.createElement("a"); a.href = u; a.download = "Penyambung-Sahabat-Sekolah" + (sistem === "windows" ? "" : "-" + sistem[0].toUpperCase() + sistem.slice(1)) + ".zip"; document.body.append(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(u), 3000);
      pesan.textContent = sistem === "mac" ? "Selesai diunduh. Ekstrak berkasnya, lalu klik kanan Mulai Penyambung dan pilih Open." :
        "Selesai diunduh. Ekstrak berkasnya, lalu buka Mulai Penyambung.";
    } finally { tombol.disabled = false; }
  }
  $("wa-simpan").addEventListener("click", simpanWa);
  $("wa-tes").addEventListener("click", tesWa);
  $("btn-pairing").addEventListener("click", hubungkanPenghubung);
  $("setuju-rekam").addEventListener("change", (e) => sinkronIzin(e.currentTarget));
  $("setuju-rekam-2").addEventListener("change", (e) => sinkronIzin(e.currentTarget));
  $("ack").addEventListener("click", () => {
    const kunci = $("ack").dataset.kunci;
    if (kunci && wsPantau && wsPantau.readyState === WebSocket.OPEN) wsPantau.send(JSON.stringify({ aksi: "ack", kunci }));
  });
  document.querySelectorAll("[data-tutup]").forEach((b) => b.addEventListener("click", tutupDialog));
  window.addEventListener("resize", gambarKerangka);
  window.addEventListener("pagehide", () => { hentikan(); bongkarSuara(); });
  $("btn-kata").addEventListener("click", gantiKata);
  window.addEventListener("pointerdown", () => {              // iPhone menidurkan konteks audio: bangunkan saat layar disentuh
    if (ctxAudio && ctxAudio.state === "suspended") ctxAudio.resume();
    if (ctxSuara && ctxSuara.state === "suspended") ctxSuara.resume();
  }, { passive: true });
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") document.querySelectorAll("dialog[open]").forEach((d) => d.close());
    // M = Kata kasar hidup/mati dan C = balik kiri-kanan, sama seperti aplikasi lokal (tidak saat mengetik atau ada dialog terbuka)
    if ((ev.code === "KeyM" || ev.code === "KeyC") && !ev.repeat && !ev.metaKey && !ev.ctrlKey && !ev.altKey && !document.querySelector("dialog[open]") && document.body.dataset.layar === "utama") {
      const tag = ev.target && ev.target.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      $(ev.code === "KeyM" ? "btn-kata" : "btn-balik").click();
    }
    // Spasi = "Sudah diperiksa" saat ada alarm (tidak saat mengetik, memilih, atau ada dialog terbuka)
    if (ev.code === "Space" && !ev.repeat && !$("ack").hidden && !document.querySelector("dialog[open]")) {
      const tag = ev.target && ev.target.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || tag === "BUTTON") return;
      ev.preventDefault(); $("ack").click();
    }
  });

  token = baca(TOKEN_KEY);
  if (token) bukaUtama(); else layar("masuk");
})();

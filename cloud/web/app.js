// Halaman kamera SAHABAT (cloud): masuk, buka kamera, kirim frame ke server, tampilkan status dan bunyikan alarm.
// Semua teks dari server hanya lewat textContent. Token sesi hanya di sessionStorage (hilang saat tab ditutup).
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const TOKEN_KEY = "sahabat-token";
  const FRAME_MS = 100;            // sasaran 10 frame per detik; frame berikutnya dikirim setelah jawaban datang
  let token = null, ws = null, stream = null, jalan = false, siap = false, alarmTerakhir = null, ctxAudio = null, kunciLayar = null;
  let kirimMulai = 0, galatServer = "";

  const simpanToken = (t) => { try { t ? sessionStorage.setItem(TOKEN_KEY, t) : sessionStorage.removeItem(TOKEN_KEY); } catch (e) { /* diabaikan */ } };
  const bacaToken = () => { try { return sessionStorage.getItem(TOKEN_KEY); } catch (e) { return null; } };

  async function api(url, body, method) {
    const opsi = { method: method || (body ? "POST" : "GET"), headers: { "Content-Type": "application/json" } };
    if (token) opsi.headers.Authorization = "Bearer " + token;
    if (body) opsi.body = JSON.stringify(body);
    const r = await fetch(url, opsi);
    let data = {};
    try { data = await r.json(); } catch (e) { /* kosong */ }
    return { status: r.status, data };
  }

  function tampilUtama(tampil) {
    $("masuk").hidden = tampil;
    $("utama").hidden = !tampil;
  }

  async function muatSekolah() {
    const saya = await api("/api/saya");
    if (saya.status !== 200) { keluar(); return; }
    const sek = await api("/api/sekolah");
    $("sekolah").textContent = `${saya.data.sekolah} · ${saya.data.email} (${saya.data.peran})`;
    $("pengaturan").hidden = saya.data.peran !== "admin";
    if (sek.status === 200) {
      $("atur-klip").checked = !!sek.data.unggah_klip;
      $("atur-samar").checked = !!sek.data.samarkan_klip;
      $("atur-hari").value = sek.data.retensi_hari;
    }
    tampilUtama(true);
  }

  async function masuk(ev) {
    ev.preventDefault();
    $("pesan-masuk").textContent = "Memeriksa…";
    const r = await api("/api/masuk", { email: $("email").value, sandi: $("sandi").value });
    if (r.status === 200 && r.data.token) {
      token = r.data.token; simpanToken(token); $("sandi").value = "";
      $("pesan-masuk").textContent = "";
      await muatSekolah();
    } else {
      $("pesan-masuk").textContent = r.data.error || "Gagal masuk.";
    }
  }

  function keluar() {
    hentikan();
    if (token) api("/api/keluar", {}).catch(() => {});
    token = null; simpanToken(null); tampilUtama(false);
  }

  function bunyi() {
    try {
      if (!ctxAudio) ctxAudio = new (window.AudioContext || window.webkitAudioContext)();
      for (let i = 0; i < 3; i++) {
        const o = ctxAudio.createOscillator(), g = ctxAudio.createGain();
        o.type = "square"; o.frequency.value = i % 2 ? 660 : 880; g.gain.value = 0.15;
        o.connect(g); g.connect(ctxAudio.destination);
        o.start(ctxAudio.currentTime + i * 0.35); o.stop(ctxAudio.currentTime + i * 0.35 + 0.3);
      }
    } catch (e) { /* tanpa suara: tampilan tetap berubah */ }
  }

  function tampilStatus(d) {
    document.body.dataset.bar = d.bar;
    $("bar-text").textContent = d.text;
    $("info").textContent = `${d.people} orang terlihat · ${d.fps} penilaian per detik` + (d.slow_text ? " · " + d.slow_text : "");
    $("ack").hidden = !(d.bar === "jatuh" || d.bar === "kekerasan");
    if (alarmTerakhir !== null && d.alarm_seq > alarmTerakhir) bunyi();
    alarmTerakhir = d.alarm_seq;
  }

  function kirimFrame() {
    if (!jalan || !ws || ws.readyState !== WebSocket.OPEN) return;
    const v = $("video"), k = $("kanvas");
    if (!v.videoWidth) { setTimeout(kirimFrame, 100); return; }
    const lebar = Math.min(640, v.videoWidth);
    k.width = lebar; k.height = Math.round(v.videoHeight * lebar / v.videoWidth);
    k.getContext("2d").drawImage(v, 0, 0, k.width, k.height);
    kirimMulai = performance.now();
    k.toBlob((blob) => { if (blob && jalan && ws && ws.readyState === WebSocket.OPEN) ws.send(blob); }, "image/jpeg", 0.7);
  }

  function terimaPesan(ev) {
    let d;
    try { d = JSON.parse(ev.data); } catch (e) { return; }
    if (d.ack !== undefined) return;
    if (d.ok === false && d.error) { galatServer = d.error; $("info").textContent = d.error; if (!siap) hentikan(); return; }
    if (!siap) {
      siap = true;
      $("info").textContent = d.klip ? "Terhubung. Klip kejadian disimpan" + (d.samarkan ? " (kepala dipikselkan)." : ".") : "Terhubung. Klip tidak disimpan.";
      kirimFrame();
      return;
    }
    if (d.bar) tampilStatus(d);
    setTimeout(kirimFrame, Math.max(0, FRAME_MS - (performance.now() - kirimMulai)));
  }

  async function mulai() {
    $("info").textContent = "Meminta izin kamera…";
    try {
      stream = await navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 640 }, height: { ideal: 360 } }, audio: false });
    } catch (e) {
      $("info").textContent = "Kamera tidak bisa dibuka. Pastikan izin kamera diberikan dan tidak dipakai aplikasi lain.";
      return;
    }
    const v = $("video"); v.srcObject = stream; await v.play().catch(() => {});
    try { if (navigator.wakeLock) kunciLayar = await navigator.wakeLock.request("screen"); } catch (e) { /* tidak wajib */ }
    jalan = true; siap = false; alarmTerakhir = null; galatServer = "";
    $("mulai").hidden = true; $("henti").hidden = false; $("setuju-rekam").disabled = true;
    ws = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws/kamera");
    ws.onopen = () => ws.send(JSON.stringify({ token }));
    ws.onmessage = terimaPesan;
    ws.onclose = () => { if (jalan) { $("info").textContent = galatServer || "Sambungan ke server terputus."; hentikan(); } };
    ctxAudio = ctxAudio || new (window.AudioContext || window.webkitAudioContext)();   // dibuat dari klik pengguna
  }

  function hentikan() {
    jalan = false; siap = false;
    if (ws) { try { ws.close(); } catch (e) { /* sudah tertutup */ } ws = null; }
    if (stream) { stream.getTracks().forEach((t) => t.stop()); stream = null; }
    if (kunciLayar) { kunciLayar.release().catch(() => {}); kunciLayar = null; }
    $("mulai").hidden = false; $("henti").hidden = true; $("ack").hidden = true; $("setuju-rekam").disabled = false;
    document.body.dataset.bar = "kamera_terputus"; $("bar-text").textContent = "Kamera belum dinyalakan";
  }

  async function simpanPengaturan() {
    const r = await api("/api/sekolah/pengaturan", {
      unggah_klip: $("atur-klip").checked, samarkan_klip: $("atur-samar").checked,
      retensi_hari: parseInt($("atur-hari").value, 10), setuju_orang_tua: $("atur-ortu").checked });
    $("atur-pesan").textContent = r.status === 200 ? "Tersimpan. Berlaku untuk sesi kamera berikutnya." : (r.data.error || "Gagal menyimpan.");
    if (r.status === 200) $("atur-ortu").checked = false;
  }

  $("form-masuk").addEventListener("submit", masuk);
  $("keluar").addEventListener("click", keluar);
  $("mulai").addEventListener("click", mulai);
  $("henti").addEventListener("click", hentikan);
  $("ack").addEventListener("click", () => { if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ aksi: "ack" })); });
  $("atur-simpan").addEventListener("click", simpanPengaturan);
  $("setuju-rekam").addEventListener("change", () => { $("mulai").disabled = !$("setuju-rekam").checked; });
  window.addEventListener("pagehide", hentikan);

  token = bacaToken();
  if (token) muatSekolah();
})();

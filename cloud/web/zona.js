// Zona pantau dan posisi kamera per kamera (padanan tombol Zona dan "Posisi kamera" di aplikasi lokal). Gambar acuan = satu gambar
// terakhir dari kamera yang menyala (/api/kamera/gambar), bukan siaran video. Titik disimpan ternormalisasi 0..1 terhadap gambar.
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const NS = "http://www.w3.org/2000/svg";
  const MAKS_TITIK = 24;
  let token = null, titik = [], urlGambar = null;

  function node(tag, teks) { const e = document.createElement(tag); if (teks !== undefined) e.textContent = teks; return e; }
  function el(nama, atribut) { const n = document.createElementNS(NS, nama); for (const [k, v] of Object.entries(atribut)) n.setAttribute(k, v); return n; }

  async function api(url, body) {
    const opsi = { method: body ? "POST" : "GET", headers: { "Content-Type": "application/json", Authorization: "Bearer " + token } };
    if (body) opsi.body = JSON.stringify(body);
    try { const r = await fetch(url, opsi); return { status: r.status, r }; } catch (e) { return { status: 0, r: null }; }
  }
  async function json(url, body) {
    const h = await api(url, body); let data = {};
    try { data = h.r ? await h.r.json() : {}; } catch (e) { /* kosong */ }
    return { status: h.status, data };
  }

  const kunci = () => $("zona-kamera").value;
  const pesan = (t) => { $("zona-pesan").textContent = t || ""; };

  function gambar() {
    const svg = $("zona-svg"); svg.textContent = "";
    svg.setAttribute("viewBox", "0 0 1000 1000"); svg.setAttribute("preserveAspectRatio", "none");
    const px = titik.map(([x, y]) => [x * 1000, y * 1000]);
    if (px.length >= 3) {
      svg.append(el("path", { d: `M0,0H1000V1000H0Z M${px.map((p) => p.join(",")).join("L")}Z`, "fill-rule": "evenodd", class: "zona-gelap" }));
    }
    if (px.length >= 2) svg.append(el(px.length >= 3 ? "polygon" : "polyline", { points: px.map((p) => p.join(",")).join(" "), class: "zona-garis" }));
    px.forEach(([x, y], i) => svg.append(el("circle", { cx: x, cy: y, r: i === 0 ? 14 : 11, class: i === 0 ? "zona-titik awal" : "zona-titik" })));
    $("zona-hitung").textContent = titik.length < 3 ? `${titik.length} titik (butuh minimal 3)` : `${titik.length} titik`;
    $("zona-simpan").disabled = titik.length < 3; $("zona-undo").disabled = !titik.length;
  }

  async function muatKamera() {
    pesan(""); titik = [];
    const k = kunci(); if (!k) return;
    const [a, g] = await Promise.all([json("/api/kamera/pengaturan?kunci=" + encodeURIComponent(k)), api("/api/kamera/gambar?kunci=" + encodeURIComponent(k))]);
    if (a.status !== 200) { pesan(a.data.error || "Pengaturan kamera belum bisa dimuat."); return; }
    titik = (a.data.zona || []).map((p) => p.slice());
    const pos = $("zona-posisi"); pos.textContent = "";
    for (const p of a.data.pilihan_posisi) { const o = node("option", p.label); o.value = p.id; pos.append(o); }
    pos.value = a.data.posisi;
    tampilSensor(a.data);
    const img = $("zona-gambar");
    if (urlGambar) { URL.revokeObjectURL(urlGambar); urlGambar = null; }
    if (g.status === 200) { urlGambar = URL.createObjectURL(await g.r.blob()); img.src = urlGambar; img.hidden = false; }
    else { img.removeAttribute("src"); img.hidden = true; pesan("Belum ada gambar dari kamera ini. Tunggu beberapa detik lalu pilih kamera lagi."); }
    gambar();
  }

  async function simpanZona(nilai) {
    pesan("Menyimpan…");
    const r = await json("/api/kamera/pengaturan", { kunci: kunci(), titik: nilai });
    if (r.status !== 200) { pesan(r.data.error || "Zona belum tersimpan."); return; }
    titik = (r.data.zona || []).map((p) => p.slice()); gambar();
    pesan(r.data.zona ? "Zona tersimpan dan langsung berlaku." : "Zona dihapus: seluruh gambar dinilai.");
  }

  const TINGKAT = { tenang: "tenang", ada_gerak: "ada gerak", belum_kalibrasi: "belum dikalibrasi", tanpa_data: "tanpa data" };

  function tampilSensor(d) {
    const kotak = $("zona-sensor"); kotak.textContent = "";
    const pilihan = d.pilihan_sensor || [], terkait = new Set(d.sensor || []);
    if (!pilihan.length) kotak.append(node("p", "Belum ada sensor WiFi yang tersambung ke akun ini."));
    for (const s of pilihan) {
      const label = node("label"), cek = node("input");
      cek.type = "checkbox"; cek.value = s.kunci; cek.checked = terkait.has(s.kunci); cek.className = "zona-sensor-pilih";
      label.append(cek, " " + s.nama + (s.aktif ? ` (${TINGKAT[s.tingkat] || s.tingkat || "?"})` : ""));
      kotak.append(label);
    }
    $("zona-hemat").checked = !!d.hemat;
    aturHemat();
  }

  function aturHemat() {
    const ada = [...document.querySelectorAll(".zona-sensor-pilih")].some((c) => c.checked);
    $("zona-hemat").disabled = !ada;
    if (!ada) $("zona-hemat").checked = false;
  }

  async function simpanSensor() {
    pesan("Menyimpan…");
    const sensor = [...document.querySelectorAll(".zona-sensor-pilih")].filter((c) => c.checked).map((c) => c.value);
    const r = await json("/api/kamera/pengaturan", { kunci: kunci(), sensor, hemat: $("zona-hemat").checked });
    if (r.status !== 200) { pesan(r.data.error || "Sensor belum tersimpan."); return; }
    tampilSensor(r.data);
    pesan(sensor.length ? "Sensor terkait tersimpan dan langsung berlaku." : "Kamera ini tidak lagi dikaitkan dengan sensor.");
  }

  async function simpanPosisi() {
    pesan("Menyimpan…");
    const r = await json("/api/kamera/pengaturan", { kunci: kunci(), posisi: $("zona-posisi").value });
    pesan(r.status === 200 ? "Posisi kamera tersimpan dan langsung berlaku." : (r.data.error || "Posisi belum tersimpan."));
  }

  document.addEventListener("sahabat-zona-dibuka", (ev) => {
    const d = ev.detail || {}; token = d.token;
    const pilih = $("zona-kamera"); pilih.textContent = "";
    for (const k of d.kamera || []) { const o = node("option", k.nama); o.value = k.kunci; pilih.append(o); }
    muatKamera();
  });
  $("zona-kamera").addEventListener("change", muatKamera);
  $("zona-svg").addEventListener("click", (ev) => {
    if (titik.length >= MAKS_TITIK) { pesan(`Paling banyak ${MAKS_TITIK} titik.`); return; }
    const r = $("zona-svg").getBoundingClientRect();
    const x = Math.min(1, Math.max(0, (ev.clientX - r.left) / r.width)), y = Math.min(1, Math.max(0, (ev.clientY - r.top) / r.height));
    titik.push([Math.round(x * 10000) / 10000, Math.round(y * 10000) / 10000]); pesan(""); gambar();
  });
  $("zona-undo").addEventListener("click", () => { titik.pop(); gambar(); });
  $("zona-seluruh").addEventListener("click", () => simpanZona(null));
  $("zona-simpan").addEventListener("click", () => simpanZona(titik));
  $("zona-simpan-posisi").addEventListener("click", simpanPosisi);
  $("zona-simpan-sensor").addEventListener("click", simpanSensor);
  $("zona-sensor").addEventListener("change", aturHemat);
  $("dlg-zona").addEventListener("close", () => { if (urlGambar) { URL.revokeObjectURL(urlGambar); urlGambar = null; } });
})();

// Multi-bahasa: Indonesia (bawaan), Inggris, Mandarin (中文), dan Thai (ไทย).
// Cara kerja: teks sumber di halaman dan skrip tetap bahasa Indonesia. Bahasa lain memakai kamus {teks Indonesia: terjemahan} dari
// /static/i18n/<bahasa>.js, ditambah pola (regex) untuk kalimat bernomor. Teks yang tidak ada di kamus tampil apa adanya (Indonesia), jadi
// tidak pernah ada tulisan kosong atau rusak. Teks yang ditambahkan skrip kemudian (termasuk pesan galat dari server) ikut diterjemahkan lewat
// MutationObserver. Pilihan bahasa diingat di perangkat ini. Semua teks lewat textContent; tidak ada HTML dari kamus.
(() => {
  "use strict";
  const KUNCI = "sahabat_bahasa";
  const DAFTAR = [["id", "Bahasa Indonesia", "id-ID"], ["en", "English", "en-US"], ["zh", "中文", "zh-CN"], ["th", "ไทย", "th-TH"]];
  const ATRIBUT = ["placeholder", "title", "aria-label", "alt"];
  const LEWAT = new Set(["SCRIPT", "STYLE", "TEXTAREA", "CODE", "PRE"]);
  let bahasa = "id", kamus = {}, pola = [];
  const dimuat = {};
  const teks = new WeakMap();          // simpul teks -> {src, out}
  const attr = new WeakMap();          // elemen -> {atribut: {src, out}}

  const norm = (s) => s.replace(/\s+/g, " ").trim();

  function cari(src) {
    if (bahasa === "id") return src;
    const n = norm(src);
    if (!n) return src;
    let h = kamus[n];
    if (h === undefined) for (const [re, t] of pola) { const m = n.match(re); if (m) { h = t.replace(/\$(\d)/g, (_, i) => (m[i] === undefined ? "" : cari(m[i]))); break; } }
    if (h === undefined) return src;
    return src.match(/^\s*/)[0] + h + src.match(/\s*$/)[0];
  }

  function simpul(n) {
    if (n.nodeType !== 3 || !n.parentNode || LEWAT.has(n.parentNode.nodeName)) return;
    const r = teks.get(n);
    const src = r && n.data === r.out ? r.src : n.data;
    const out = cari(src);
    teks.set(n, { src, out });
    if (n.data !== out) n.data = out;
  }

  function elemen(e) {
    for (const a of ATRIBUT) {
      if (!e.hasAttribute(a)) continue;
      const m = attr.get(e) || {}, r = m[a], nilai = e.getAttribute(a);
      const src = r && nilai === r.out ? r.src : nilai;
      const out = cari(src);
      m[a] = { src, out }; attr.set(e, m);
      if (nilai !== out) e.setAttribute(a, out);
    }
  }

  function proses(akar) {
    if (akar.nodeType === 3) { simpul(akar); return; }
    if (akar.nodeType !== 1 || LEWAT.has(akar.nodeName)) return;
    elemen(akar);
    const w = document.createTreeWalker(akar, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
    for (let n = w.nextNode(); n; n = w.nextNode()) { if (n.nodeType === 3) simpul(n); else if (!LEWAT.has(n.nodeName)) elemen(n); }
  }

  const pengamat = new MutationObserver((daftar) => {
    for (const m of daftar) {
      if (m.type === "characterData") simpul(m.target);
      else if (m.type === "attributes") elemen(m.target);
      else for (const n of m.addedNodes) proses(n);
    }
  });
  const nyalakan = () => pengamat.observe(document.body, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ATRIBUT });

  function muatKamus(b) {
    if (b === "id" || dimuat[b]) return Promise.resolve();
    return new Promise((selesai) => {
      const s = document.createElement("script");
      s.src = `/static/i18n/${b}.js`;
      s.onload = s.onerror = () => { dimuat[b] = true; selesai(); };
      document.head.append(s);
    });
  }

  async function atur(b, simpan = true) {
    if (!DAFTAR.some((x) => x[0] === b)) b = "id";
    await muatKamus(b);
    bahasa = b;
    const k = (window.SahabatKamus || {})[b] || {};
    kamus = k.kamus || {}; pola = (k.pola || []).map(([re, t]) => [new RegExp(re), t]);
    document.documentElement.lang = b;
    pengamat.disconnect();
    proses(document.body);
    nyalakan();
    for (const s of document.querySelectorAll("select.pilih-bahasa")) s.value = b;
    widget.forEach((f) => f());
    if (simpan) { try { localStorage.setItem(KUNCI, b); } catch (e) { /* tanpa penyimpanan */ } }
    document.dispatchEvent(new CustomEvent("sahabat-bahasa", { detail: b }));
  }

  // ---- bendera (SVG kecil, tampil sama di semua sistem; emoji bendera tidak tampil di Windows) ----
  const NS = "http://www.w3.org/2000/svg";
  const el = (tag, a, anak) => { const e = document.createElementNS(NS, tag); for (const k in a) e.setAttribute(k, a[k]); (anak || []).forEach((c) => e.append(c)); return e; };
  function bintang(cx, cy, r) {
    const p = [];
    for (let i = 0; i < 10; i++) { const rr = i % 2 ? r * 0.382 : r, t = (Math.PI / 5) * i - Math.PI / 2; p.push((cx + rr * Math.cos(t)).toFixed(2) + "," + (cy + rr * Math.sin(t)).toFixed(2)); }
    return p.join(" ");
  }
  function bendera(kode) {
    const s = el("svg", { viewBox: "0 0 30 20", width: "26", height: "17", class: "bendera", "aria-hidden": "true", focusable: "false" });
    if (kode === "id") s.append(el("rect", { width: 30, height: 10, fill: "#E70011" }), el("rect", { y: 10, width: 30, height: 10, fill: "#FFFFFF" }));
    else if (kode === "en") s.append(el("rect", { width: 30, height: 20, fill: "#012169" }),
      el("path", { d: "M0 0L30 20M30 0L0 20", stroke: "#FFFFFF", "stroke-width": 4 }), el("path", { d: "M0 0L30 20M30 0L0 20", stroke: "#C8102E", "stroke-width": 1.5 }),
      el("path", { d: "M15 0V20M0 10H30", stroke: "#FFFFFF", "stroke-width": 6 }), el("path", { d: "M15 0V20M0 10H30", stroke: "#C8102E", "stroke-width": 3.6 }));
    else if (kode === "zh") s.append(el("rect", { width: 30, height: 20, fill: "#DE2910" }), el("polygon", { points: bintang(6, 6, 3.4), fill: "#FFDE00" }),
      ...[[11.5, 2.4], [13.6, 4.8], [13.6, 7.8], [11.5, 10.2]].map(([x, y]) => el("polygon", { points: bintang(x, y, 1.05), fill: "#FFDE00" })));
    else if (kode === "th") { const u = 20 / 6; [["#A51931", 0, u], ["#F4F5F8", u, u], ["#2D2A4A", 2 * u, 2 * u], ["#F4F5F8", 4 * u, u], ["#A51931", 5 * u, u + 0.1]].forEach(([c, y, h]) => s.append(el("rect", { y: y.toFixed(2), width: 30, height: h.toFixed(2), fill: c }))); }
    return s;
  }

  // ---- pemilih bahasa: tombol dengan bendera dan daftar pilihan (select aslinya disembunyikan tetapi tetap menyimpan nilainya) ----
  const widget = [];
  function bangunPemilih(s) {
    const wadah = document.createElement("div"); wadah.className = "bhs";
    const tombol = document.createElement("button"); tombol.type = "button"; tombol.className = "bhs-tombol";
    tombol.setAttribute("aria-haspopup", "listbox"); tombol.setAttribute("aria-expanded", "false"); tombol.setAttribute("aria-label", "Bahasa");
    const daftar = document.createElement("ul"); daftar.className = "bhs-daftar"; daftar.setAttribute("role", "listbox"); daftar.hidden = true; daftar.tabIndex = -1;
    const item = {};
    for (const [k, nama] of DAFTAR) {
      const li = document.createElement("li"); li.setAttribute("role", "option"); li.dataset.bahasa = k; li.tabIndex = -1;
      const t = document.createElement("span"); t.textContent = nama;
      li.append(bendera(k), t); daftar.append(li); item[k] = li;
    }
    const tutup = (fokus) => { daftar.hidden = true; tombol.setAttribute("aria-expanded", "false"); if (fokus) tombol.focus(); };
    const buka = () => { daftar.hidden = false; tombol.setAttribute("aria-expanded", "true"); (item[bahasa] || daftar.firstChild).focus(); };
    const pilih = (k) => { tutup(true); if (k !== bahasa) atur(k); };
    tombol.addEventListener("click", () => (daftar.hidden ? buka() : tutup(false)));
    tombol.addEventListener("keydown", (e) => { if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); buka(); } });
    daftar.addEventListener("click", (e) => { const li = e.target.closest("li"); if (li) pilih(li.dataset.bahasa); });
    daftar.addEventListener("keydown", (e) => {
      const li = [...daftar.children], i = li.indexOf(document.activeElement);
      if (e.key === "ArrowDown") { e.preventDefault(); li[(i + 1) % li.length].focus(); }
      else if (e.key === "ArrowUp") { e.preventDefault(); li[(i - 1 + li.length) % li.length].focus(); }
      else if (e.key === "Enter" || e.key === " ") { e.preventDefault(); if (i >= 0) pilih(li[i].dataset.bahasa); }
      else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); tutup(true); }
      else if (e.key === "Tab") tutup(false);
    });
    document.addEventListener("click", (e) => { if (!wadah.contains(e.target)) tutup(false); });
    wadah.append(tombol, daftar);
    s.hidden = true; s.after(wadah);
    const segarkan = () => {
      const nama = (DAFTAR.find((x) => x[0] === bahasa) || DAFTAR[0])[1];
      tombol.textContent = ""; const t = document.createElement("span"); t.textContent = nama;
      const panah = el("svg", { viewBox: "0 0 12 8", width: "10", height: "7", class: "bhs-panah", "aria-hidden": "true" }, [el("path", { d: "M1 1l5 5 5-5", fill: "none", stroke: "currentColor", "stroke-width": 2, "stroke-linecap": "round", "stroke-linejoin": "round" })]);
      tombol.append(bendera(bahasa), t, panah);
      for (const [k, li] of Object.entries(item)) li.setAttribute("aria-selected", k === bahasa ? "true" : "false");
    };
    widget.push(segarkan); segarkan();
  }

  function pasangPemilih() {
    for (const s of document.querySelectorAll("select.pilih-bahasa")) {
      if (s.dataset.bhs) continue;
      s.dataset.bhs = "1";
      for (const [k, nama] of DAFTAR) s.append(new Option(nama, k));
      s.value = bahasa;
      s.addEventListener("change", () => atur(s.value));
      bangunPemilih(s);
    }
  }

  window.SahabatKamus = window.SahabatKamus || {};
  window.SahabatI18n = {
    daftar: DAFTAR.map((x) => x[0]),
    bahasa: () => bahasa,
    lokal: () => (DAFTAR.find((x) => x[0] === bahasa) || DAFTAR[0])[2],
    atur,
    /** Terjemahan untuk skrip: t("Teks Indonesia") atau t("{n} pengguna", {n: 3}). */
    t(sumber, nilai) {
      let h = cari(sumber);
      if (nilai) h = h.replace(/\{(\w+)\}/g, (_, k) => (k in nilai ? nilai[k] : `{${k}}`));
      return h;
    },
  };

  let awal = "id";
  try { awal = new URLSearchParams(location.search).get("bahasa") || localStorage.getItem(KUNCI) || "id"; } catch (e) { /* bawaan */ }
  pasangPemilih();
  nyalakan();
  if (awal !== "id") atur(awal, false); else for (const s of document.querySelectorAll("select.pilih-bahasa")) s.value = "id";
})();

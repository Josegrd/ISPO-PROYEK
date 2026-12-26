// Pusat Bantuan SAHABAT: halaman tunggal dengan rute #/ (beranda), #/k/<kategori>, #/a/<artikel>, #/masalah, #/kamus, #/cari/<kata>.
// Teks ada di isi-<bahasa>.js, urutan dan gambar di struktur.js. Semua teks lewat textContent (tidak ada innerHTML), sesuai CSP situs.
// Bahasa dibagi dengan aplikasi lewat kunci sahabat_bahasa; kemajuan langkah dan kuis diingat di perangkat ini saja.
(() => {
  "use strict";
  const S = window.BANTUAN_STRUKTUR;
  const KUNCI_BAHASA = "sahabat_bahasa", KUNCI_PROGRES = "sahabat_bantuan_progres";
  window.BANTUAN_ISI = window.BANTUAN_ISI || {};
  const $ = (id) => document.getElementById(id);
  const reduksi = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const FOTO_HP = new Set(["cloud-masuk-hp"]);
  let bahasa = "id", toc = null, pengamat = null, hasilCari = [];

  // ---------- penyimpanan (boleh gagal: mode pribadi, data dibersihkan) ----------
  const baca = (k, d) => { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch (e) { return d; } };
  const simpan = (k, v) => { try { localStorage.setItem(k, typeof v === "string" ? v : JSON.stringify(v)); } catch (e) { /* tanpa penyimpanan */ } };
  const progres = () => baca(KUNCI_PROGRES, {});
  const selesaiLangkah = (id) => (progres()[id] || []);
  function ubahLangkah(id, n, nilai) {
    const p = progres(), a = new Set(p[id] || []);
    nilai ? a.add(n) : a.delete(n);
    p[id] = [...a]; simpan(KUNCI_PROGRES, p);
  }

  // ---------- pembantu DOM ----------
  function h(tag, atribut, ...anak) {
    const e = document.createElement(tag);
    for (const k in atribut || {}) {
      const v = atribut[k];
      if (k.startsWith("aria-") && typeof v === "boolean") { e.setAttribute(k, String(v)); continue; }
      if (v === null || v === undefined || v === false) continue;
      if (k === "class") e.className = v;
      else if (k === "on") for (const ev in v) e.addEventListener(ev, v[ev]);
      else if (k === "checked" || k === "disabled" || k === "open") e[k] = !!v;
      else e.setAttribute(k, v === true ? "" : v);
    }
    for (const c of anak.flat(Infinity)) if (c !== null && c !== undefined && c !== false) e.append(c.nodeType ? c : document.createTextNode(String(c)));
    return e;
  }
  // ikon Lucide bergaris (ikon.js), digambar dengan createElementNS; warnanya mengikuti teks (currentColor)
  const SVGNS = "http://www.w3.org/2000/svg";
  function ikon(nama, kelas) {
    const s = document.createElementNS(SVGNS, "svg");
    s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("aria-hidden", "true"); s.setAttribute("focusable", "false");
    s.setAttribute("class", "i" + (kelas ? " " + kelas : ""));
    for (const [tag, atr] of (window.BANTUAN_IKON[nama] || window.BANTUAN_IKON["circle-help"])) {
      const e = document.createElementNS(SVGNS, tag);
      for (const k in atr) e.setAttribute(k, atr[k]);
      s.append(e);
    }
    return s;
  }
  const pasangIkon = () => document.querySelectorAll("[data-ikon]").forEach((e) => { if (!e.firstChild) e.append(ikon(e.dataset.ikon)); });
  // **tebal** dan `kode` dalam teks isi; selebihnya teks biasa
  function kaya(teks) {
    const f = document.createDocumentFragment();
    String(teks).split(/(\*\*.+?\*\*|`.+?`)/g).forEach((p) => {
      if (p.startsWith("**") && p.endsWith("**") && p.length > 4) f.append(h("b", null, p.slice(2, -2)));
      else if (p.startsWith("`") && p.endsWith("`") && p.length > 2) f.append(h("code", null, p.slice(1, -1)));
      else if (p) f.append(p);
    });
    return f;
  }
  // baris "- " jadi daftar bertitik, "1. " jadi daftar bernomor, selebihnya paragraf
  function blok(baris) {
    const out = []; let daftar = null, jenis = "";
    for (const b of [].concat(baris)) {
      const m = /^(-|\d+\.)\s+(.*)$/.exec(b);
      if (m) { const j = m[1] === "-" ? "ul" : "ol"; if (!daftar || jenis !== j) { daftar = h(j); jenis = j; out.push(daftar); } daftar.append(h("li", null, kaya(m[2]))); }
      else { daftar = null; out.push(h("p", null, kaya(b))); }
    }
    return out;
  }

  // ---------- teks (bahasa terpilih, jatuh ke Indonesia bila belum ada) ----------
  const D = () => window.BANTUAN_ISI[bahasa] || window.BANTUAN_ISI.id;
  const tt = (k) => { const v = D().t[k]; return v !== undefined ? v : window.BANTUAN_ISI.id.t[k]; };
  const ambil = (bagian, id) => (D()[bagian] || {})[id] || (window.BANTUAN_ISI.id[bagian] || {})[id];
  const art = (id) => ambil("art", id);
  const kat = (id) => ambil("kat", id);
  const daftarBahasa = (b) => D()[b] || window.BANTUAN_ISI.id[b];
  const katDari = (id) => S.kategori.find((k) => k.artikel.includes(id));
  const sapa = (s, v) => String(s).replace(/\{(\w+)\}/g, (_, k) => v[k]);

  function muatBahasa(b) {
    if (window.BANTUAN_ISI[b]) return Promise.resolve();
    return new Promise((ok) => {
      const s = document.createElement("script");
      s.src = `isi-${b}.js`; s.onload = () => ok(); s.onerror = () => ok();
      document.head.append(s);
    });
  }

  // ---------- pencarian ----------
  const norm = (s) => String(s).toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "");
  function bangunIndeks() {
    const d = D(), baris = [];
    for (const id of Object.keys(S.artikel)) {
      const a = art(id); if (!a) continue;
      baris.push({ rute: `#/a/${id}`, judul: a.j, ringkas: a.r, ikon: katDari(id).ikon, teks: norm([a.j, a.r, ...a.s.map((l) => l.slice(0, 4).join(" "))].join(" ")), judulN: norm(a.j) });
    }
    (d.masalah || []).forEach((m) => baris.push({ rute: "#/masalah", judul: m.q, ringkas: tt("masalahJudul"), ikon: "wrench", teks: norm(m.q + " " + m.a.join(" ")), judulN: norm(m.q) }));
    (d.kamus || []).forEach((k) => baris.push({ rute: "#/kamus", judul: k[0], ringkas: k[2], ikon: k[1], teks: norm(k[0] + " " + k[2]), judulN: norm(k[0]) }));
    return baris;
  }
  let indeks = null, indeksBahasa = "";
  function cari(q) {
    if (indeksBahasa !== bahasa) { indeks = bangunIndeks(); indeksBahasa = bahasa; }
    const kata = norm(q).split(/\s+/).filter(Boolean);
    if (!kata.length) return [];
    return indeks.map((r) => {
      let skor = 0;
      for (const k of kata) { if (r.judulN.includes(k)) skor += 5; if (r.teks.includes(k)) skor += 1; }
      return { r, skor };
    }).filter((x) => x.skor > 0).sort((a, b) => b.skor - a.skor).map((x) => x.r);
  }
  function pasangCari(input, panel) {
    const tutup = () => { if (panel) panel.hidden = true; };
    input.addEventListener("input", () => {
      if (!panel) return;
      const q = input.value.trim(); if (!q) { tutup(); return; }
      const hasil = cari(q).slice(0, 7);
      panel.replaceChildren(...(hasil.length ? hasil.map((r) => h("a", { href: r.rute, on: { click: () => { tutup(); input.value = ""; } } }, ikon(r.ikon), r.judul, h("small", null, r.ringkas))) : [h("div", { class: "kosong" }, tt("tidakAda"))]));
      panel.hidden = false;
    });
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && input.value.trim()) { e.preventDefault(); location.hash = "#/cari/" + encodeURIComponent(input.value.trim()); tutup(); input.blur(); }
      if (e.key === "Escape") tutup();
    });
    document.addEventListener("click", (e) => { if (panel && !panel.parentElement.contains(e.target)) tutup(); });
  }

  // ---------- potongan umum ----------
  function roti(teks) {
    const r = $("roti"); r.textContent = teks; r.classList.add("tampil");
    clearTimeout(roti.w); roti.w = setTimeout(() => r.classList.remove("tampil"), 1800);
  }
  function konfeti() {
    if (reduksi) return;
    const c = $("konfeti"), x = c.getContext("2d"), dpr = devicePixelRatio || 1;
    c.width = innerWidth * dpr; c.height = innerHeight * dpr; x.scale(dpr, dpr);
    const warna = ["#ffd23f", "#2f6fe0", "#8fe3b4", "#ff8f8f", "#1d2b53", "#d6ecff"];
    const p = Array.from({ length: 140 }, () => ({ x: innerWidth / 2, y: innerHeight * .45, vx: (Math.random() - .5) * 16, vy: -Math.random() * 15 - 4, r: 4 + Math.random() * 6, a: Math.random() * 6, va: (Math.random() - .5) * .4, c: warna[(Math.random() * warna.length) | 0] }));
    let t = 0;
    (function langkah() {
      x.clearRect(0, 0, innerWidth, innerHeight);
      p.forEach((q) => { q.vy += .35; q.x += q.vx; q.y += q.vy; q.a += q.va; x.save(); x.translate(q.x, q.y); x.rotate(q.a); x.fillStyle = q.c; x.fillRect(-q.r, -q.r / 2, q.r * 2, q.r); x.restore(); });
      if (++t < 110) requestAnimationFrame(langkah); else x.clearRect(0, 0, innerWidth, innerHeight);
    })();
  }
  function bukaGambar(src, alt, cap) {
    $("kotak-img").src = src; $("kotak-img").alt = alt; $("kotak-cap").textContent = cap;
    $("kotak-gambar").hidden = false; $("kotak-tutup").focus();
  }
  const tutupGambar = () => { $("kotak-gambar").hidden = true; };
  function salin(teks) {
    const ok = () => roti(tt("tersalin"));
    if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(teks).then(ok, () => roti(teks));
    else roti(teks);
  }

  // ---------- kartu ----------
  function cincin(id) {
    const a = art(id), n = (a && a.s.length) || 1, p = Math.round(100 * selesaiLangkah(id).filter((i) => i < n).length / n);
    const e = h("span", { class: "cincin", title: p + "%" }, p === 100 ? ikon("check") : "");
    e.style.setProperty("--p", p);
    return e;
  }
  function kartuArtikel(id) {
    const a = art(id), k = katDari(id);
    return h("a", { class: "kartu", href: `#/a/${id}` },
      h("span", { class: "ikon w-" + k.warna }, ikon(k.ikon)), h("h3", null, a.j), h("p", null, a.r),
      h("span", { class: "meta" }, cincin(id), ikon("clock"), `${S.artikel[id].menit} ${tt("menit")}`));
  }
  function kartuKategori(k) {
    const d = kat(k.id), selesai = k.artikel.filter((id) => selesaiLangkah(id).length >= art(id).s.length).length;
    return h("a", { class: "kartu", href: `#/k/${k.id}` },
      h("span", { class: "ikon w-" + k.warna }, ikon(k.ikon)), h("h3", null, d[0]), h("p", null, d[1]),
      h("span", { class: "meta" }, `${k.artikel.length} ${tt("artikel")}`, selesai ? [" · ", ikon("check"), String(selesai)] : null));
  }

  // ---------- halaman ----------
  function beranda() {
    const pesan = tt("bubble"), gel = h("div", { class: "gelembung" }, pesan[0]);
    let i = 0;
    clearInterval(beranda.w);
    if (!reduksi) beranda.w = setInterval(() => { if (!gel.isConnected) { clearInterval(beranda.w); return; } i = (i + 1) % pesan.length; gel.textContent = pesan[i]; gel.style.animation = "none"; void gel.offsetWidth; gel.style.animation = ""; }, 4200);
    const panel = h("div", { class: "cari-hasil", role: "listbox", hidden: true });
    const input = h("input", { type: "search", name: "q", autocomplete: "off", enterkeyhint: "search", placeholder: tt("cari"), "aria-label": tt("cari") });
    pasangCari(input, panel);
    const jalur = S.jalur.map(([nmIkon, tujuan], n) => {
      const j = tt("jalur")[n], rute = tujuan.startsWith("#") ? tujuan : `#/a/${tujuan}`;
      return h("a", { class: "kartu", href: rute }, h("span", { class: "ikon w-" + ["biru", "mint", "langit", "koral"][n] }, ikon(nmIkon)), h("h3", null, j[0]), h("p", null, j[1]));
    });
    const faq = (daftarBahasa("masalah") || []).slice(0, 4);
    return [
      h("section", { class: "hero" },
        h("div", { class: "hero-kiri" },
          h("div", { class: "hero-maskot" }, h("img", { src: "/static/logo.png", alt: "", width: 150, height: 150 }), gel),
          h("h1", null, tt("heroJudul")), h("p", { class: "sub" }, tt("heroSub")),
          h("div", { class: "cari cari-hero" }, h("span", { class: "cari-ikon", "aria-hidden": "true" }, ikon("search")), input, panel),
          h("div", { class: "chips" }, tt("chips").map(([l, r, i]) => h("a", { class: "chip", href: r }, i ? ikon(i) : null, l)))),
        h("a", { class: "hero-foto", href: "#/a/layar-utama", "aria-label": art("layar-utama").j },
          h("img", { src: "gambar/lokal-utama.jpg", alt: daftarBahasa("g")["lokal-utama"], width: 1200, height: 750, fetchpriority: "high" }))),
      h("section", { class: "bagian" }, h("h2", null, tt("jalurJudul")), h("p", { class: "lead" }, tt("jalurLead")), h("div", { class: "jalur" }, jalur)),
      h("section", { class: "bagian" }, h("h2", null, tt("cepatJudul")), h("div", { class: "cepat" }, tt("cepat").map((c) => h("div", null, c)))),
      h("section", { class: "bagian" }, h("h2", null, tt("katJudul")), h("p", { class: "lead" }, tt("katLead")), h("div", { class: "kategori" }, S.kategori.map(kartuKategori))),
      h("section", { class: "bagian" }, h("h2", null, tt("sering")), h("div", { class: "chips" }, faq.map((m) => h("a", { class: "chip", href: "#/masalah" }, m.q)), h("a", { class: "chip", href: "#/masalah" }, tt("semuaMasalah") + " →"))),
    ];
  }

  function halamanKategori(id) {
    const k = S.kategori.find((x) => x.id === id); if (!k) return tidakAda();
    const d = kat(id);
    return [
      h("nav", { class: "remah", "aria-label": "breadcrumb" }, h("a", { href: "#/" }, tt("beranda")), " › ", d[0]),
      h("div", { class: "kepala-artikel" }, h("span", { class: "ikon w-" + k.warna }, ikon(k.ikon)), h("h1", null, d[0]), h("p", null, d[1])),
      h("div", { class: "kategori" }, k.artikel.map(kartuArtikel)),
    ];
  }

  function widgetPita() {
    const data = daftarBahasa("pita"), demo = h("div", { class: "pita-demo pita-" + data[0].w, role: "status" }, data[0].n), arti = h("p", { class: "pita-arti" }, data[0].a);
    const tombol = data.map((p, i) => h("button", { class: "chip", type: "button", "aria-pressed": i === 0, on: { click: (e) => {
      tombol.forEach((b) => b.setAttribute("aria-pressed", "false")); e.currentTarget.setAttribute("aria-pressed", "true");
      demo.className = "pita-demo pita-" + p.w; demo.textContent = p.n; arti.textContent = p.a;
    } } }, h("span", { class: "titik t-" + p.w }), p.l));
    return h("section", { class: "widget" }, h("h2", null, ikon("palette"), tt("coba")), h("div", { class: "pilih" }, tombol), demo, arti);
  }
  function widgetPeta() {
    const data = daftarBahasa("peta"), info = h("p", { class: "peta-info" }, tt("petaPilih")), link = h("a", { class: "tombol tombol-kuning", href: "#/", hidden: true });
    const tombol = data.map((p) => h("button", { type: "button", "aria-pressed": "false", on: { click: (e) => {
      tombol.forEach((b) => b.setAttribute("aria-pressed", "false")); e.currentTarget.setAttribute("aria-pressed", "true");
      info.textContent = p.info; link.textContent = p.tombol + " →"; link.href = `#/a/${p.art}`; link.hidden = false;
    } } }, h("span", { class: "e" }, ikon(p.e)), h("b", null, p.j), h("span", { class: "k" }, p.k)));
    return h("section", { class: "widget" }, h("h2", null, ikon("compass"), tt("coba")), h("div", { class: "peta" }, tombol), info, link);
  }
  function kuis(id, benar) {
    const q = (daftarBahasa("kuis") || {})[id]; if (!q) return null;
    const umpan = h("p", { class: "umpan", role: "status" });
    const tombol = q.o.map((o, i) => h("button", { type: "button", on: { click: () => {
      tombol.forEach((b, j) => { b.disabled = true; if (j === benar) b.classList.add("benar"); });
      if (i === benar) { umpan.replaceChildren(ikon("star", "ok"), tt("benar") + " " + q.ok); konfeti(); }
      else { tombol[i].classList.add("salah"); umpan.replaceChildren(ikon("rotate-ccw", "ulang"), tt("salah") + " " + q.no); }
    } } }, o));
    return h("section", { class: "kuis" }, h("h2", null, ikon("target"), tt("kuisJudul")), h("p", { class: "tanya" }, q.q), h("div", { class: "opsi" }, tombol), umpan);
  }

  function halamanArtikel(id) {
    const meta = S.artikel[id], a = art(id); if (!meta || !a) return tidakAda();
    const k = katDari(id), dk = kat(k.id), total = a.s.length;
    let selesai = new Set(selesaiLangkah(id));
    const isiBar = h("i"), teksBar = h("span"), kotakSelesai = h("section", { class: "selesai", "aria-live": "polite" },
      h("img", { src: "/static/logo.png", alt: "", width: 90, height: 90 }), h("h2", null, ikon("party-popper"), tt("hebatJudul")), h("p", null, tt("hebatIsi")));
    const kartuLangkah = [];
    function segarkan(animasi) {
      const n = [...selesai].filter((i) => i < total).length;
      isiBar.style.width = (100 * n / total) + "%"; teksBar.textContent = sapa(tt("progres"), { n, m: total });
      kartuLangkah.forEach((c, i) => c.classList.toggle("sudah", selesai.has(i)));
      const penuh = n >= total; kotakSelesai.classList.toggle("tampil", penuh);
      if (penuh && animasi) { konfeti(); kotakSelesai.scrollIntoView({ behavior: reduksi ? "auto" : "smooth", block: "center" }); }
    }
    a.s.forEach((l, i) => {
      const [judul, teks, tip, awas] = l, file = (meta.gambar || {})[i], kode = (meta.kode || {})[i];
      const cb = h("input", { type: "checkbox", checked: selesai.has(i), on: { change: (e) => {
        e.target.checked ? selesai.add(i) : selesai.delete(i); ubahLangkah(id, i, e.target.checked); segarkan(e.target.checked);
      } } });
      const ps = String(teks).split("\n");
      const kartu = h("section", { class: "langkah", id: `langkah-${i + 1}` },
        h("div", { class: "langkah-kepala" }, h("span", { class: "no" }, selesai.has(i) ? ikon("check") : i + 1), h("h2", null, judul)),
        h("div", { class: "langkah-isi" }, blok(ps)),
        kode ? h("div", { class: "kode" }, h("button", { class: "tombol tombol-kecil tombol-kuning", type: "button", on: { click: () => salin(kode.join("\n")) } }, ikon("copy"), tt("salin")), h("pre", null, kode.join("\n"))) : null,
        file ? foto(file) : null, tip ? h("div", { class: "tip" }, ikon("lightbulb"), h("div", null, kaya(tip))) : null, awas ? h("div", { class: "awas" }, ikon("triangle-alert"), h("div", null, kaya(awas))) : null,
        h("label", { class: "centang" }, cb, tt("sudah")));
      cb.addEventListener("change", () => { kartu.querySelector(".no").replaceChildren(cb.checked ? ikon("check") : String(i + 1)); });
      kartuLangkah.push(kartu);
    });
    const lanjut = (S.lanjut[id] || []).filter((x) => art(x));
    const bagian = [
      h("nav", { class: "remah", "aria-label": "breadcrumb" }, h("a", { href: "#/" }, tt("beranda")), " › ", h("a", { href: `#/k/${k.id}` }, dk[0]), " › ", a.j),
      h("div", { class: "kepala-artikel" },
        h("span", { class: "ikon w-" + k.warna }, ikon(k.ikon)), h("h1", null, a.j), h("p", null, a.r),
        h("div", { class: "meta-baris" }, h("span", { class: "lencana" }, ikon("clock"), `${meta.menit} ${tt("menit")}`), h("span", { class: "lencana" }, ikon("list-checks"), `${total} ${tt("langkah")}`)),
        h("div", { class: "progres" }, h("div", { class: "progres-teks" }, teksBar), h("div", { class: "batang", role: "progressbar", "aria-valuemin": 0, "aria-valuemax": total }, isiBar))),
      meta.widget === "pita" ? widgetPita() : meta.widget === "peta" ? widgetPeta() : null,
      kartuLangkah,
      meta.kuis ? kuis(id, meta.kuis.benar) : null,
      kotakSelesai,
      lanjut.length ? h("section", { class: "bagian" }, h("h2", null, tt("selanjutnya")), h("div", { class: "selanjutnya" }, lanjut.map(kartuArtikel))) : null,
    ];
    queueMicrotask(() => segarkan(false));
    toc = a.s.map((l, i) => [i + 1, l[0]]);
    return bagian;
  }
  function foto(file) {
    const tinggiLebar = S.ukuran[file] || [1200, 750], hp = FOTO_HP.has(file), alt = (daftarBahasa("g") || {})[file] || file;     // hanya tangkapan layar HP yang berformat tegak
    return h("figure", { class: "foto" + (hp ? " hp" : "") },
      h("button", { type: "button", "aria-label": alt, on: { click: () => bukaGambar(`gambar/${file}.jpg`, alt, alt) } },
        h("img", { src: `gambar/${file}.jpg`, alt, loading: "lazy", width: tinggiLebar[0], height: tinggiLebar[1] }), h("span", { class: "zoom" }, ikon("zoom-in"))),
      h("figcaption", null, alt));
  }

  function halamanMasalah() {
    const data = daftarBahasa("masalah") || [], tag = tt("tagMasalah"), tags = Object.keys(tag);
    const daftar = h("div", { class: "faq" });
    let aktif = "semua";
    const chips = tags.map((t) => h("button", { class: "chip", type: "button", "aria-pressed": t === "semua", on: { click: () => { aktif = t; chips.forEach((c, i) => c.setAttribute("aria-pressed", tags[i] === t)); gambar(); } } }, tag[t]));
    function gambar() {
      const baris = data.filter((m) => aktif === "semua" || m.k === aktif);
      daftar.replaceChildren(...baris.map((m) => h("details", null, h("summary", null, m.q), h("div", { class: "jawab" }, blok(m.a)))));
    }
    gambar();
    return [h("div", { class: "judul-halaman" }, h("h1", null, ikon("wrench"), tt("masalahJudul")), h("p", null, tt("masalahSub"))), h("div", { class: "chips" }, chips), daftar];
  }
  function halamanKamus() {
    const data = daftarBahasa("kamus") || [], daftar = h("dl", { class: "kamus" });
    const input = h("input", { type: "search", name: "kata", autocomplete: "off", placeholder: tt("kamusCari"), "aria-label": tt("kamusCari") });
    function gambar() {
      const q = norm(input.value.trim());
      daftar.replaceChildren(...data.filter((k) => !q || norm(k[0] + " " + k[2]).includes(q)).map((k) => h("div", null, h("dt", null, h("span", { class: "kamus-ikon" }, ikon(k[1])), k[0]), h("dd", null, k[2]))));
    }
    input.addEventListener("input", gambar); gambar();
    return [h("div", { class: "judul-halaman" }, h("h1", null, ikon("book-open"), tt("kamusJudul")), h("p", null, tt("kamusSub"))), h("div", { class: "cari" }, h("span", { class: "cari-ikon", "aria-hidden": "true" }, ikon("search")), input), daftar];
  }
  function halamanCari(q) {
    hasilCari = cari(q);
    return [h("div", { class: "judul-halaman" }, h("h1", null, ikon("search"), `${tt("hasil")} “${q}”`), h("p", null, `${hasilCari.length} ${tt("ditemukan")}`)),
      hasilCari.length ? h("div", { class: "hasil-cari" }, hasilCari.map((r) => h("a", { class: "kartu", href: r.rute }, h("h3", null, ikon(r.ikon), r.judul), h("p", null, r.ringkas))))
        : h("div", { class: "kosong-besar" }, h("img", { src: "/static/logo.png", alt: "", width: 100, height: 100 }), h("p", null, tt("tidakAda")), h("a", { class: "tombol tombol-kuning", href: "#/" }, tt("beranda")))];
  }
  function tidakAda() {
    return h("div", { class: "kosong-besar" }, h("img", { src: "/static/logo.png", alt: "", width: 100, height: 100 }), h("p", null, tt("tidakAda")), h("a", { class: "tombol tombol-kuning", href: "#/" }, tt("beranda")));
  }

  // ---------- rangka: menu, samping, kaki ----------
  const NAV = [["mulai", "#/k/mulai"], ["pasang", "#/k/pasang"], ["kamera", "#/k/kamera"], ["wifi", "#/k/wifi"], ["pakai", "#/k/pakai"], ["masalah", "#/masalah"], ["kamus", "#/kamus"]];
  function gambarMenu(rute) {
    const nav = tt("nav"), tandai = (r) => (r === rute ? "page" : null);
    const buat = (kelas) => NAV.map(([k, r]) => h("a", { href: r, "aria-current": tandai(r) || null, on: kelas ? { click: () => tutupLaci() } : {} }, nav[k]));
    $("nav-utama").replaceChildren(...buat(false)); $("nav-laci").replaceChildren(...buat(true));
    const pil = (el) => el.replaceChildren(...S.bahasa.map(([k, pendek, panjang]) => h("button", { type: "button", "aria-pressed": k === bahasa, "aria-label": panjang, title: panjang, on: { click: () => gantiBahasa(k, false, el.id) } }, pendek)));
    pil($("bahasa")); pil($("bahasa-laci"));
    $("bahasa").setAttribute("aria-label", tt("pindah")); $("bahasa-laci").setAttribute("aria-label", tt("pindah"));
    $("lompat").textContent = tt("lompat"); $("merek-sub").textContent = tt("merekSub"); $("buka-app").textContent = tt("bukaApp"); $("buka-app-laci").textContent = tt("bukaApp");
    ["cari-input-kepala", "cari-input-laci"].forEach((i) => { $(i).placeholder = tt("cari"); $(i).setAttribute("aria-label", tt("cari")); });
    $("burger").setAttribute("aria-label", tt("menu")); $("kotak-tutup").setAttribute("aria-label", tt("tutup"));
  }
  function gambarSamping(idAktif) {
    const el = $("samping"), bagian = [];
    S.kategori.forEach((k) => {
      bagian.push(h("h2", null, ikon(k.ikon), kat(k.id)[0]));
      k.artikel.forEach((id) => bagian.push(h("a", { href: `#/a/${id}`, "aria-current": id === idAktif ? "page" : null }, art(id).j)));
    });
    bagian.push(h("h2", null, ikon("sparkles")), h("a", { href: "#/masalah" }, ikon("wrench"), tt("masalahJudul")), h("a", { href: "#/kamus" }, ikon("book-open"), tt("kamusJudul")));
    el.replaceChildren(...bagian);
  }
  function gambarToc(daftar) {
    const el = $("daftar-isi"); if (pengamat) pengamat.disconnect();
    if (!daftar) { el.replaceChildren(); return; }
    const tautan = daftar.map(([n, j]) => h("a", { href: "#", on: { click: (e) => { e.preventDefault(); $(`langkah-${n}`).scrollIntoView({ behavior: reduksi ? "auto" : "smooth" }); } } }, `${n}. ${j}`));
    el.replaceChildren(h("h2", null, tt("daftarIsi")), ...tautan);
    if (!("IntersectionObserver" in window)) return;
    pengamat = new IntersectionObserver((es) => es.forEach((e) => { if (e.isIntersecting) { tautan.forEach((t) => t.classList.remove("aktif")); tautan[Number(e.target.id.split("-")[1]) - 1].classList.add("aktif"); } }), { rootMargin: "-20% 0px -65% 0px" });
    daftar.forEach(([n]) => { const el = $(`langkah-${n}`); if (el) pengamat.observe(el); });
  }
  function gambarKaki() {
    $("kaki").replaceChildren(h("div", { class: "kaki-isi" },
      h("div", null, h("div", { class: "kaki-merek" }, h("img", { src: "/static/logo.png", alt: "", width: 48, height: 48 }), "SAHABAT Sekolah"), h("p", null, tt("kakiA"))),
      h("ul", null, h("li", null, h("a", { href: "/" }, tt("bukaApp"))), h("li", null, h("a", { href: "#/masalah" }, tt("masalahJudul"))), h("li", null, h("a", { href: "#/kamus" }, tt("kamusJudul")))),
      h("p", null, tt("kakiB"))));
  }

  const laci = $("laci"), burger = $("burger");
  function tutupLaci() { laci.hidden = true; burger.setAttribute("aria-expanded", "false"); }
  burger.addEventListener("click", () => { const buka = laci.hidden; laci.hidden = !buka; burger.setAttribute("aria-expanded", String(buka)); });
  laci.addEventListener("click", (e) => { if (e.target === laci) tutupLaci(); });

  // ---------- rute ----------
  function render(geser = true) {
    const hash = location.hash.replace(/^#\/?/, ""), [bag, ...sisa] = hash.split("/"), arg = decodeURIComponent(sisa.join("/"));
    let konten, rute = "#/", judul = tt("judul"), idAktif = null, adaToc = false, tanpaSamping = false;
    toc = null;
    if (bag === "k" && S.kategori.some((k) => k.id === arg)) { konten = halamanKategori(arg); rute = `#/k/${arg}`; judul = kat(arg)[0]; }
    else if (bag === "a" && S.artikel[arg]) { konten = halamanArtikel(arg); idAktif = arg; rute = `#/k/${katDari(arg).id}`; judul = art(arg).j; adaToc = true; }
    else if (bag === "masalah") { konten = halamanMasalah(); rute = "#/masalah"; judul = tt("masalahJudul"); }
    else if (bag === "kamus") { konten = halamanKamus(); rute = "#/kamus"; judul = tt("kamusJudul"); }
    else if (bag === "cari") { konten = halamanCari(arg); judul = tt("hasil") + " " + arg; }
    else if (bag === "" ) { konten = beranda(); tanpaSamping = true; }
    else { konten = tidakAda(); }
    gambarMenu(rute); gambarSamping(idAktif);
    $("isi").replaceChildren(...[konten].flat(Infinity).filter(Boolean));
    gambarToc(adaToc ? toc : null); gambarKaki();
    $("rangka").classList.toggle("ada-toc", adaToc); $("rangka").classList.toggle("tanpa-samping", tanpaSamping);
    document.title = (bag === "" ? "" : judul + " · ") + tt("judul");
    tutupLaci();
    if (geser) { window.scrollTo(0, 0); $("isi").focus({ preventScroll: true }); }
  }

  // awal: muat pertama (tanpa menyimpan pilihan). dari: id pemilih bahasa yang diklik, supaya fokus keyboard kembali ke tombolnya.
  async function gantiBahasa(b, awal, dari) {
    await muatBahasa(b);
    bahasa = window.BANTUAN_ISI[b] ? b : "id";
    document.documentElement.lang = (S.bahasa.find((x) => x[0] === bahasa) || [])[3] || "id";
    if (!awal) simpan(KUNCI_BAHASA, bahasa);
    indeks = null; render(false);                       // tidak menggeser atau memindahkan fokus: urutan Tab dimulai dari menu
    if (dari) { const t = document.querySelector(`#${dari} button[aria-pressed="true"]`); if (t) t.focus({ preventScroll: true }); }
  }

  // ---------- papan ketik dan peristiwa umum ----------
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { tutupGambar(); tutupLaci(); }
    const ketik = /^(INPUT|TEXTAREA|SELECT)$/.test((document.activeElement || {}).tagName);
    if (e.key === "/" && !ketik && !e.metaKey && !e.ctrlKey) {
      const i = document.querySelector(".cari-hero input") || (getComputedStyle($("cari-kepala")).display !== "none" ? $("cari-input-kepala") : $("cari-input-laci"));
      if (i) { e.preventDefault(); if (i === $("cari-input-laci")) { laci.hidden = false; burger.setAttribute("aria-expanded", "true"); } i.focus(); }
    }
  });
  $("kotak-tutup").addEventListener("click", tutupGambar);
  $("kotak-gambar").addEventListener("click", (e) => { if (e.target.id === "kotak-gambar") tutupGambar(); });
  pasangCari($("cari-input-kepala"), $("cari-hasil-kepala")); pasangCari($("cari-input-laci"), null);
  window.addEventListener("hashchange", () => render(true));

  // ---------- mulai ----------
  (async () => {
    await muatBahasa("id");
    pasangIkon();
    // sama dengan i18n.js aplikasi: nilai mentah ("id"), bukan JSON
    let tersimpan = ""; try { tersimpan = localStorage.getItem(KUNCI_BAHASA) || ""; } catch (e) { /* tanpa penyimpanan */ }
    const sah = S.bahasa.map((x) => x[0]), dari = (navigator.language || "id").slice(0, 2).toLowerCase();
    const pilih = typeof tersimpan === "string" && sah.includes(tersimpan) ? tersimpan : (sah.includes(dari) ? dari : "id");
    await gantiBahasa(pilih, true, "");
  })();
})();

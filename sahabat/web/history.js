// Panel Riwayat: daftar kejadian dan pemutar klip bukti. Keadaan ringkas (jumlah kejadian, simpan klip)
// datang dari app.js lewat peristiwa "sahabat-riwayat"; daftar lengkap diambil dari /api/riwayat saat panel dibuka.
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const dialog = $("history-dialog");
  const JENIS = { jatuh: "Jatuh", kekerasan: "Indikasi kekerasan", kata_kasar: "Kata kasar / bullying verbal", suara_darurat: "Suara darurat", kerumunan: "Kerumunan mencurigakan", terlewat: "Kejadian terlewat (ditandai guru)" };
  const MODE = { full: "seluruh badan", upper: "setengah badan" };
  const SUMBER = { model: "kamera", aturan: "kamera", keluar_gambar: "kamera (keluar gambar)", suara: "mikrofon (suara tidak direkam)", guru: "ditandai guru", ai: "Pemeriksa (memeriksa kamera)" };
  const EKSTRA = { ruview: "RuView", suara: "suara" };
  // "aturan+ruview+suara" -> "kamera + RuView + suara"; "ruview" saja = hanya sensor WiFi, kamera tidak setuju
  function sumberLabel(s) {
    if (!s) return "";
    const [base, ...extra] = s.split("+");
    if (base === "ruview") return "hanya RuView (kamera tidak setuju)";
    return "sumber: " + [SUMBER[base] || base, ...extra.map((e) => EKSTRA[e] || e)].join(" + ");
  }
  const ARTI_AI = { kekerasan: "kekerasan", bukan: "bukan kekerasan", tidak_yakin: "ragu", galat: "gagal", kerumunan: "kerumunan mencurigakan" };
  function aiLabel(ai) {
    if (!ai) return "";
    const base = "Pemeriksa: " + (ARTI_AI[ai.kejadian] || ai.kejadian) + (ai.keyakinan ? " (" + ai.keyakinan + ")" : "");
    return ai.diredam ? base + " · DIREDAM, alarm tidak berbunyi" : (ai.waktu_habis ? base + " · terlambat" : base);
  }
  const TANDA = { benar: "Kejadian benar", keliru: "Alarm keliru", tindak: "Perlu tindak lanjut" };

  let seenSeq = null;      // jumlah kejadian saat panel terakhir dibuka (atau saat halaman dimuat)
  let lastSeq = 0;
  let keepClips = true;
  let days = 7;
  let items = [];
  let playing = null;      // kejadian yang klipnya sedang tampil
  let refreshTimer = null;
  let cameras = "";        // daftar kamera Mode CCTV terakhir (untuk pilihan saring)

  function updateBadge() {
    const n = seenSeq === null ? 0 : Math.max(0, lastSeq - seenSeq);
    $("history-count").textContent = n;
    $("history-count").hidden = n === 0;
  }

  function updateToggle() {
    $("clips-toggle").textContent = "Simpan klip: " + (keepClips ? "hidup" : "mati");
    $("clips-toggle").dataset.on = keepClips ? "1" : "0";
    $("history-note").textContent = keepClips
      ? `Klip disimpan ${window.SahabatLokasiKlip || "hanya di laptop ini"} dan terhapus otomatis setelah ${days} hari.`
      : "Klip tidak disimpan. Kejadian tetap dicatat tanpa video.";
  }

  function when(epoch) {
    const d = new Date(epoch * 1000);
    const time = d.toLocaleTimeString("id-ID", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
    const today = new Date();
    if (d.toDateString() === today.toDateString()) return time;
    return d.toLocaleDateString("id-ID", { day: "numeric", month: "short" }) + " " + time;
  }

  function describe(it) {
    const parts = [JENIS[it.jenis] || it.jenis, it.kamera_nama, when(it.waktu)].filter(Boolean);
    if (MODE[it.mode]) parts.push(MODE[it.mode]);
    return parts.join(" · ");
  }

  function renderList() {
    const list = $("history-list");
    list.textContent = "";
    $("history-empty").hidden = items.length > 0;
    for (const it of items) {
      const li = document.createElement("li");
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "history-item";
      btn.dataset.jenis = it.jenis;
      if (playing && playing.id === it.id) btn.classList.add("active");
      const title = document.createElement("span");
      title.className = "history-title";
      title.textContent = JENIS[it.jenis] || it.jenis;
      const meta = document.createElement("span");
      meta.className = "history-meta";
      const clip = it.klip ? "klip tersedia" : (it.menyimpan ? "menyimpan klip…" : "tanpa klip");
      const dikenali = it.dikenali && it.dikenali.length ? "Terlihat: " + it.dikenali.join(", ") : "";
      meta.textContent = [it.kamera_nama, when(it.waktu), MODE[it.mode], sumberLabel(it.sumber), aiLabel(it.ai), dikenali, clip].filter(Boolean).join(" · ");
      if (it.ai && it.ai.alasan) btn.title = it.ai.alasan;
      btn.append(title, meta);
      if (it.tanda) {
        const badge = document.createElement("span");
        badge.className = "history-badge";
        badge.dataset.tanda = it.tanda;
        badge.textContent = TANDA[it.tanda] || it.tanda;
        title.append(badge);
      }
      btn.disabled = !it.klip;
      btn.addEventListener("click", () => play(it));
      li.append(btn);
      list.append(li);
    }
  }

  function load() {
    const filter = $("history-kamera").hidden ? "" : $("history-kamera").value;
    const url = "/api/riwayat" + (filter ? "?kamera=" + encodeURIComponent(filter) : "");
    const polaUrl = "/api/riwayat/pola" + (filter ? "?kamera=" + encodeURIComponent(filter) : "");
    fetch(polaUrl, { cache: "no-store" })
      .then((r) => r.json())
      .then((p) => { $("history-pola").textContent = p.ok && p.teks ? p.teks.join(" ") : ""; })
      .catch(() => { $("history-pola").textContent = ""; });
    return fetch(url, { cache: "no-store" })
      .then((r) => r.json())
      .then((r) => {
        items = r.kejadian || [];
        keepClips = !!r.simpan_klip;
        const s = r.ringkasan;
        $("history-summary").textContent = s && items.length
          ? `Tindak lanjut: ${s.benar} kejadian benar · ${s.keliru} alarm keliru · ${s.tindak} perlu tindak lanjut · ${s.belum} belum ditandai`
          : "";
        if (r.hari) days = r.hari;
        if (typeof r.sebelum === "number") window.SahabatRiwayatSebelum = r.sebelum;
        updateToggle();
        renderList();
        clearTimeout(refreshTimer);
        if (dialog.open && items.some((it) => it.menyimpan)) refreshTimer = setTimeout(load, 1500);
      })
      .catch(() => {});
  }

  // Klip lain dibuka dari pemutar ("Kamera lain"): judul dan sorotan daftar ikut kejadian itu.
  document.addEventListener("sahabat-insp-item", (ev) => {
    const it = ev.detail;
    if (!it || !playing || playing.id === it.id) return;
    playing = items.find((x) => x.id === it.id) || it;
    $("history-caption").textContent = describe(playing);
    renderList();
  });

  function play(it) {
    playing = it;
    $("history-caption").textContent = describe(it);
    window.SahabatInspeksi.open(it);
    renderList();
  }

  function stopPlayer() {
    window.SahabatInspeksi.close();
    playing = null;
    $("history-caption").textContent = "Pilih kejadian untuk memutar klip buktinya.";
  }

  document.addEventListener("sahabat-riwayat-ubah", () => load());

  document.addEventListener("sahabat-riwayat", (ev) => {
    const r = ev.detail;
    if (seenSeq === null || dialog.open) seenSeq = r.seq;   // angka di tombol: kejadian yang belum dilihat sejak
                                                         // halaman dimuat atau panel terakhir dibuka
    const changed = r.seq !== lastSeq;
    lastSeq = r.seq;
    keepClips = !!r.klip;
    $("history").hidden = false;
    updateBadge();
    updateToggle();
    if (dialog.open && changed) load();
  });

  $("history").addEventListener("click", () => {
    seenSeq = lastSeq;
    updateBadge();
    stopPlayer();
    load().then(() => {
      const first = items.find((it) => it.klip);
      if (first) play(first);
    });
    dialog.showModal();
  });

  document.addEventListener("sahabat-cctv", (ev) => {
    const list = ev.detail.cctv ? ev.detail.cctv.kamera : [];
    const key = list.map((k) => k.id + ":" + k.nama).join("|");
    if (key === cameras) return;
    cameras = key;
    const select = $("history-kamera");
    const keep = select.value;
    select.textContent = "";
    select.add(new Option("Semua kamera", ""));
    list.forEach((k) => select.add(new Option(k.nama, k.id)));
    select.value = list.some((k) => k.id === keep) ? keep : "";
    select.hidden = list.length === 0;
  });
  $("history-kamera").addEventListener("change", () => { stopPlayer(); load(); });

  $("history-close").addEventListener("click", () => dialog.close());
  dialog.addEventListener("close", () => { clearTimeout(refreshTimer); stopPlayer(); });

  $("clips-toggle").addEventListener("click", () => {
    fetch("/api/riwayat/klip", { method: "POST", headers: { "Content-Type": "application/json" },
                                 body: JSON.stringify({ on: !keepClips }) })
      .then((r) => r.json())
      .then((r) => { if (r.ok) { keepClips = r.on; updateToggle(); } })
      .catch(() => {});
  });
})();

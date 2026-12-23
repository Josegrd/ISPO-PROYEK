// Panel pemeriksa: status verifikasi pemeriksa, pilihan mode, pemeriksaan keselamatan peredaman (disilangperiksa dengan tanda guru), dan
// pendapat terbaru. Teks dari model ("alasan") tidak tepercaya: hanya lewat textContent, tidak pernah innerHTML.
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const dialog = $("ai-dialog");
  const ARTI = { kekerasan: "kekerasan", bukan: "bukan kekerasan", tidak_yakin: "ragu", galat: "gagal" };
  const JENIS = { jatuh: "Jatuh", kekerasan: "Indikasi kekerasan" };
  const TANDA = { benar: "guru: benar", keliru: "guru: keliru", tindak: "guru: perlu tindak lanjut" };
  let timer = null;

  function node(tag, text, cls) {
    const e = document.createElement(tag);
    if (text !== undefined) e.textContent = text;
    if (cls) e.className = cls;
    return e;
  }

  function renderSilang(r) {
    const box = $("ai-silang");
    box.textContent = "";
    if (!r.total) { box.append(node("p", "Belum ada pendapat pemeriksa yang tercatat.")); return; }
    box.append(node("p", `Pendapat pemeriksa: ${r.total} (kekerasan ${r.kekerasan}, bukan kekerasan ${r.bukan}, ragu ${r.ragu}, gagal ${r.galat})`
      + ` · diredam ${r.diredam} · terlambat ${r.waktu_habis}`));
    const s = r.silang;
    box.append(node("p", `Kejadian BENAR (tanda guru) yang diredam pemeriksa: ${s.nyata_diredam} dari ${s.nyata}`));
    box.append(node("p", `Alarm KELIRU (tanda guru) yang berhasil diredam: ${s.keliru_teredam} dari ${s.keliru}`));
    if (s.bahaya) box.append(node("p", "Ada kejadian benar yang diredam pemeriksa. Tinjau di Riwayat sebelum memakai mode redam.", "ai-warn"));
    if (s.cukup_data) {
      box.append(node("p", s.lolos_aturan
        ? "Aturan keputusan: LULUS (kejadian benar tetap berbunyi ≥ 95%, alarm keliru teredam ≥ 50%)."
        : "Aturan keputusan: BELUM LULUS. Jangan pakai mode redam.", s.lolos_aturan ? "ai-ok" : "ai-warn"));
    } else {
      box.append(node("p", `Belum bisa dinilai: butuh paling sedikit ${s.min_bertanda} kejadian bertanda guru (benar + keliru, keduanya ada). Sekarang ${s.nyata + s.keliru}.`));
    }
  }

  function renderList(r) {
    const list = $("ai-list");
    list.textContent = "";
    $("ai-empty").hidden = r.terbaru.length > 0;
    for (const it of r.terbaru) {
      const li = node("li", undefined, "ai-item");
      li.dataset.diredam = it.ai.diredam ? "1" : "0";
      const when = new Date(it.waktu * 1000).toLocaleTimeString("id-ID", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
      li.append(node("div", [JENIS[it.jenis] || it.jenis, it.kamera_nama, when].filter(Boolean).join(" · "), "ai-item-title"));
      const verdict = "Pemeriksa: " + (ARTI[it.ai.kejadian] || it.ai.kejadian) + (it.ai.keyakinan ? " (" + it.ai.keyakinan + ")" : "");
      const line = node("div", verdict, "ai-item-verdict");
      if (it.ai.diredam) line.append(node("span", "DIREDAM", "ai-badge"));
      if (it.ai.waktu_habis) line.append(node("span", "terlambat", "ai-badge ai-badge-soft"));
      if (it.tanda) line.append(node("span", TANDA[it.tanda] || it.tanda, "ai-badge ai-badge-soft"));
      li.append(line);
      if (it.ai.alasan) li.append(node("div", it.ai.alasan, "ai-item-reason"));
      list.append(li);
    }
  }

  function render(d) {
    const on = !!d.aktif;
    $("ai-status").textContent = on ? `Pemeriksa AKTIF · model ${d.status.model} · mode ${d.status.mode}` : "Pemeriksa MATI";
    $("ai-status").dataset.on = on ? "1" : "0";
    $("ai-detail").textContent = on
      ? `Panggilan hari ini: ${d.status.panggilan_hari} · sedang diperiksa: ${d.status.menunggu}`
        + (d.batas.ambang !== null ? ` · tenggat ${d.batas.tunggu_s} dtk · ambang meredam ${d.batas.ambang}` : "")
        + (d.status.mati_s > 0 ? ` · DIMATIKAN SEMENTARA (${d.status.mati_s} dtk) karena gagal beruntun` : "")
      : "";
    $("ai-help").hidden = on;
    $("ai-mode-box").hidden = !on;
    if (on) $("ai-mode-" + d.status.mode).checked = true;
    renderSilang(d.ringkas);
    renderList(d.ringkas);
  }

  async function load() {
    try {
      const r = await fetch("/api/ai", { cache: "no-store" });
      render(await r.json());
    } catch (e) {
      $("ai-status").textContent = "Tidak bisa membaca status pemeriksa.";
    }
  }

  async function apply() {
    const mode = $("ai-mode-redam").checked ? "redam" : "anotasi";
    const msg = $("ai-msg");
    try {
      const r = await fetch("/api/ai/mode", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode, setuju: $("ai-setuju").checked }) });
      const body = await r.json();
      msg.textContent = body.ok ? "Mode diganti: " + body.mode + "." : (body.error || "Gagal mengganti mode.");
      if (body.ok) { $("ai-setuju").checked = false; load(); }
    } catch (e) {
      msg.textContent = "Gagal mengganti mode.";
    }
  }

  $("ai").addEventListener("click", () => { $("ai-msg").textContent = ""; dialog.showModal(); load(); timer = setInterval(load, 3000); });
  $("ai-close").addEventListener("click", () => dialog.close());
  dialog.addEventListener("close", () => { clearInterval(timer); timer = null; });
  $("ai-apply").addEventListener("click", apply);
  window.SahabatAI = { render };
})();

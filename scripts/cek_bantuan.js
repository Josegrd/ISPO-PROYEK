// Memeriksa Pusat Bantuan: struktur.js dan isi-<bahasa>.js harus selaras (jumlah langkah, gambar, kuis, FAQ, kamus). Pakai:  node scripts/cek_bantuan.js cloud/web/bantuan
// Dipanggil oleh tests/test_bantuan.py (dilewati bila node tidak ada).
const fs = require("fs"), vm = require("vm"), path = require("path");
const dir = process.argv[2];
const ctx = { window: {} }; vm.createContext(ctx);
for (const f of ["ikon.js", "struktur.js", "isi-id.js", "isi-en.js", "isi-zh.js", "isi-th.js"]) vm.runInContext(fs.readFileSync(path.join(dir, f), "utf8"), ctx, { filename: f });
const IKON = ctx.window.BANTUAN_IKON || {}, S = ctx.window.BANTUAN_STRUKTUR, I = ctx.window.BANTUAN_ISI, err = [];
const L = ["id", "en", "zh", "th"];
for (const l of L) if (!I[l]) err.push("bahasa hilang: " + l);
const ids = Object.keys(S.artikel);
for (const k of S.kategori) for (const a of k.artikel) if (!S.artikel[a]) err.push("kategori menunjuk artikel tak ada: " + a);
for (const l of L) {
  const d = I[l];
  const tk = Object.keys(I.id.t), tl = Object.keys(d.t);
  for (const k of tk) if (!(k in d.t)) err.push(`${l}: t.${k} hilang`);
  for (const k of tl) if (!(k in I.id.t)) err.push(`${l}: t.${k} berlebih`);
  for (const k of S.kategori) if (!d.kat[k.id] || d.kat[k.id].length !== 2) err.push(`${l}: kat.${k.id}`);
  for (const id of ids) {
    const a = d.art[id], r = I.id.art[id], m = S.artikel[id];
    if (!a) { err.push(`${l}: artikel ${id} hilang`); continue; }
    if (a.s.length !== r.s.length) err.push(`${l}: ${id} langkah ${a.s.length} != id ${r.s.length}`);
    a.s.forEach((s, i) => { if (!s[0] || !s[1]) err.push(`${l}: ${id}[${i}] judul/isi kosong`); });
    for (const i of Object.keys(m.gambar || {})) { if (+i >= a.s.length) err.push(`${l}: ${id} gambar langkah ${i} di luar`); const f = m.gambar[i]; if (!d.g[f]) err.push(`${l}: g.${f} hilang`); if (!fs.existsSync(path.join(dir, "gambar", f + ".jpg"))) err.push(`berkas gambar ${f}.jpg tak ada`); }
    for (const i of Object.keys(m.kode || {})) if (+i >= a.s.length) err.push(`${l}: ${id} kode langkah ${i} di luar`);
    if (m.kuis) { const q = d.kuis[id]; if (!q) err.push(`${l}: kuis ${id} hilang`); else if (m.kuis.benar >= q.o.length || q.o.length !== I.id.kuis[id].o.length) err.push(`${l}: kuis ${id} opsi`); }
  }
  if (d.pita.length !== I.id.pita.length) err.push(`${l}: pita`);
  if (d.peta.length !== I.id.peta.length) err.push(`${l}: peta`);
  if (d.masalah.length !== I.id.masalah.length) err.push(`${l}: masalah ${d.masalah.length} != ${I.id.masalah.length}`);
  d.masalah.forEach((m, i) => { if (m.k !== I.id.masalah[i].k) err.push(`${l}: masalah[${i}] tag berbeda`); });
  if (d.kamus.length !== I.id.kamus.length) err.push(`${l}: kamus ${d.kamus.length} != ${I.id.kamus.length}`);
  for (const [i, j] of S.jalur.entries()) if (!d.t.jalur[i]) err.push(`${l}: jalur ${i}`);
  for (const c of d.t.chips) { const m = /#\/a\/(.+)/.exec(c[1]); if (m && !S.artikel[m[1]]) err.push(`${l}: chip -> ${m[1]}`); }
}
for (const [id, arr] of Object.entries(S.lanjut)) for (const x of arr) if (!S.artikel[x]) err.push(`lanjut ${id} -> ${x}`);

// ikon: setiap nama yang dirujuk (struktur, chips, peta, kamus, kode, HTML) harus ada di ikon.js; emoji tidak boleh ada di berkas Pusat Bantuan
const pakai = new Set(S.kategori.map((k) => k.ikon).concat(S.jalur.map((j) => j[0])));
for (const l of L) { I[l].t.chips.forEach((c) => c[2] && pakai.add(c[2])); I[l].peta.forEach((p) => pakai.add(p.e)); I[l].kamus.forEach((k) => pakai.add(k[1])); }
const kode = fs.readFileSync(path.join(dir, "bantuan.js"), "utf8") + fs.readFileSync(path.join(dir, "index.html"), "utf8");
for (const m of kode.matchAll(/ikon\("([a-z0-9-]+)"/g)) pakai.add(m[1]);
for (const m of kode.matchAll(/data-ikon="([a-z0-9-]+)"/g)) pakai.add(m[1]);
for (const n of pakai) if (!IKON[n]) err.push(`ikon tidak ada di ikon.js: ${n}`);
const EMOJI = /[\u{1F000}-\u{1FAFF}\u{2600}-\u{27BF}\u{2B50}\u{23F0}-\u{23FF}\u{FE0F}]/u;
for (const f of fs.readdirSync(dir)) if (/\.(js|css|html)$/.test(f) && EMOJI.test(fs.readFileSync(path.join(dir, f), "utf8"))) err.push(`emoji di ${f}`);
const total = L.map((l) => `${l}: ${ids.reduce((n, id) => n + I[l].art[id].s.length, 0)} langkah`).join(", ");
console.log(err.length ? "GAGAL:\n" + err.join("\n") : "OK semua bahasa selaras. " + total + `; ${pakai.size} ikon dipakai; ${ids.length} artikel; ${Object.values(S.artikel).filter((a) => a.gambar).length} artikel bergambar`);
process.exit(err.length ? 1 : 0);

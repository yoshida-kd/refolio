// The PDF engine of the viewer: PDFium (WebAssembly, pdfium-lib's build) in a worker.
//
// engine.js starts it from a blob that is pdfium/pdfium.esm.js (its `export default` taken off) followed by this file,
// so PDFiumModule is defined above. The page sends the wasm's bytes and, when a PDF has fonts that are not embedded,
// the Japanese font: nothing here fetches.
//
// A PDF comes whole ({data}) or as a size only ({size}): then PDFium reads it through a custom file whose bytes come
// from the extension host in 16 KB blocks. A read of bytes not yet here does not wait (PDFium reads synchronously):
// it is noted, the call fails or gets zeros, the blocks are asked for, and the whole step (open, or one page's work) is
// done again on a freshly opened document once they come. Failing a small read is safe; failing a stream's read traps
// this build, so a large read gets zeros instead (the step is thrown away anyway). Measured on an 838 MB scan: open in
// 3 round trips, a page in 1-4 (docs/PLAN.md "ビューアを PDFium（WASM）へ").
/* global PDFiumModule */

const BLOCK = 16384;
const SMALL = 4096;              // reads up to this size fail when bytes are missing; larger ones get zeros
const CACHE_BYTES = 256e6;       // blocks kept for a PDF read in parts (least recently used go first)
const FPDF_ERR_PASSWORD = 4;

let M = null;                    // the Emscripten module
let fontsReady = false;          // the library was started with the Japanese font in /fonts
let doc = 0;                     // FPDF_DOCUMENT of the current PDF (reopened after missing bytes)
let cur = null;                  // { gen, size, data?, ptr?, blocks, missed, password, pages }
let busy = Promise.resolve();    // one step at a time
const waiting = new Map();       // block index -> [resolve] while asked for
const cancelled = new Set();

const heap = () => M.HEAPU8;
const f32 = (p) => new Float32Array(M.HEAPU8.buffer, p, 1)[0];
const f64 = (p) => new Float64Array(M.HEAPU8.buffer, p, 1)[0];
const i32 = (p) => new Int32Array(M.HEAPU8.buffer, p, 1)[0];
function alloc(n) { const p = M._malloc(n); heap().fill(0, p, p + n); return p; }
function cstr(s) { const b = new TextEncoder().encode(s + '\0'); const p = M._malloc(b.length); heap().set(b, p); return p; }
function utf16(p, bytes) {
  const n = Math.max(0, bytes / 2 - 1);                       // without the closing 0
  return n ? String.fromCharCode(...new Uint16Array(M.HEAPU8.buffer.slice(p, p + n * 2))) : '';
}
// a UTF-16 string from a PDFium "ask for the length, then fill" function
function text16(get) {
  const n = get(0, 0);
  if (n <= 2) return '';
  const p = M._malloc(n);
  try { get(p, n); return utf16(p, n); } finally { M._free(p); }
}

function start(fonts) {
  // FPDF_LIBRARY_CONFIG version 2: { version, m_pUserFontPaths, m_pIsolate, m_v8EmbedderSlot }
  const cfg = alloc(24);
  M.HEAP32[cfg >> 2] = 2;
  if (fonts) {
    const paths = alloc(8);
    M.HEAP32[paths >> 2] = cstr('/fonts');
    M.HEAP32[(cfg + 4) >> 2] = paths;
  }
  M._FPDF_InitLibraryWithConfig(cfg);
}

// ---- the custom file
let access = 0;
function getBlock(_param, pos, buf, n) {
  const c = cur;
  pos >>>= 0; n >>>= 0;
  const a = Math.floor(pos / BLOCK), b = Math.floor((pos + n - 1) / BLOCK);
  let ok = true;
  for (let k = a; k <= b; k++) {
    if (!c.blocks.has(k)) { c.missed.add(k); ok = false; }
  }
  if (!ok) {
    if (n <= SMALL) return 0;
    heap().fill(0, buf, buf + n);
    return 1;
  }
  let at = buf;
  for (let k = a; k <= b; k++) {
    const blk = c.blocks.get(k);
    c.blocks.delete(k); c.blocks.set(k, blk);                // most recently used last
    const s = Math.max(pos, k * BLOCK) - k * BLOCK, e = Math.min(pos + n, k * BLOCK + blk.length) - k * BLOCK;
    heap().set(blk.subarray(s, e), at);
    at += e - s;
  }
  return 1;
}

function fetchMissed() {
  const c = cur;
  const want = [...c.missed].filter((k) => !c.blocks.has(k)).sort((x, y) => x - y);
  c.missed = new Set();
  if (!want.length) return Promise.resolve();
  // ranges of consecutive blocks
  const ranges = [];
  for (const k of want) {
    const last = ranges[ranges.length - 1];
    if (last && k - last[1] <= 4) last[1] = k + 1; else ranges.push([k, k + 1]);   // small gaps: one read
  }
  const done = want.map((k) => new Promise((r) => {
    if (!waiting.has(k)) waiting.set(k, []);
    waiting.get(k).push(r);
  }));
  self.postMessage({ type: 'read', gen: c.gen,
    ranges: ranges.map(([x, y]) => [x * BLOCK, Math.min(c.size, y * BLOCK) - x * BLOCK]) });
  return Promise.all(done);
}

function received(m) {
  const c = cur;
  if (!c || m.gen !== c.gen || !m.data) return;
  const data = m.data instanceof Uint8Array ? m.data : new Uint8Array(m.data);
  for (let off = 0; off < data.length; off += BLOCK) {
    const k = (m.offset + off) / BLOCK;
    c.blocks.set(k, data.subarray(off, Math.min(data.length, off + BLOCK)));
    c.bytes += Math.min(BLOCK, data.length - off);
    (waiting.get(k) || []).forEach((r) => r());
    waiting.delete(k);
  }
  // keep the cache bounded (a big scan read page after page)
  for (const k of c.blocks.keys()) {
    if (c.bytes <= CACHE_BYTES) break;
    c.bytes -= c.blocks.get(k).length;
    c.blocks.delete(k);
  }
}

function closeDoc() {
  if (doc) { M._FPDF_CloseDocument(doc); doc = 0; }
}

function openDoc() {
  const c = cur;
  const pw = c.password ? cstr(c.password) : 0;
  try {
    if (c.ptr) return M._FPDF_LoadMemDocument64(c.ptr, c.data.length, pw);
    return M._FPDF_LoadCustomDocument(access, pw);
  } finally { if (pw) M._free(pw); }
}

// Run fn(doc) until it ran with every byte it read present. fn must not keep handles between tries.
async function withDoc(fn) {
  const c = cur;
  for (let tries = 0; ; tries++) {
    if (cur !== c) throw new Error('replaced');
    if (c.dead) throw new Error(c.dead);
    if (!doc) {
      c.missed = new Set();
      doc = openDoc();
      if (!doc && !c.missed.size) {
        const err = M._FPDF_GetLastError();
        throw Object.assign(new Error('open failed: ' + err), { code: err });
      }
      if (c.missed.size) { closeDoc(); await fetchMissed(); continue; }
    }
    c.missed = new Set();
    const out = fn(doc);
    if (!c.missed.size) return out;
    if (tries > 200) throw new Error('too many reads');
    closeDoc();                                    // objects parsed from missing bytes stay in the document: reopen
    await fetchMissed();
  }
}

// ---- what the page asks
function pageSizes(d) {
  const n = M._FPDF_GetPageCount(d);
  const p = alloc(8);
  const sizes = [];
  for (let i = 0; i < n; i++) {
    M._FPDF_GetPageSizeByIndexF(d, i, p);
    sizes.push([f32(p), f32(p + 4)]);
  }
  M._free(p);
  return sizes;
}

function labels(d, n) {
  const out = [];
  let any = false;
  for (let i = 0; i < n; i++) {
    const s = text16((p, len) => M._FPDF_GetPageLabel(d, i, p, len));
    if (s) any = true;
    out.push(s || String(i + 1));
  }
  return any ? out : null;
}

// a page point (PDF units) as fractions of the shown page (rotation included)
function toFrac(page, w, h, x, y) {
  const ox = alloc(8);
  const K = 10000;
  M._FPDF_PageToDevice(page, 0, 0, K, K, 0, x, y, ox, ox + 4);
  const r = [i32(ox) / K, i32(ox + 4) / K];
  M._free(ox);
  return r;
}

// a destination: { page, y } (y a fraction from the top of the page, or null)
function dest(d, dst) {
  if (!dst) return null;
  const page = M._FPDFDest_GetDestPageIndex(d, dst);
  if (page < 0) return null;
  const b = alloc(24);                             // hasX, hasY, hasZoom (FPDF_BOOL), x, y, zoom (FS_FLOAT)
  let y = null;
  if (M._FPDFDest_GetLocationInPage(dst, b, b + 4, b + 8, b + 12, b + 16, b + 20) && i32(b + 4)) {
    const pg = M._FPDF_LoadPage(d, page);
    if (pg) {
      y = toFrac(pg, 0, 0, i32(b) ? f32(b + 12) : 0, f32(b + 16))[1];
      M._FPDF_ClosePage(pg);
    }
  }
  M._free(b);
  return { page, y };
}

function actionDest(d, action) {
  if (!action) return null;
  const type = M._FPDFAction_GetType(action);
  if (type === 1) return { dest: dest(d, M._FPDFAction_GetDest(d, action)) };          // PDFACTION_GOTO
  if (type === 3) {                                                                     // PDFACTION_URI
    const n = M._FPDFAction_GetURIPath(d, action, 0, 0);
    if (n <= 1) return null;
    const p = M._malloc(n);
    M._FPDFAction_GetURIPath(d, action, p, n);
    const url = new TextDecoder().decode(M.HEAPU8.slice(p, p + n - 1));
    M._free(p);
    return { url };
  }
  return null;
}

function outline(d) {
  let count = 0;
  const walk = (parent, depth) => {
    const out = [];
    for (let b = M._FPDFBookmark_GetFirstChild(d, parent); b && count < 5000 && depth < 32;
         b = M._FPDFBookmark_GetNextSibling(d, b)) {
      count++;
      const title = text16((p, n) => M._FPDFBookmark_GetTitle(b, p, n));
      const dst = M._FPDFBookmark_GetDest(d, b);
      const go = dst ? { dest: dest(d, dst) } : actionDest(d, M._FPDFBookmark_GetAction(b));
      out.push({ title, dest: go && go.dest || null, url: go && go.url || null, items: walk(b, depth + 1) });
    }
    return out;
  };
  return walk(0, 0);
}

function links(d, index) {
  const page = M._FPDF_LoadPage(d, index);
  if (!page) return [];
  const out = [];
  const pos = alloc(4), link = alloc(4), r = alloc(16);
  while (M._FPDFLink_Enumerate(page, pos, link)) {
    const l = i32(link);
    if (!M._FPDFLink_GetAnnotRect(l, r)) continue;
    const dst = M._FPDFLink_GetDest(d, l);
    const go = dst ? { dest: dest(d, dst) } : actionDest(d, M._FPDFLink_GetAction(l));
    if (!go || (!go.url && !go.dest)) continue;
    const [x1, y1] = toFrac(page, 0, 0, f32(r), f32(r + 4));
    const [x2, y2] = toFrac(page, 0, 0, f32(r + 8), f32(r + 12));
    out.push({ x: Math.min(x1, x2), y: Math.min(y1, y2), w: Math.abs(x2 - x1), h: Math.abs(y2 - y1), ...go });
  }
  M._free(pos); M._free(link); M._free(r);
  M._FPDF_ClosePage(page);
  return out;
}

// The page's text as runs (a line or a part of one), each with its box as fractions of the page and its direction:
// what a text layer needs (spans the user selects, copies and finds with Ctrl+F).
function text(d, index) {
  const page = M._FPDF_LoadPage(d, index);
  if (!page) return [];
  const tp = M._FPDFText_LoadPage(page);
  const runs = [];
  if (tp) {
    const n = M._FPDFText_CountChars(tp);
    const r = alloc(16);
    let run = null;
    const end = () => { if (run && run.s.trim()) runs.push(run); run = null; };
    for (let i = 0; i < n; i++) {
      const u = M._FPDFText_GetUnicode(tp, i);
      if (M._FPDFText_IsGenerated(tp, i) === 1 && (u === 13 || u === 10)) { end(); continue; }
      if (u === 13 || u === 10 || u === 0xfffe || u === 2) { end(); continue; }
      if (!M._FPDFText_GetLooseCharBox(tp, i, r)) continue;    // FS_RECTF left, top, right, bottom
      const [ax, ay] = toFrac(page, 0, 0, f32(r), f32(r + 4));
      const [bx, by] = toFrac(page, 0, 0, f32(r + 8), f32(r + 12));
      const c = { x0: Math.min(ax, bx), y0: Math.min(ay, by), x1: Math.max(ax, bx), y1: Math.max(ay, by) };
      const ch = String.fromCodePoint(u);
      if (u === 32 && run) { run.s += ' '; run.at.push(null); continue; }
      if (u === 32) continue;
      if (run && joins(run, c)) {
        run.s += ch;
        run.at.push(c);
        for (let k = 1; k < ch.length; k++) run.at.push(null);   // a surrogate pair: one place for both halves
        run.x0 = Math.min(run.x0, c.x0); run.y0 = Math.min(run.y0, c.y0);
        run.x1 = Math.max(run.x1, c.x1); run.y1 = Math.max(run.y1, c.y1);
        run.last = c;
        continue;
      }
      end();
      run = { s: ch, ...c, last: c, v: null, at: [c] };
      for (let k = 1; k < ch.length; k++) run.at.push(null);
    }
    end();
    M._free(r);
    M._FPDFText_ClosePage(tp);
  }
  M._FPDF_ClosePage(page);
  // p: where each UTF-16 unit's glyph starts along the line (x, or y when vertical; null for a space or a pair's 2nd half)
  return runs.map((q) => {
    const s = q.s.replace(/ +$/, '');
    return { s, x: q.x0, y: q.y0, w: q.x1 - q.x0, h: q.y1 - q.y0, v: !!q.v,
             p: q.at.slice(0, s.length).map((c) => (c ? (q.v ? c.y0 : c.x0) : null)) };
  });
}

// does character c continue the run (the next glyph on the same line, across or down)?
function joins(run, c) {
  const p = run.last;
  const ph = p.y1 - p.y0, pw = p.x1 - p.x0, ch = c.y1 - c.y0, cw = c.x1 - c.x0;
  const vOverlap = Math.min(p.y1, c.y1) - Math.max(p.y0, c.y0);
  const hOverlap = Math.min(p.x1, c.x1) - Math.max(p.x0, c.x0);
  const across = vOverlap > 0.5 * Math.min(ph, ch) && c.x0 > p.x0 && c.x0 - p.x1 < 1.5 * Math.max(ph, ch);
  const down = hOverlap > 0.5 * Math.min(pw, cw) && c.y0 > p.y0 && c.y0 - p.y1 < 1.5 * Math.max(pw, cw);
  if (run.v === null) {
    if (across && !down) { run.v = false; return true; }
    if (down && !across) { run.v = true; return true; }
    if (across) { run.v = false; return true; }
    return false;
  }
  return run.v ? down : across;
}

function render(d, index, w, h) {
  const page = M._FPDF_LoadPage(d, index);
  if (!page) throw new Error('page ' + index);
  const bmp = M._FPDFBitmap_Create(w, h, 0);
  if (!bmp) { M._FPDF_ClosePage(page); throw new Error('no memory for ' + w + 'x' + h); }
  M._FPDFBitmap_FillRect(bmp, 0, 0, w, h, 0xFFFFFFFF);
  // FPDF_ANNOT 0x01 | FPDF_REVERSE_BYTE_ORDER 0x10 (RGBA for ImageData)
  M._FPDF_RenderPageBitmap(bmp, page, 0, 0, w, h, 0, 0x01 | 0x10);
  let out = null;
  if (!cur.missed.size) {
    const ptr = M._FPDFBitmap_GetBuffer(bmp), stride = M._FPDFBitmap_GetStride(bmp);
    out = new Uint8ClampedArray(w * h * 4);
    const src = M.HEAPU8;
    if (stride === w * 4) out.set(src.subarray(ptr, ptr + w * h * 4));
    else for (let y = 0; y < h; y++) out.set(src.subarray(ptr + y * stride, ptr + y * stride + w * 4), y * w * 4);
    for (let i = 3; i < out.length; i += 4) out[i] = 255;          // the bitmap without alpha leaves it unset
  }
  M._FPDFBitmap_Destroy(bmp);
  M._FPDF_ClosePage(page);
  return out;
}

// Are there fonts the PDF does not embed? Then the page sends the Japanese font (PDFium in WASM sees no system fonts).
function needsFonts(d, index) {
  const page = M._FPDF_LoadPage(d, index);
  if (!page) return false;
  let need = false;
  const n = M._FPDFPage_CountObjects(page);
  for (let i = 0; i < n && !need; i++) {
    const o = M._FPDFPage_GetObject(page, i);
    if (M._FPDFPageObj_GetType(o) !== 1) continue;                 // FPDF_PAGEOBJ_TEXT
    const f = M._FPDFTextObj_GetFont(o);
    if (f && !M._FPDFFont_GetIsEmbedded(f)) need = true;
  }
  M._FPDF_ClosePage(page);
  return need;
}

// ---- messages
async function handle(m) {
  if (m.type === 'init') {
    M = await PDFiumModule({ wasmBinary: m.wasm });
    M.FS.mkdir('/fonts');
    start(false);
    access = alloc(12);                                            // FPDF_FILEACCESS { m_FileLen, m_GetBlock, m_Param }
    M.HEAP32[(access + 4) >> 2] = M.addFunction(getBlock, 'iiiii');
    return {};
  }
  if (m.type === 'fonts') {
    // restart the library with the font folder (documents are reopened on the next step)
    if (fontsReady) return {};
    m.fonts.forEach((f) => M.FS.writeFile('/fonts/' + f.name, new Uint8Array(f.data)));
    closeDoc();
    M._FPDF_DestroyLibrary();
    start(true);
    fontsReady = true;
    return {};
  }
  if (m.type === 'open') {
    closeDoc();
    if (cur && cur.ptr) M._free(cur.ptr);
    cancelled.clear();
    waiting.clear();
    cur = { gen: m.gen, size: m.data ? m.data.length : m.size, data: m.data || null, ptr: 0, blocks: new Map(),
            missed: new Set(), password: m.password || null, bytes: 0, checked: new Set(), dead: null };
    if (m.data) {
      cur.ptr = M._malloc(m.data.length);
      M.HEAPU8.set(m.data, cur.ptr);
    } else {
      M.HEAP32[access >> 2] = m.size;                                // unsigned long: files up to 4 GB
      // the tail (trailer, cross-reference) and the head come first, in one request
      [0, Math.floor((m.size - 1) / BLOCK)].forEach((k) => cur.missed.add(k));
      await fetchMissed();
    }
    try {
      const pages = await withDoc((d) => pageSizes(d));
      cur.pages = pages;
      return { pages };
    } catch (e) {
      if (e.code === FPDF_ERR_PASSWORD) return { password: true, incorrect: !!m.password };
      throw e;
    }
  }
  if (!cur || m.gen !== cur.gen) throw new Error('replaced');
  if (m.type === 'render') {
    if (cancelled.delete(m.id)) return { cancelled: true };
    if (!fontsReady && !cur.checked.has(m.page)) {
      cur.checked.add(m.page);
      if (await withDoc((d) => needsFonts(d, m.page))) return { fonts: true };   // the page sends the font, asks again
    }
    const pixels = await withDoc((d) => render(d, m.page, m.w, m.h));
    return { pixels, w: m.w, h: m.h, transfer: [pixels.buffer] };
  }
  if (m.type === 'text') return { runs: await withDoc((d) => text(d, m.page)) };
  if (m.type === 'links') return { links: await withDoc((d) => links(d, m.page)) };
  if (m.type === 'outline') return { items: await withDoc((d) => outline(d)) };
  if (m.type === 'labels') return { labels: await withDoc((d) => labels(d, cur.pages.length)) };
  throw new Error('unknown ' + m.type);
}

self.onmessage = (ev) => {
  const m = ev.data;
  if (m.type === 'bytes') { received(m); return; }
  if (m.type === 'cancel') { cancelled.add(m.id); return; }
  if (m.type === 'abort' && cur && m.gen === cur.gen) {                  // the host could not read: give up the PDF
    cur.dead = m.message || 'could not read the file';
    waiting.forEach((rs) => rs.forEach((r) => r()));
    waiting.clear();
    return;
  }
  busy = busy.then(() => handle(m)).then((r) => {
    const { transfer, ...out } = r || {};
    self.postMessage({ type: 'done', id: m.id, ...out }, transfer || []);
  }, (e) => {
    self.postMessage({ type: 'done', id: m.id, error: String(e && e.message || e), code: e && e.code });
  });
};

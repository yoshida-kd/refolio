// Octavo のプレビューの中身。pdf.js でページを canvas に描き、その上に
// 文字の層（選択・コピーできる。pdf.js の text layer）とリンクの層（目次・相互参照・
// URL）を重ねる。しおり（PDF のアウトライン）は ☰ から開く。
//
// 組み直すたびに PDF まるごとが送られてくるので、**スクロール位置を割合で
// 覚えておいて描き直したあとに戻す**。これをしないと1文字打って保存する
// たびに先頭へ跳ね、プレビューとして使いものにならない。
import * as pdfjs from './pdfjs/pdf.min.js';

// ワーカーは blob から起こす。webview の生成元（vscode-webview:）と、
// ファイルを配る生成元（…vscode-resource…）は別なので、後者の URL をそのまま
// `new Worker()` に渡すと生成元違いで作れない。取ってきて blob にすれば
// 同一生成元になる。pdf.worker.min.js は他を import しない1枚もの。
const workerUrl = new URL('./pdfjs/pdf.worker.min.js', import.meta.url).href;
const assets = new URL('./pdfjs/', import.meta.url).href;
try {
  const src = await (await fetch(workerUrl)).text();
  pdfjs.GlobalWorkerOptions.workerSrc =
    URL.createObjectURL(new Blob([src], { type: 'text/javascript' }));
} catch (e) {
  // 作れなくても pdf.js は本体スレッドで動く（遅いだけ）
  pdfjs.GlobalWorkerOptions.workerSrc = workerUrl;
}

// ワーカーは最初の PDF を待たずに起こしておく（1MB のスクリプトを読む分、最初のページが早く出る）。
// 読み直しのたびにも同じワーカーを使う
let worker = null;
try { worker = new pdfjs.PDFWorker(); } catch (e) { worker = null; }

const vscode = acquireVsCodeApi();
const view = document.getElementById('view');
const host = document.getElementById('pages-host');
const bar = document.getElementById('bar');
const label = document.getElementById('label');
const pagesLabel = document.getElementById('pages');
const message = document.getElementById('message');
const staleBar = document.getElementById('stale');
const staleText = document.getElementById('stale-text');
const staleRun = document.getElementById('stale-run');
const staleMark = document.getElementById('stale-mark');
const staleClose = document.getElementById('stale-close');
staleRun.onclick = () => vscode.postMessage({ type: 'runAnalysis' });
staleMark.onclick = () => vscode.postMessage({ type: 'markFresh' });
staleClose.onclick = () => vscode.postMessage({ type: 'dismissStale' });

let scale = -2;           // -2 = 自動、0 = 幅に合わせる、-1 = ページ全体を入れる、正の数 = その倍率
let doc = null;
let loading = null;       // doc の読み込みの仕事（捨てるときはこちらを destroy する。pdf.js 6 では doc に destroy がない）
let rendering = false;
let pending = null;       // 描いている最中に次の PDF が来たとき
let pendingLayout = false; // 描いている最中に倍率が変わったとき
// Octavo's preview: which source the panel shows ('state'), kept in the webview state with the scroll, so that the
// panel restored after a reload can be rebuilt by Octavo
let src = (vscode.getState() || {}).src;
let follow = true;        // 原稿のカーソルにスクロールを合わせるか（拡張機能が決める）
let pendingSync = null;   // 描いている最中に来た「ここへ」（描き終えてから合わせる）
const followBtn = document.getElementById('follow');
followBtn.onclick = () => vscode.postMessage({ type: 'toggleFollow' });

function b64(data) {
  const bin = atob(data);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

function ratio() {
  const max = view.scrollHeight - view.clientHeight;
  return max > 0 ? view.scrollTop / max : 0;
}

function restore(r) {
  const max = view.scrollHeight - view.clientHeight;
  view.scrollTop = max > 0 ? Math.round(r * max) : 0;
}

let pageBoxes = [];        // 描いたページの div（リンク先へ飛ぶときに使う）
let viewports = [];

// ページ内の点（PDF の座標）を、プレビューの縦位置にする
function scrollToPoint(index, x, y) {
  const box = pageBoxes[index];
  if (!box) return;
  let top = view.scrollTop + box.getBoundingClientRect().top - view.getBoundingClientRect().top - 8;
  if (typeof y === 'number' && viewports[index]) {
    top += viewports[index].convertToViewportPoint(x || 0, y)[1];
  }
  view.scrollTop = Math.max(0, top);
}

// PDF の行き先（名前か配列）へ飛ぶ
async function goTo(dest) {
  if (!doc || !dest) return;
  try {
    const explicit = typeof dest === 'string' ? await doc.getDestination(dest) : dest;
    if (!Array.isArray(explicit)) return;
    const ref = explicit[0];
    const index = typeof ref === 'number' ? ref : await doc.getPageIndex(ref);
    // [ref, {name: 'XYZ'}, left, top, zoom] のときだけ位置まで合わせる
    const kind = explicit[1] && explicit[1].name;
    if (kind === 'XYZ') scrollToPoint(index, explicit[2], explicit[3]);
    else scrollToPoint(index);
  } catch (e) { /* 行き先が読めなければ何もしない */ }
}

// リンクの層: 注釈のうちリンクだけを、透明な <a> にして重ねる。位置はページに対する割合（%）なので、
// 倍率を変えても作り直さずに使える
async function linkLayer(page) {
  const layer = document.createElement('div');
  layer.className = 'linkLayer';
  let annots = [];
  try { annots = await page.getAnnotations({ intent: 'display' }); } catch (e) { return layer; }
  const vp = page.getViewport({ scale: 1 });
  const pc = (v, of) => (v / of * 100) + '%';
  for (const a of annots) {
    if (a.subtype !== 'Link') continue;
    const [x1, y1, x2, y2] = vp.convertToViewportRectangle(a.rect);
    const el = document.createElement('a');
    el.style.left = pc(Math.min(x1, x2), vp.width);
    el.style.top = pc(Math.min(y1, y2), vp.height);
    el.style.width = pc(Math.abs(x2 - x1), vp.width);
    el.style.height = pc(Math.abs(y2 - y1), vp.height);
    if (a.url) {
      el.href = a.url;
      el.title = a.url;
      el.onclick = (ev) => { ev.preventDefault(); vscode.postMessage({ type: 'open', url: a.url }); };
    } else if (a.dest) {
      el.href = '#';
      el.onclick = (ev) => { ev.preventDefault(); goTo(a.dest); };
    } else {
      continue;
    }
    layer.appendChild(el);
  }
  return layer;
}

// 文字の層: pdf.js が文字の位置に透明な span を並べる（選択・コピー用）。倍率を変えたときは
// 作り直さず update する（textScale が今の倍率と違う層を、手が空いたときに直す）
function setTextScale(div, s) {
  div.style.setProperty('--scale-factor', s);
  div.style.setProperty('--total-scale-factor', s);
  div.style.transform = '';
}
async function textLayer(page, vp, div) {
  div.className = 'textLayer';
  setTextScale(div, vp.scale);
  try {
    // ストリームではなく、まとめて取る形（ワーカーなしで動くときもこれなら止まらない）
    const content = await page.getTextContent({ includeMarkedContent: true });
    const tl = new pdfjs.TextLayer({ textContentSource: content, container: div, viewport: vp });
    await tl.render();
    // 選択の終わり: 行の外へ引っぱっても選択が飛ばないように（pdf.js の TextLayerBuilder と同じ仕掛け）
    const end = document.createElement('div');
    end.className = 'endOfContent';
    div.appendChild(end);
    return tl;
  } catch (e) { return null; }    // 文字の層が作れなくても絵は出す
}
document.addEventListener('pointerdown', (ev) => {
  const layer = ev.target && ev.target.closest && ev.target.closest('.textLayer');
  if (layer) layer.classList.add('selecting');
});
document.addEventListener('pointerup', () => {
  document.querySelectorAll('.textLayer.selecting').forEach((l) => l.classList.remove('selecting'));
});

// 文字とリンクの層は、見えているページを描き終えて**手が空いてから**、いまのページに近い順に全ページぶん足す。
// 層づくりで何か詰まっても、PDF そのものは必ず出る。層は絵と違って捨てない: VS Code の
// 検索（Ctrl+F）は DOM の文字を探すので、全ページに層があれば PDF 全体を探せる
async function addLayers(gen0) {
  for (;;) {
    await whenIdle();
    await new Promise((r) => setTimeout(r));  // スクロールを止めない
    if (gen !== gen0) return;                 // 次の PDF・次の倍率が来たら、古い層は作らない
    const at = current;
    let slot = null, best = Infinity;
    slots.forEach((s, i) => {
      const need = !s.layers || (s.text && s.textScale !== s.vp.scale);
      if (need && Math.abs(i - at) < best) { best = Math.abs(i - at); slot = s; }
    });
    if (!slot) return;
    if (slot.layers) {                        // 倍率が変わった: CSS の倍率を合わせるだけ（細かい合わせは draw で）
      setTextScale(slot.text.div, slot.vp.scale);
      slot.textScale = slot.vp.scale;
      continue;
    }
    slot.layers = true;
    const div = document.createElement('div');
    slot.box.appendChild(div);
    const tl = await textLayer(slot.page, slot.vp, div);
    if (gen !== gen0) { div.remove(); return; }   // 途中で並べ直した: 作りかけは捨てる（次の世代が作り直す）
    if (tl) { slot.text = { div, tl, exact: slot.vp.scale }; slot.textScale = slot.vp.scale; }
    try {
      const l = await linkLayer(slot.page);
      if (gen !== gen0) { slot.layers = false; if (slot.text) slot.text = null; div.remove(); return; }
      slot.box.appendChild(l);
    } catch (e) { /* リンクなしで続ける */ }
    slot.layersDone = true;
  }
}

// ---- ページの絵は、見えているところと前後1画面ぶんだけ描く（遅延描画）。
// 全ページを描いてから見せると、スキャン本（1ページが大きな画像）では最初の1枚が出るまで
// ページ数に比例して待たされ、全ページの canvas でメモリも大きく食う。
// 画面から外れたページの絵は、新しく外れた順に KEEP_BYTES まで残し（少し戻ったときに描き直さない）、
// それより古いものは小さく縮めた絵（thumb）にして残す（大きく戻ったときも白紙にせず、すぐ何か見せる）。
let slots = [];           // ページごとに { page, vp, box, canvas, stand, thumb, task, want, failed, leftAt, layers, text }
let gen = 0;              // 並べ直すたびに増える（古い描画・層づくりを止める目印）
let observer = null;
let current = 0;          // いま画面の真ん中にあるページ（report が更新する）
let scrollDir = 1;        // 最後にスクロールした向き（1 = 下、-1 = 上）。先読みはこちらを先に
const MAX_CANVAS_PIXELS = 2 ** 25;
const KEEP_BYTES = 160e6; // 画面外に残すフル画質の絵の上限
const THUMB_WIDTH = 240, THUMB_MAX = 200;
let thumbs = [];          // 縮めた絵を持っている slot（古い順）

function distance(slot, v) {
  const r = slot.box.getBoundingClientRect();
  const d = (r.top + r.bottom) / 2 - (v.top + v.bottom) / 2;
  return Math.sign(d) === scrollDir ? Math.abs(d) * 0.6 : Math.abs(d);   // 進む向きのページを少し先に
}

// 画面の縦位置 y（clientY）にある、または y より下で最初のページ（二分探索: ページは縦に並んでいる）
function indexAt(y) {
  let lo = 0, hi = slots.length - 1;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (slots[mid].box.getBoundingClientRect().bottom < y) lo = mid + 1; else hi = mid;
  }
  return lo;
}

// いま画面に見えているページの番号（0 から）
function onScreen() {
  if (!slots.length) return [];
  const v = view.getBoundingClientRect();
  const out = [];
  for (let i = indexAt(v.top); i < slots.length; i++) {
    const r = slots[i].box.getBoundingClientRect();
    if (r.top >= v.bottom) break;
    if (r.bottom > v.top) out.push(i);
  }
  return out;
}

function release(c) { if (c) { c.width = c.height = 0; c.remove(); } }

async function draw(slot) {
  if (slot.canvas || slot.task || slot.failed) return;
  const { vp } = slot;
  // 大きく拡大したときは canvas の画素数に上限を設ける（pdf.js の maxCanvasPixels と同じ 2^25）。
  // 超えると白紙になったりメモリが尽きたりする。上限を超える分は粗く描いて CSS で引き伸ばす
  const dpr = Math.min(window.devicePixelRatio || 1, Math.sqrt(MAX_CANVAS_PIXELS / (vp.width * vp.height)));
  const canvas = document.createElement('canvas');
  canvas.width = Math.floor(vp.width * dpr);
  canvas.height = Math.floor(vp.height * dpr);
  canvas.style.width = Math.floor(vp.width) + 'px';
  canvas.style.height = Math.floor(vp.height) + 'px';
  const task = slot.page.render({ canvas, viewport: vp,
                                  transform: dpr !== 1 ? [dpr, 0, 0, dpr, 0, 0] : undefined });
  slot.task = task;
  try {
    await task.promise;
  } catch (e) {
    // 取り消しでなく失敗: 見えている間はもう試さない（画面から外れたら failed を戻す）
    if (slot.task === task) { slot.task = null; slot.failed = true; }
    release(canvas);
    return;
  }
  if (slot.task !== task) { release(canvas); return; }  // 描いている間に捨てられた
  slot.task = null;
  slot.canvas = canvas;
  // 文字の層の細かい合わせ（字の幅の測り直し）は、描くページでだけ行う。CSS の倍率だけでも数 % 以内で合う
  if (slot.text && slot.text.exact !== vp.scale) {
    setTextScale(slot.text.div, vp.scale);
    slot.textScale = vp.scale;
    try { slot.text.tl.update({ viewport: vp }); slot.text.exact = vp.scale; } catch (e) { /* CSS の倍率のまま */ }
  }
  release(slot.stand);
  slot.stand = null;
  slot.box.prepend(canvas);
}

// 縮めた絵を、引き伸ばした仮の絵として出す（描き終えたら draw が差し替える）
function standIn(slot) {
  if (slot.canvas || slot.stand || !slot.thumb) return;
  const c = document.createElement('canvas');
  c.width = slot.thumb.width;
  c.height = slot.thumb.height;
  c.getContext('2d').drawImage(slot.thumb, 0, 0);
  c.style.width = '100%';
  c.style.height = '100%';
  slot.stand = c;
  slot.box.prepend(c);
}

function dropThumb(slot) {
  if (!slot.thumb) return;
  try { slot.thumb.close(); } catch (e) { /* もう閉じている */ }
  slot.thumb = null;
  thumbs = thumbs.filter((s) => s !== slot);
}

// フル画質の絵を手放す。keepThumb なら、その前に縮めた絵を取っておく
function evict(slot, keepThumb) {
  if (slot.task) { const t = slot.task; slot.task = null; t.cancel(); }
  if (slot.canvas && keepThumb && !slot.thumb && typeof createImageBitmap === 'function') {
    const c = slot.canvas;
    const g0 = gen;
    // 絵はこの呼び出しの時点で写し取られるので、canvas はすぐ捨ててよい
    createImageBitmap(c, { resizeWidth: THUMB_WIDTH, resizeQuality: 'medium' }).then((bm) => {
      if (gen !== g0 && !slots.includes(slot)) { bm.close(); return; }
      dropThumb(slot);
      slot.thumb = bm;
      thumbs.push(slot);
      while (thumbs.length > THUMB_MAX) dropThumb(thumbs[0]);
    }, () => undefined);
  }
  release(slot.canvas);
  slot.canvas = null;
  release(slot.stand);
  slot.stand = null;
}

function free(slot) {
  evict(slot, false);
  dropThumb(slot);
}

// 画面外の絵が KEEP_BYTES を超えたら、外れたのが古いものから縮めた絵にする
function trim() {
  const kept = slots.filter((s) => !s.want && s.canvas);
  let bytes = kept.reduce((n, s) => n + s.canvas.width * s.canvas.height * 4, 0);
  kept.sort((a, b) => a.leftAt - b.leftAt);
  for (const s of kept) {
    if (bytes <= KEEP_BYTES) break;
    bytes -= s.canvas.width * s.canvas.height * 4;
    evict(s, true);
  }
}

// 描くのは一度に1枚、画面の真ん中に近いページから（進む向きを少し優先）
let pumping = false;
let idleWaiters = [];
function whenIdle() { return pumping ? new Promise((r) => idleWaiters.push(r)) : Promise.resolve(); }
async function pump() {
  if (pumping) return;
  pumping = true;
  try {
    for (;;) {
      const todo = slots.filter((s) => s.want && !s.canvas && !s.task && !s.failed);
      if (!todo.length) break;
      const v = view.getBoundingClientRect();
      const d = new Map(todo.map((s) => [s, distance(s, v)]));
      todo.sort((a, b) => d.get(a) - d.get(b));
      await draw(todo[0]);
    }
  } finally {
    pumping = false;
    idleWaiters.splice(0).forEach((r) => r());
  }
}

// ページの倍率。幅に合わせる・ページ全体を入れるときは、余白を引いた表示の大きさから出す
// 自動（既定）は pdf.js の "auto" と同じ考え: 縦長のページは幅に合わせる（ただし AUTO_MAX まで）、
// 横長のページ（見開きなど）はページ全体が入る大きさ。幅に合わせるだけだと、横長のページが縦にはみ出す
const AUTO_MAX = 1.25 * 96 / 72;   // pdf.js の MAX_AUTO_SCALE（CSS の単位で 1.25 倍）
function scaleFor(base) {
  if (scale > 0) return scale;
  const w = (view.clientWidth - 28) / base.width;
  const h = (view.clientHeight - 20) / base.height;
  if (scale === -1) return Math.max(0.1, Math.min(w, h));
  if (scale === -2) return Math.max(0.1, Math.min(AUTO_MAX, base.width > base.height ? Math.min(w, h) : w));
  return Math.max(0.1, w);
}

// いま画面の真ん中にあるページと、その中の位置（0〜1）。倍率を変えても同じところを見せるため
function anchor() {
  if (!slots.length) return null;
  const v = view.getBoundingClientRect();
  const mid = v.top + v.height / 2;
  let i = indexAt(mid);
  // 真ん中がページの間のすきまなら、近いほう
  const r = slots[i].box.getBoundingClientRect();
  if (i > 0 && r.top > mid && mid - slots[i - 1].box.getBoundingClientRect().bottom < r.top - mid) i -= 1;
  const q = slots[i].box.getBoundingClientRect();
  return { i, frac: Math.min(1, Math.max(0, (mid - q.top) / Math.max(1, q.height))) };
}

function toAnchor(a) {
  const s = slots[Math.min(a.i, slots.length - 1)];
  if (!s) return;
  const v = view.getBoundingClientRect();
  const r = s.box.getBoundingClientRect();
  view.scrollTop += (r.top + a.frac * r.height) - (v.top + v.height / 2);
}

// ページを並べ直す（新しい PDF、倍率の変更）。白いページが一瞬出ないように:
// 新しい PDF では、いま見えているページを新しい並びを見せる**前に**描いておく。
// 倍率の変更では、今の絵を新しい大きさに引き伸ばして先に見せ、描き直したら差し替える（すぐ応える）。
// 文字とリンクの層・縮めた絵も、倍率の変更ではそのまま引き継ぐ。keep は割合（数）か anchor()
async function layout(pages, keep, shown, stretch = false) {
  const g = ++gen;
  shown = shown.filter((i) => i < pages.length);
  const vis = new Set(shown);
  // 倍率の変更では、ページの箱（と中の文字・リンクの層）をそのまま使い、大きさだけ変える。
  // 層を動かさないので、ページ数の多い PDF でも拡大はすぐ応える
  const reuse = stretch && pages.length === slots.length;
  const later = [];
  const next = pages.map((page, i) => {
    const vp = page.getViewport({ scale: scaleFor(page.getViewport({ scale: 1 })) });
    const old = reuse ? slots[i] : null;
    const box = old ? old.box : document.createElement('div');
    box.className = 'page';
    box.style.width = Math.floor(vp.width) + 'px';
    box.style.height = Math.floor(vp.height) + 'px';
    const n = { page, vp, box, canvas: null, stand: null, thumb: null, task: null, want: false, failed: false,
                leftAt: 0, layers: false, text: null, textScale: 0 };
    if (old) {
      if (old.task) { const t = old.task; old.task = null; t.cancel(); }
      // 見えているページは今の絵を引き伸ばして先に見せる。見えていないページの絵は縮めた絵にする
      const c = old.canvas || old.stand;
      if (c && vis.has(i)) {
        if (old.canvas === c) old.canvas = null; else old.stand = null;
        c.style.width = '100%';
        c.style.height = '100%';
        n.stand = c;
      } else if (c) {
        later.push(old);      // 見えていないページの絵は、応えたあとで縮めた絵にする（拡大の応答を待たせない）
      }
      if (old.thumb) { n.thumb = old.thumb; old.thumb = null; thumbs = thumbs.map((s) => (s === old ? n : s)); }
      if (old.layersDone) {
        n.layers = n.layersDone = true;
        n.text = old.text;
        n.textScale = old.textScale;
      }
      // 文字の層は、まず層ごと CSS の transform で伸ばすだけにする（字の大きさを変えると文字の組み直しが
      // 走って拡大の応答が数十 ms 遅れる）。正しい字の大きさには addLayers が手の空いたときに直す
      if (n.text) n.text.div.style.transform = `scale(${vp.scale / n.textScale})`;
      old.box = null;                                    // 古い slot からは手を離す（free が箱を触らないように）
    }
    return n;
  });
  if (later.length) setTimeout(() => later.forEach((old) => evict(old, true)), 50);
  if (!reuse) {
    for (const i of shown) {
      await draw(next[i]);
      if (g !== gen) { next.forEach(free); return false; }
    }
  }
  if (observer) observer.disconnect();
  slots.forEach(free);
  slots = next;
  if (!reuse) host.replaceChildren(...next.map((s) => s.box));
  pageBoxes = next.map((s) => s.box);
  viewports = next.map((s) => s.vp);
  if (typeof keep === 'number') restore(keep); else if (keep) toAnchor(keep);
  report();
  const byBox = new Map(next.map((s) => [s.box, s]));
  observer = new IntersectionObserver((entries) => {
    const now = performance.now();
    for (const e of entries) {
      const slot = byBox.get(e.target);
      if (!slot) continue;
      slot.want = e.isIntersecting;
      if (slot.want) {
        standIn(slot);
      } else {
        slot.leftAt = now;
        slot.failed = false;
        if (slot.task) { const t = slot.task; slot.task = null; t.cancel(); }
      }
    }
    trim();
    pump();
  }, { root: view, rootMargin: '100% 0px' });   // 前後1画面ぶんまで
  next.forEach((s) => observer.observe(s.box));
  addLayers(g);
  return true;
}

function finish() {
  rendering = false;
  if (pending) { const b = pending; pending = null; render(b.data, b.timing); }
  else if (pendingLayout) { pendingLayout = false; relayout(); }
  else if (pendingSync) { const m = pendingSync; pendingSync = null; applySync(m); }
}

// 同じ PDF を、いまの倍率で並べ直す（読み直さない）
async function relayout() {
  if (!doc) return;
  if (rendering) { pendingLayout = true; return; }
  rendering = true;
  try {
    await layout(slots.map((s) => s.page), anchor(), onScreen(), true);
  } catch (e) {
    show_error(String(e && e.message ? e.message : e));
  } finally {
    finish();
  }
}

// しおり（アウトライン）
const outlineBox = document.getElementById('outline');
document.getElementById('toc').onclick = () => outlineBox.classList.toggle('on');
async function buildOutline() {
  const d0 = doc;
  let items = null;
  try { items = await d0.getOutline(); } catch (e) { items = null; }
  if (doc !== d0) return;                     // 待っている間に次の PDF が来た
  outlineBox.replaceChildren();
  document.getElementById('toc').style.display = items && items.length ? '' : 'none';
  const add = (list, depth) => {
    for (const it of list || []) {
      const b = document.createElement('button');
      b.textContent = it.title;
      b.style.paddingLeft = (8 + depth * 14) + 'px';
      b.onclick = () => { outlineBox.classList.remove('on'); goTo(it.dest); };
      outlineBox.appendChild(b);
      add(it.items, depth + 1);
    }
  };
  add(items, 0);
  // 拡張機能の「節へ移動」（Ctrl+Shift+O）のために、平らな一覧とページ番号を渡す
  const flat = [];
  const walk = (list, level) => {
    for (const it of list || []) {
      if (flat.length >= 5000) return;
      flat.push({ title: it.title, level, dest: it.dest });
      walk(it.items, level + 1);
    }
  };
  walk(items, 0);
  outlineDests = flat.map((f) => f.dest);
  const pagesOf = await Promise.all(flat.map(async (f) => {
    try {
      const explicit = typeof f.dest === 'string' ? await d0.getDestination(f.dest) : f.dest;
      const ref = Array.isArray(explicit) ? explicit[0] : null;
      const index = typeof ref === 'number' ? ref : ref ? await d0.getPageIndex(ref) : null;
      return index === null ? null : index + 1;
    } catch (e) { return null; }
  }));
  if (doc !== d0) return;
  vscode.postMessage({ type: 'outline', items: flat.map((f, i) => ({ title: f.title, level: f.level, page: pagesOf[i] })) });
}
let outlineDests = [];

// timing: Octavo's preview (Refolio's viewer API) sends how long the build took; the time to show the first page is
// added and sent back
async function render(data, timing) {
  if (rendering) { pending = { data, timing }; return; }
  rendering = true;
  const t0 = performance.now();
  pendingLayout = false;                      // 新しい PDF はいまの倍率で並べるので、並べ直しは要らない
  const keep = ratio();
  try {
    // getDocument は渡した配列を持っていく（倍率を変えても読み直さないので、複製は要らない）
    const task = pdfjs.getDocument({
      data, isEvalSupported: false, enableXfa: false, ...(worker ? { worker } : {}),
      // 埋め込まれていない日本語のフォントの CMap、基本の14書体、JPEG 2000・JBIG2 の復号器は、要るときだけ取りに行く
      // （ワーカーは blob: で動くので、取りに行くのは本体の側: useWorkerFetch: false）
      cMapUrl: assets + 'cmaps/', standardFontDataUrl: assets + 'standard_fonts/',
      wasmUrl: assets + 'wasm/', iccUrl: assets + 'iccs/', useWorkerFetch: false,
    });
    // パスワードのある PDF: 拡張機能に入力欄を出してもらう（webview の中に入力欄は置かない）
    task.onPassword = (answer, reason) => {
      passwordAnswer = { answer, task };
      vscode.postMessage({ type: 'password', incorrect: reason === pdfjs.PasswordResponses.INCORRECT_PASSWORD });
    };
    let next;
    try { next = await task.promise; } catch (e) { task.destroy(); throw e; } finally { passwordAnswer = null; }
    const pages = await Promise.all(
      Array.from({ length: next.numPages }, (_, i) => next.getPage(i + 1)));
    const old = loading;
    doc = next;
    loading = task;
    textIndex = null;
    try { pageLabels = await next.getPageLabels(); } catch (e) { pageLabels = null; }
    // 初めて開くときは前に見ていたところ（webview の状態）か1ページ目を、組み直しのときはいま見えているページを、
    // 見せる前に描く
    const saved = !slots.length && vscode.getState();
    if (saved && typeof saved.scale === 'number') scale = saved.scale;
    const start = saved && saved.page < next.numPages ? { i: saved.page, frac: saved.frac || 0 } : null;
    const shown = slots.length ? onScreen() : [start ? start.i : 0];
    try {
      await layout(pages, start || keep, shown);
    } finally {
      if (old) { try { await old.destroy(); } catch (e) { /* 前のを捨てるだけ */ } }
    }
    message.classList.remove('on');
    report(true);
    buildOutline();
    if (timing) vscode.postMessage({ type: 'timing', text: `${timing}; shown in ${Math.round(performance.now() - t0)} ms` });
  } catch (e) {
    show_error(String(e && e.message ? e.message : e));
  } finally {
    finish();
  }
}

// ---- 原稿のカーソルに合わせてスクロールする（forward sync）
// SyncTeX のような「原稿の行 → PDF の位置」の対応表は Typst にないので、文字で探す:
// 原稿のその行の頭の十数文字（と、見つからなければ直前の見出し）を PDF の文字の中から
// 探し、同じ文が何か所かあるときは、原稿の位置の割合に近いものを取る。
// どれも見つからなければ、割合だけで合わせる（見出しも文もない行、まだ保存していない行）。
let textIndex = null;

function normalize(s) {
  return s.normalize('NFKC').replace(/\s+/g, '').toLowerCase();
}

// ページごとに、文字を1本につないだもの（空白なし）と、各断片の始まりと縦位置
// 一つの PDF につき一度だけ作る（作っている途中に次の sync が来ても、同じ約束を待つ）
function indexText(d) {
  if (!textIndex || textIndex.doc !== d) textIndex = { doc: d, ready: buildIndex(d) };
  return textIndex.ready;
}
async function buildIndex(d) {
  const pages = [];
  for (let n = 1; n <= d.numPages; n++) {
    const page = await d.getPage(n);
    const h = page.getViewport({ scale: 1 }).height;
    let content;
    try { content = await page.getTextContent(); } catch (e) { content = { items: [] }; }
    let text = '';
    const spans = [];
    for (const it of content.items) {
      const t = normalize(it.str || '');
      if (!t) continue;
      spans.push({ start: text.length, y: it.transform[5] });
      text += t;
    }
    pages.push({ text, spans, h });
  }
  return { doc: d, pages };
}

function spanAt(spans, at) {
  let lo = 0, hi = spans.length - 1, found = spans[0];
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (spans[mid].start <= at) { found = spans[mid]; lo = mid + 1; } else hi = mid - 1;
  }
  return found;
}

function findText(idx, needle, ratio) {
  let best = null;
  idx.pages.forEach((p, pi) => {
    let at = -1;
    while ((at = p.text.indexOf(needle, at + 1)) >= 0 && p.spans.length) {
      const span = spanAt(p.spans, at);
      const frac = (pi + (1 - span.y / p.h)) / idx.pages.length;
      const d = Math.abs(frac - ratio);
      if (!best || d < best.d) best = { page: pi, y: span.y, d };
    }
  });
  return best;
}

let syncSeq = 0;
async function applySync(m) {
  if (!follow || !doc) return;
  const d0 = doc;
  const seq = ++syncSeq;
  const idx = await indexText(d0);
  if (doc !== d0 || seq !== syncSeq) return;   // 待っている間に次の PDF か、もっと新しい「ここへ」が来た
  const ratio = Math.min(1, Math.max(0, m.ratio || 0));
  let hit = null;
  for (const raw of m.needles || []) {
    const needle = normalize(raw);
    if (needle.length < 3) continue;
    hit = findText(idx, needle, ratio);
    if (hit) break;
  }
  let top;
  if (hit && viewports[hit.page] && pageBoxes[hit.page]) {
    top = view.scrollTop + pageBoxes[hit.page].getBoundingClientRect().top - view.getBoundingClientRect().top
      + viewports[hit.page].convertToViewportPoint(0, hit.y)[1];
  } else {
    // 割合だけで合わせる
    top = ratio * (view.scrollHeight - view.clientHeight) + view.clientHeight * 0.3;
  }
  // すでに見える位置（上から 12%〜80%）なら動かさない。1行打つたびに画面が揺れないように
  const rel = top - view.scrollTop;
  if (rel < view.clientHeight * 0.12 || rel > view.clientHeight * 0.8) {
    view.scrollTop = Math.max(0, top - view.clientHeight * 0.3);
  }
}

function setFollow(on) {
  follow = !!on;
  followBtn.classList.toggle('on', follow);
}
setFollow(true);

function show_error(text) {
  message.textContent = text;
  message.classList.add('on');
}

function rescale(next) {
  scale = next;
  relayout();
}

// いま実際に使っている倍率（幅に合わせているときも数で）
function effective() {
  const a = anchor();
  return a && slots[a.i] ? slots[a.i].vp.scale : 1;
}
const ZOOM_MIN = 0.1, ZOOM_MAX = 10;
function zoomBy(f) { rescale(Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, effective() * f))); }

document.getElementById('in').onclick = () => zoomBy(1.25);
document.getElementById('out').onclick = () => zoomBy(1 / 1.25);
document.getElementById('fit').onclick = () => rescale(scale === -2 ? 0 : scale === 0 ? -1 : -2);   // 自動 → 幅 → ページ全体

// Ctrl（Mac は Cmd）＋ホイールで拡大・縮小。動かしている間はまとめて、止まってから並べ直す
let wheelAt = 0, wheelF = 1;
view.addEventListener('wheel', (ev) => {
  if (!ev.ctrlKey && !ev.metaKey) return;
  ev.preventDefault();
  wheelF *= Math.exp(-ev.deltaY * 0.002);
  clearTimeout(wheelAt);
  wheelAt = setTimeout(() => { const f = wheelF; wheelF = 1; zoomBy(f); }, 60);
}, { passive: false });

let resizeAt = 0;
window.addEventListener('resize', () => {
  if (scale > 0) return;                      // 倍率を決めているなら追わない
  clearTimeout(resizeAt);
  resizeAt = setTimeout(() => rescale(scale), 250);
});

// ---- いまのページと倍率を、ツールバーと拡張機能（状態バー）に知らせ、webview の状態に残す
let pageLabels = null;
let passwordAnswer = null;
let reported = '';
function report(force) {
  if (!doc || !slots.length) return;
  const a = anchor();
  const i = a ? a.i : 0;
  current = i;
  const zoom = Math.round((slots[i] ? slots[i].vp.scale : 1) * 100);
  const label = pageLabels && pageLabels[i] && pageLabels[i] !== String(i + 1) ? pageLabels[i] : null;
  pagesLabel.textContent = (label ? `${label} (${i + 1})` : String(i + 1)) + ' / ' + doc.numPages;
  vscode.setState({ page: i, frac: a ? a.frac : 0, scale, src });
  const key = `${i}/${doc.numPages}/${zoom}/${scale}`;
  if (!force && key === reported) return;
  reported = key;
  vscode.postMessage({ type: 'view', page: i + 1, pageCount: doc.numPages, label, labels: force ? pageLabels : undefined,
                       zoom, fit: scale === -2 ? 'auto' : scale === 0 ? 'width' : scale === -1 ? 'page' : null });
}
let scrollAt = 0, lastTop = 0;
view.addEventListener('scroll', () => {
  if (view.scrollTop !== lastTop) { scrollDir = view.scrollTop > lastTop ? 1 : -1; lastTop = view.scrollTop; }
  if (scrollAt) return;
  scrollAt = requestAnimationFrame(() => { scrollAt = 0; report(); });
}, { passive: true });
pagesLabel.onclick = () => vscode.postMessage({ type: 'askPage' });

// ページへ飛ぶ: 番号（1 から）か、ページの名前（ii、A-3 など）
function goToPage(p) {
  let i = -1;
  if (pageLabels) i = pageLabels.indexOf(String(p));
  if (i < 0) i = Number(p) - 1;
  if (!Number.isInteger(i) || i < 0 || i >= slots.length) return;
  scrollToPoint(i);
}

window.addEventListener('message', (ev) => {
  const m = ev.data;
  if (!m) return;
  if (m.type === 'pdf') {
    label.textContent = m.label || '';
    // 拡張機能がバイト列のまま送れば、そのまま使う（base64 は古い送り方。Octavo の版が送ってきても読める）
    // a Node Buffer posted as is arrives as JSON, {type: 'Buffer', data: [...]} (VS Code over Remote-SSH: Octavo's
    // first try showed an empty PDF); the host should send a plain Uint8Array, but that form is read too
    const d = m.data && m.data.type === 'Buffer' && Array.isArray(m.data.data) ? m.data.data : m.data;
    render(typeof d === 'string' ? b64(d) : d instanceof Uint8Array ? d : new Uint8Array(d), m.timing);
  } else if (m.type === 'state') {
    src = m.src;
    vscode.setState({ ...(vscode.getState() || {}), src });
  } else if (m.type === 'error') {
    show_error(m.message || '');
  } else if (m.type === 'busy') {
    bar.classList.toggle('busy', !!m.on);
  } else if (m.type === 'follow') {
    setFollow(m.on);
  } else if (m.type === 'sync') {
    if (rendering || !doc) pendingSync = m; else applySync(m);
  } else if (m.type === 'goToPage') {
    goToPage(m.page);
  } else if (m.type === 'goToOutline') {
    goTo(outlineDests[m.index]);
  } else if (m.type === 'zoom') {
    if (m.value === 'in') zoomBy(1.25);
    else if (m.value === 'out') zoomBy(1 / 1.25);
    else if (m.value === 'cycle') rescale(scale === -2 ? 0 : scale === 0 ? -1 : -2);   // 自動 → 幅 → ページ全体 → 自動
    else if (m.value === 'auto') rescale(-2);
    else if (m.value === 'width') rescale(0);
    else if (m.value === 'page') rescale(-1);
    else if (Number(m.value) > 0) rescale(Number(m.value));
  } else if (m.type === 'password') {
    const asked = passwordAnswer;
    passwordAnswer = null;
    if (asked && typeof m.password === 'string') asked.answer(m.password);
    else if (asked) asked.task.destroy();          // やめた: 読み込みを止める（render がエラーとして出す）
  } else if (m.type === 'stale') {
    staleText.textContent = m.text || '';
    staleRun.textContent = m.button || '';
    staleMark.textContent = m.mark || '';
    staleMark.title = m.markTitle || '';
    staleClose.title = m.close || '';
    staleBar.classList.toggle('on', !!m.text);
  }
});

vscode.postMessage({ type: 'ready' });

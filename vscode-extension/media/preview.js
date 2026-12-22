// Octavo と Refolio のプレビューの中身。PDFium（WebAssembly、engine.js）でページを canvas に描き、その上に
// 文字の層（選択・コピー・検索できる）とリンクの層（目次・相互参照・URL）を重ねる。しおり（PDF のアウトライン）は
// ☰ から開く。
//
// 組み直すたびに PDF まるごとが送られてくるので、**スクロール位置を割合で
// 覚えておいて描き直したあとに戻す**。これをしないと1文字打って保存する
// たびに先頭へ跳ね、プレビューとして使いものにならない。
import { createEngine } from './engine.js';

// PDFium (WebAssembly) in a worker draws the pages (engine.js). Started before the first PDF comes (the wasm is
// 5 MB). A big PDF comes as its size only ('pdfFile'): the worker asks for the byte ranges it reads ('read' to the
// host, 'bytes' back), so the first page shows without the whole file crossing a remote connection.
let askPassword = null;
const engine = createEngine({
  onRead: (gen, ranges) => vscode.postMessage({ type: 'read', gen, ranges }),
  onPassword: (incorrect) => new Promise((resolve) => {
    askPassword = resolve;
    vscode.postMessage({ type: 'password', incorrect });
  }),
});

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

// ページ内の縦位置（ページの高さに対する割合）を、プレビューの縦位置にする
function scrollToPoint(index, y) {
  const box = pageBoxes[index];
  if (!box) return;
  let top = view.scrollTop + box.getBoundingClientRect().top - view.getBoundingClientRect().top - 8;
  if (typeof y === 'number') top += y * box.getBoundingClientRect().height;
  view.scrollTop = Math.max(0, top);
}

// PDF の行き先 { page, y }（y はページの上からの割合か null）へ飛ぶ。飛ぶ前の位置を「戻る」の履歴に積む
function goTo(dest) {
  if (!doc || !dest || typeof dest.page !== 'number') return;
  remember();
  scrollToPoint(dest.page, dest.y);
}

// ---- 戻る・進む（ブラウザと同じ動き）。リンク・しおり・節へ移動・ページへ移動で飛ぶ前の位置（anchor(): 画面の
// 真ん中のページとその中の割合）を積む。戻ったあとに新しく飛んだら、進む側は捨てる。PDF を読み込み直しても
// （Octavo は保存のたびに組み直す）履歴は残し、ページ数が減ったら最後のページに収める（toAnchor）。
// ボタン #back / #forward はホストの HTML にあればそれを使い、なければここで足す（古い HTML の写しでも動くように）
const HISTORY_MAX = 100;
let backStack = [], forwardStack = [];
function historyButton(id, text, title, before) {
  let b = document.getElementById(id);
  if (!b) {
    b = document.createElement('button');
    b.id = id;
    b.textContent = text;
    b.title = title;
    bar.insertBefore(b, before);
  }
  return b;
}
const backBtn = historyButton('back', '←', 'Back (Alt+Left)', document.getElementById('follow') || document.getElementById('out'));
const forwardBtn = historyButton('forward', '→', 'Forward (Alt+Right)', backBtn.nextSibling);
let historyShown = '';
function historyButtons() {
  backBtn.disabled = !backStack.length;
  forwardBtn.disabled = !forwardStack.length;
  // the host may show its own buttons (Refolio: the editor's title bar); a host that does not know 'history' ignores it
  const key = `${!!backStack.length}/${!!forwardStack.length}`;
  if (key === historyShown) return;
  historyShown = key;
  vscode.postMessage({ type: 'history', back: !!backStack.length, forward: !!forwardStack.length });
}
function same(a, b) { return a && b && a.i === b.i && Math.abs(a.frac - b.frac) < 0.01; }
function remember() {
  const a = anchor();
  if (!a) return;
  if (!same(backStack[backStack.length - 1], a)) backStack.push(a);
  if (backStack.length > HISTORY_MAX) backStack.shift();
  forwardStack = [];
  historyButtons();
}
function travel(from, to) {
  if (!doc || !slots.length || !from.length) return;
  const a = anchor();
  if (a) { to.push(a); if (to.length > HISTORY_MAX) to.shift(); }
  const t = from.pop();
  toAnchor({ i: Math.min(t.i, slots.length - 1), frac: t.frac });
  report();
  historyButtons();
}
function goBack() { travel(backStack, forwardStack); }
function goForward() { travel(forwardStack, backStack); }
backBtn.onclick = goBack;
forwardBtn.onclick = goForward;
historyButtons();
// in the capture phase, and stopped there: VS Code's own listener on the webview's window (bubbling) would pass the
// key on to the workbench too (Alt+Left is "Go Back" between editors on Windows)
window.addEventListener('keydown', (ev) => {
  if (!ev.altKey || ev.ctrlKey || ev.metaKey || ev.shiftKey) return;
  if (ev.key !== 'ArrowLeft' && ev.key !== 'ArrowRight') return;
  ev.preventDefault();
  ev.stopPropagation();
  if (ev.key === 'ArrowLeft') goBack(); else goForward();
}, true);

// リンクの層: 注釈のうちリンクだけを、透明な <a> にして重ねる。位置はページに対する割合（%）なので、
// 倍率を変えても作り直さずに使える
async function linkLayer(page) {
  const layer = document.createElement('div');
  layer.className = 'linkLayer';
  let annots = [];
  try { annots = await page.links(); } catch (e) { return layer; }
  const pc = (v) => (v * 100) + '%';
  for (const a of annots) {
    const el = document.createElement('a');
    el.style.left = pc(a.x);
    el.style.top = pc(a.y);
    el.style.width = pc(a.w);
    el.style.height = pc(a.h);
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

// 文字の層: 文字の並び（行かその一部）ごとに透明な span を置く（選択・コピー・VS Code の検索 Ctrl+F 用）。
// 層は倍率 1（1 pt = 1 CSS px）の大きさで作り、倍率は層ごとの transform で合わせる（拡大しても作り直さない）。
// span は字の高さを font-size にし、幅は測った幅との比で横に伸ばす（縦書きは高さを縦に伸ばす）
function setTextScale(div, s) {
  div.style.transform = `scale(${s})`;
}
const measure = document.createElement('canvas').getContext('2d');
// 字の間隔が揃っていない並び（OCR の文字の層で、字の間が空いた「長　官」や均等割り）は、一つの倍率で伸ばすと字が
// ずれる。字ごとの位置（worker の p）から、字の後ろの letter-spacing を決める（間隔の同じ字はひとまとめの span に）。
// 揃っていれば false（呼び手が一つの倍率で伸ばす）。span は一つのままなので、選択・コピー・Ctrl+F は変わらない
function spaceOut(span, r, size, scale) {
  const p = r.p;
  if (!p || p.length !== r.s.length) return false;
  const units = r.s;
  const adv = [];          // 字（UTF-16 の単位）ごとの自然な送り
  for (let k = 0; k < units.length; k++) {
    const cp = units.codePointAt(k);
    const ch = String.fromCodePoint(cp);
    adv.push(measure.measureText(ch).width);
    if (ch.length === 2) { adv.push(0); k++; }
  }
  // 位置のある字から次の位置のある字までの、自然な送りとの差を、その手前の字の letter-spacing に
  const gaps = new Array(units.length).fill(0);
  let prev = -1;
  for (let k = 0; k < units.length; k++) {
    if (p[k] === null) continue;
    if (prev >= 0) {
      let a = 0;
      for (let j = prev; j < k; j++) a += adv[j];
      gaps[k - 1] = (p[k] - p[prev]) * scale - a;
    }
    prev = k;
  }
  const inner = gaps.slice(0, prev);
  if (inner.length < 1) return false;
  const mean = inner.reduce((x, y) => x + y, 0) / inner.length;
  if (inner.every((g) => Math.abs(g - mean) < 0.15 * size)) return false;   // 揃っている
  span.textContent = '';
  let k = 0;
  while (k < units.length) {
    let j = k + 1;
    const g = gaps[k];
    while (j < units.length && Math.abs(gaps[j] - g) < 0.05 * size) j++;
    const part = document.createElement('span');
    part.className = 'ls';
    part.textContent = units.slice(k, j);
    if (Math.abs(g) >= 0.05 * size) part.style.letterSpacing = g + 'px';
    span.appendChild(part);
    k = j;
  }
  return true;
}

async function textLayer(page, vp, div) {
  div.className = 'textLayer';
  div.style.width = page.width + 'px';
  div.style.height = page.height + 'px';
  setTextScale(div, vp.scale);
  try {
    const runs = await page.text();
    const frag = document.createDocumentFragment();
    for (const r of runs) {
      const w = r.w * page.width, h = r.h * page.height;
      if (w <= 0 || h <= 0) continue;
      const span = document.createElement('span');
      span.textContent = r.s;
      const size = r.v ? w : h;
      span.style.left = (r.x * page.width) + 'px';
      span.style.top = (r.y * page.height) + 'px';
      span.style.fontSize = size + 'px';
      measure.font = `${size}px sans-serif`;
      const natural = measure.measureText(r.s).width;
      if (r.v) span.className = 'v';
      if (spaceOut(span, r, size, r.v ? page.height : page.width)) {
        // the glyphs placed one by one (letter-spacing): no stretch
      } else if (r.v) {
        if (natural > 0) span.style.transform = `scaleY(${h / natural})`;
      } else if (natural > 0) {
        span.style.transform = `scaleX(${w / natural})`;
      }
      frag.appendChild(span);
      frag.appendChild(document.createElement('br'));          // コピーしたときの改行
    }
    div.appendChild(frag);
    // 選択の終わり: 行の外へ引っぱっても選択が飛ばないように（pdf.js の TextLayerBuilder と同じ仕掛け）
    const end = document.createElement('div');
    end.className = 'endOfContent';
    div.appendChild(end);
    return { runs };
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
// 部分ずつ読む大きな PDF（partial）では、まずいまのページの前後 NEAR ページ（字を取り出すだけでも PDFium は頁の画像まで
// 読むので、全ページだと PDF をまるごと読むことになる）。そこに文字があれば（文字の層のある PDF）、残りのページも
// 手が空いているときに FAR_PAUSE ずつ間を空けて足す（Ctrl+F が PDF 全体を探せるように。読んだバイトは worker の
// キャッシュの上限で捨てる）。文字のないスキャンは前後 NEAR ページで止める（まるごと読まない）。
// スクロールしたら report が続きを頼む
const NEAR = 20, FAR_PAUSE = 40;
let layering = false, layerAgain = false;
async function addLayers() {
  if (layering) { layerAgain = true; return; }          // 走っている回が終わってから、いまの世代でもう一度
  layering = true;
  try {
    do { layerAgain = false; await addLayersNow(gen); } while (layerAgain);
  } finally { layering = false; }
}
async function addLayersNow(gen0) {
  for (;;) {
    await whenIdle();
    await new Promise((r) => setTimeout(r));  // スクロールを止めない
    if (gen !== gen0) return;                 // 次の PDF・次の倍率が来たら、古い層は作らない
    const at = current;
    const near = doc && doc.partial && !doc.hasText ? NEAR : Infinity;
    let slot = null, best = Infinity;
    slots.forEach((s, i) => {
      if (Math.abs(i - at) > near) return;
      const need = !s.layers || (s.text && s.textScale !== s.vp.scale);
      if (need && Math.abs(i - at) < best) { best = Math.abs(i - at); slot = s; }
    });
    if (!slot) return;
    if (doc.partial && best > NEAR) await new Promise((r) => setTimeout(r, FAR_PAUSE));   // 遠いページはゆっくり
    if (gen !== gen0) return;
    if (slot.layers) {                        // 倍率が変わった: 層の transform を合わせるだけ
      setTextScale(slot.text.div, slot.vp.scale);
      slot.textScale = slot.vp.scale;
      continue;
    }
    slot.layers = true;
    const div = document.createElement('div');
    slot.box.appendChild(div);
    const tl = await textLayer(slot.page, slot.vp, div);
    if (gen !== gen0) { div.remove(); return; }   // 途中で並べ直した: 作りかけは捨てる（次の世代が作り直す）
    if (tl) { slot.text = { div }; slot.textScale = slot.vp.scale; }
    if (tl && tl.runs.length && doc && !doc.hasText) { doc.hasText = true; layerAgain = true; }   // 遠いページも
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
  const task = slot.page.render(canvas, canvas.width, canvas.height);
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
  if (slot.text && slot.textScale !== vp.scale) {
    setTextScale(slot.text.div, vp.scale);
    slot.textScale = vp.scale;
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
    const s = scaleFor(page);
    const vp = { width: page.width * s, height: page.height * s, scale: s };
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
      // 文字の層は transform で今の倍率に合わせるだけ（作り直さない）
      if (n.text) { setTextScale(n.text.div, vp.scale); n.textScale = vp.scale; }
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
  if (pending) { const b = pending; pending = null; render(b.src, b.timing); }
  else if (pendingLayout) { pendingLayout = false; relayout(); }
  else if (pendingSync) { const m = pendingSync; pendingSync = null; applySync(m); }
}

// 同じ PDF を、いまの倍率で並べ直す（読み直さない）
async function relayout() {
  if (!doc) return;
  if (rendering) { pendingLayout = true; return; }
  rendering = true;
  try {
    const a = anchor();
    await layout(slots.map((s) => s.page), a, onScreen(), true);
    // ページ全体: 真ん中にあったページの頭を上の隙間（10 px）に合わせて、そのページがちょうど収まるようにする。
    // ほかの倍率では見ていたところを保つ（anchor）
    if (scale === -1 && a && pageBoxes[a.i]) {
      view.scrollTop += pageBoxes[a.i].getBoundingClientRect().top - view.getBoundingClientRect().top - 10;
      report();
    }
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
  try { items = await d0.outline(); } catch (e) { items = null; }
  if (doc !== d0) return;                     // 待っている間に次の PDF が来た
  outlineBox.replaceChildren();
  document.getElementById('toc').style.display = items && items.length ? '' : 'none';
  const follow = (it) => {
    if (it.url) vscode.postMessage({ type: 'open', url: it.url }); else goTo(it.dest);
  };
  const add = (list, depth) => {
    for (const it of list || []) {
      const b = document.createElement('button');
      b.textContent = it.title;
      b.style.paddingLeft = (8 + depth * 14) + 'px';
      b.onclick = () => { outlineBox.classList.remove('on'); follow(it); };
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
  vscode.postMessage({ type: 'outline', items: flat.map((f) => ({ title: f.title, level: f.level, page: f.dest ? f.dest.page + 1 : null })) });
}
let outlineDests = [];

// ---- 頁の縮小一覧（左の帯）。押すとその頁へ飛ぶ（「戻る」の履歴に積む）。絵は帯で見えている頁だけ、本文を描き終えて
// 手が空いたときに一枚ずつ描く（部分ずつ読む大きな PDF でも、読むのは見えている頁だけ）。PDF を読み込み直したら
// 作り直す。開いているかは webview の状態に残す。ボタン #thumbs はホストの HTML になければここで足す
const THUMB_W = 120;
const main = document.createElement('div');
main.id = 'main';
view.parentNode.insertBefore(main, view);
const side = document.createElement('div');
side.id = 'sidebar';
main.append(side, view);
const thumbsBtn = document.getElementById('thumbs') || (() => {
  const b = document.createElement('button');
  b.id = 'thumbs';
  b.textContent = '▤';
  b.title = 'Page thumbnails';
  bar.insertBefore(b, document.getElementById('label').nextSibling);
  return b;
})();
let sideItems = [];          // { box, canvas, task, want, doc, i }
let sideObserver = null, sideDrawing = false, sideDoc = null;
function sideOpen() { return main.classList.contains('side'); }
function setSide(on, save = true) {
  if (on === sideOpen()) return;
  main.classList.toggle('side', on);
  thumbsBtn.classList.toggle('on', on);
  if (save) vscode.setState({ ...(vscode.getState() || {}), side: on });
  if (on) buildSide(); else clearSide();
  if (doc && scale <= 0) relayout();           // 幅に合わせているなら、狭くなった・広くなった幅で並べ直す
}
function toggleSide() { setSide(!sideOpen()); }
thumbsBtn.onclick = toggleSide;
function clearSide() {
  if (sideObserver) sideObserver.disconnect();
  sideObserver = null;
  for (const it of sideItems) { if (it.task) it.task.cancel(); if (it.canvas) { it.canvas.width = it.canvas.height = 0; } }
  sideItems = [];
  sideDoc = null;
  side.replaceChildren();
}
function buildSide() {
  if (!sideOpen() || !doc) return;
  if (sideDoc === doc) return;
  clearSide();
  const d = doc;
  sideDoc = d;
  const frag = document.createDocumentFragment();
  sideItems = d.pages.map((page, i) => {
    const box = document.createElement('div');
    box.className = 'thumb';
    const pic = document.createElement('div');
    pic.className = 'pic';
    pic.style.width = THUMB_W + 'px';
    pic.style.height = Math.round(THUMB_W * page.height / page.width) + 'px';
    const cap = document.createElement('span');
    const name = pageLabels && pageLabels[i] && pageLabels[i] !== String(i + 1) ? `${pageLabels[i]} (${i + 1})` : String(i + 1);
    cap.textContent = name;
    box.append(pic, cap);
    box.onclick = () => { if (doc === d && slots[i]) { remember(); scrollToPoint(i); report(); } };
    frag.appendChild(box);
    return { box, pic, page, i, canvas: null, task: null, want: false };
  });
  side.appendChild(frag);
  const byBox = new Map(sideItems.map((it) => [it.box, it]));
  sideObserver = new IntersectionObserver((entries) => {
    for (const e of entries) {
      const it = byBox.get(e.target);
      if (!it) continue;
      it.want = e.isIntersecting;
      if (!it.want && it.task) { const t = it.task; it.task = null; t.cancel(); }
    }
    drawSide();
  }, { root: side, rootMargin: '50% 0px' });
  sideItems.forEach((it) => sideObserver.observe(it.box));
  markSide(true);
}
async function drawSide() {
  if (sideDrawing) return;
  sideDrawing = true;
  try {
    for (;;) {
      await whenIdle();                         // 本文の頁を先に
      await new Promise((r) => setTimeout(r, 30));
      const d = sideDoc;
      const it = sideItems.find((x) => x.want && !x.canvas && !x.task && !x.failed);
      if (!it || !d) return;
      const dpr = window.devicePixelRatio || 1;
      const c = document.createElement('canvas');
      c.width = Math.round(THUMB_W * dpr);
      c.height = Math.round(THUMB_W * dpr * it.page.height / it.page.width);
      const task = it.page.render(c, c.width, c.height);
      it.task = task;
      try { await task.promise; } catch (e) { if (it.task === task) { it.task = null; it.failed = true; } continue; }
      if (it.task !== task || sideDoc !== d) { c.width = c.height = 0; continue; }
      it.task = null;
      it.canvas = c;
      it.pic.appendChild(c);
    }
  } finally { sideDrawing = false; }
}
let sideMarked = -1;
function markSide(force) {
  if (!sideItems.length) return;
  if (!force && sideMarked === current) return;
  if (sideItems[sideMarked]) sideItems[sideMarked].box.classList.remove('current');
  sideMarked = current;
  const it = sideItems[current];
  if (!it) return;
  it.box.classList.add('current');
  // 帯の外なら、見えるところまで動かす（帯を手でスクロールしているときは、外れたときだけ）
  const r = it.box.getBoundingClientRect(), v = side.getBoundingClientRect();
  if (r.top < v.top || r.bottom > v.bottom) side.scrollTop += r.top - v.top - (v.height - r.height) / 2;
}

// timing: Octavo's preview (Refolio's viewer API) sends how long the build took; the time to show the first page is
// added and sent back
// src: { data } (the PDF's bytes) or { size, gen } (read in parts through the host)
async function render(src, timing) {
  if (rendering) { pending = { src, timing }; return; }
  rendering = true;
  const t0 = performance.now();
  pendingLayout = false;                      // 新しい PDF はいまの倍率で並べるので、並べ直しは要らない
  const keep = ratio();
  try {
    const next = await engine.open(src);
    doc = next;
    textIndex = null;
    try { pageLabels = await next.labels(); } catch (e) { pageLabels = null; }
    // 初めて開くときは前に見ていたところ（webview の状態）か1ページ目を、組み直しのときはいま見えているページを、
    // 見せる前に描く
    const saved = !slots.length && vscode.getState();
    if (saved && typeof saved.scale === 'number') scale = saved.scale;
    const start = saved && saved.page < next.numPages ? { i: saved.page, frac: saved.frac || 0 } : null;
    const shown = slots.length ? onScreen() : [start ? start.i : 0];
    await layout(next.pages, start || keep, shown);
    message.classList.remove('on');
    report(true);
    buildOutline();
    if (saved && saved.side && !sideOpen()) setSide(true, false); else buildSide();
    if (timing) vscode.postMessage({ type: 'timing', text: `${timing}; shown in ${Math.round(performance.now() - t0)} ms` });
  } catch (e) {
    if (!(e && e.quiet)) show_error(String(e && e.message ? e.message : e));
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
  for (const page of d.pages) {
    let runs;
    try { runs = await page.text(); } catch (e) { runs = []; }
    let text = '';
    const spans = [];
    for (const it of runs) {
      const t = normalize(it.s || '');
      if (!t) continue;
      spans.push({ start: text.length, y: it.y });           // y: ページの上からの割合
      text += t;
    }
    pages.push({ text, spans });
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
      const frac = (pi + span.y) / idx.pages.length;
      const d = Math.abs(frac - ratio);
      if (!best || d < best.d) best = { page: pi, y: span.y, d };
    }
  });
  return best;
}

// 「ここへ」の行き先がそのまま来たとき（{ at: { page, y } }: page は 0 始まり、y はページの上からの割合）の
// view 上の位置。ページ数が減っていたら最後のページに収める。使えない形なら null（文字で探す方へ）
function syncPoint(at) {
  if (!at || typeof at.page !== 'number' || !isFinite(at.page) || !pageBoxes.length) return null;
  const box = pageBoxes[Math.min(pageBoxes.length - 1, Math.max(0, Math.floor(at.page)))];
  if (!box) return null;
  const y = typeof at.y === 'number' && isFinite(at.y) ? Math.min(1, Math.max(0, at.y)) : 0;
  const r = box.getBoundingClientRect();
  return view.scrollTop + r.top - view.getBoundingClientRect().top + y * r.height;
}

let syncSeq = 0;
async function applySync(m) {
  if (!follow || !doc) return;
  const seq = ++syncSeq;   // 文字で探している途中の古い「ここへ」は、これで捨てられる
  let top = syncPoint(m.at);
  if (top === null) top = await findSync(m, seq);
  if (top === null) return;
  // すでに見える位置（上から 12%〜80%）なら動かさない。1行打つたびに画面が揺れないように
  const rel = top - view.scrollTop;
  if (rel < view.clientHeight * 0.12 || rel > view.clientHeight * 0.8) {
    view.scrollTop = Math.max(0, top - view.clientHeight * 0.3);
  }
}

// 古い形の「ここへ」（{ needles, ratio }）: カーソルの行の文字を PDF から探し、無ければ割合だけで合わせる
async function findSync(m, seq) {
  const d0 = doc;
  const idx = await indexText(d0);
  if (doc !== d0 || seq !== syncSeq) return null;   // 待っている間に次の PDF か、もっと新しい「ここへ」が来た
  const ratio = Math.min(1, Math.max(0, m.ratio || 0));
  let hit = null;
  for (const raw of m.needles || []) {
    const needle = normalize(raw);
    if (needle.length < 3) continue;
    hit = findText(idx, needle, ratio);
    if (hit) break;
  }
  if (hit && pageBoxes[hit.page]) return syncPoint({ page: hit.page, y: hit.y });
  // 割合だけで合わせる
  return ratio * (view.scrollHeight - view.clientHeight) + view.clientHeight * 0.3;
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
let reported = '';
function report(force) {
  if (!doc || !slots.length) return;
  const a = anchor();
  const i = a ? a.i : 0;
  if (i !== current && doc.partial) setTimeout(() => addLayers(gen));
  current = i;
  markSide();
  const zoom = Math.round((slots[i] ? slots[i].vp.scale : 1) * 100);
  const label = pageLabels && pageLabels[i] && pageLabels[i] !== String(i + 1) ? pageLabels[i] : null;
  pagesLabel.textContent = (label ? `${label} (${i + 1})` : String(i + 1)) + ' / ' + doc.numPages;
  vscode.setState({ page: i, frac: a ? a.frac : 0, scale, src, side: sideOpen() });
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
  remember();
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
    render({ data: typeof d === 'string' ? b64(d) : d instanceof Uint8Array ? d : new Uint8Array(d) }, m.timing);
  } else if (m.type === 'pdfFile') {
    // a big PDF: its size and a mark of its version (gen); the bytes come as 'bytes' when the engine asks ('read')
    label.textContent = m.label || '';
    render({ size: m.size, gen: String(m.gen) }, m.timing);
  } else if (m.type === 'bytes') {
    if (m.error) engine.abort(String(m.gen), m.error);
    else engine.bytes({ gen: String(m.gen), offset: m.offset, data: m.data instanceof Uint8Array ? m.data : new Uint8Array(m.data) });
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
  } else if (m.type === 'thumbnails') {
    toggleSide();
  } else if (m.type === 'history') {
    if (m.go === 'back') goBack(); else if (m.go === 'forward') goForward();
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
    const asked = askPassword;
    askPassword = null;
    if (asked) asked(typeof m.password === 'string' ? m.password : null);   // null: やめた（render がエラーとして出す）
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

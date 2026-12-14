// The page's side of the PDF engine: starts PDFium's worker (pdfium_worker.js) and gives preview.js a small API.
//
// The worker starts from a blob: the webview's origin (vscode-webview:) is not the one the files come from
// (…vscode-resource…), so `new Worker(url)` is refused; fetched and put in a blob, it is the webview's own. The blob is
// pdfium/pdfium.esm.js with its `export default` taken off, then pdfium_worker.js. The wasm is fetched here and sent.
//
// A PDF is opened whole (bytes) or by its size: then the worker asks for byte ranges (onRead) and the page passes the
// host's answers to bytes(). Page boxes, link and text positions are fractions of the shown page (rotation applied),
// so they need no conversion when the zoom changes.

const base = new URL('./', import.meta.url).href;
const FONTS = [{ name: 'NotoSansJP-Regular.otf', url: base + 'fonts/NotoSansJP-Regular.otf' }];

export function createEngine({ onRead, onPassword }) {
  let worker = null;
  let seq = 0;
  const calls = new Map();
  let fontsSent = null;

  function call(m, transfer) {
    const id = ++seq;
    return { id, promise: new Promise((resolve, reject) => {
      calls.set(id, { resolve, reject });
      worker.postMessage({ ...m, id }, transfer || []);
    }) };
  }
  async function ask(m, transfer) {
    const r = await call(m, transfer).promise;
    return r;
  }

  const ready = (async () => {
    const [lib, own, wasm] = await Promise.all([
      fetch(base + 'pdfium/pdfium.esm.js').then((r) => r.text()),
      fetch(base + 'pdfium_worker.js').then((r) => r.text()),
      fetch(base + 'pdfium/pdfium.esm.wasm').then((r) => r.arrayBuffer()),
    ]);
    // import.meta.url would be the blob's own URL, which relative URLs cannot be made from: the library's real place
    const src = lib.replace(/export\s+default\s+PDFiumModule\s*;?\s*$/, '')
      .replaceAll('import.meta.url', JSON.stringify(base + 'pdfium/pdfium.esm.js')) + '\n' + own;
    worker = new Worker(URL.createObjectURL(new Blob([src], { type: 'text/javascript' })), { type: 'module' });
    worker.onmessage = (ev) => {
      const m = ev.data;
      if (m.type === 'read') { onRead(m.gen, m.ranges); return; }
      if (m.type !== 'done') return;
      const c = calls.get(m.id);
      if (!c) return;
      calls.delete(m.id);
      if (m.error) c.reject(Object.assign(new Error(m.error), { code: m.code }));
      else c.resolve(m);
    };
    worker.onerror = (e) => {
      // a trap in PDFium ends the worker's run: fail what waits (the page shows the error)
      calls.forEach((c) => c.reject(new Error(e.message || 'PDF engine stopped')));
      calls.clear();
    };
    await ask({ type: 'init', wasm }, [wasm]);
  })();

  async function sendFonts() {
    if (!fontsSent) {
      fontsSent = (async () => {
        const fonts = await Promise.all(FONTS.map(async (f) => ({ name: f.name, data: await (await fetch(f.url)).arrayBuffer() })));
        await ask({ type: 'fonts', fonts }, fonts.map((f) => f.data));
      })();
    }
    return fontsSent;
  }

  let gens = 0;
  // open({ data }) or open({ size }); resolves to a document, or throws (the error's code 4: the password was refused)
  async function open(src) {
    await ready;
    const gen = src.gen || `g${++gens}`;
    let password = null;
    for (;;) {
      const data = src.data ? src.data.slice() : undefined;   // the worker keeps its copy; ours stays for a retry
      const r = await ask({ type: 'open', gen, data, size: src.size, password }, data ? [data.buffer] : []);
      if (r.password) {
        password = await onPassword(!!r.incorrect);
        // given up: the host shows its own (localised) message, so this error is not shown
        if (typeof password !== 'string') throw Object.assign(new Error('no password'), { quiet: true });
        continue;
      }
      return makeDoc(gen, r.pages, src);
    }
  }

  function makeDoc(gen, sizes, src) {
    const pages = sizes.map(([width, height], index) => ({
      index, width, height,
      // draw into a canvas of w x h pixels; { promise, cancel }
      render(canvas, w, h) {
        let c = null;
        let stop = false;
        const promise = (async () => {
          for (;;) {
            c = call({ type: 'render', gen, page: index, w, h });
            const r = await c.promise;
            if (r.cancelled || stop) throw Object.assign(new Error('cancelled'), { cancelled: true });
            if (r.fonts) { await sendFonts(); continue; }
            canvas.width = w;
            canvas.height = h;
            canvas.getContext('2d').putImageData(new ImageData(r.pixels, w, h), 0, 0);
            return;
          }
        })();
        return { promise, cancel() { stop = true; if (c) worker.postMessage({ type: 'cancel', id: c.id }); } };
      },
      async text() { return (await ask({ type: 'text', gen, page: index })).runs; },
      async links() { return (await ask({ type: 'links', gen, page: index })).links; },
    }));
    return {
      // partial: read in parts and big enough that text for every page would mean reading it all (preview.js NEAR)
      gen, pages, numPages: pages.length, partial: !!src.size && src.size > 100e6,
      async outline() { return (await ask({ type: 'outline', gen })).items; },
      async labels() { return (await ask({ type: 'labels', gen })).labels; },
    };
  }

  return {
    ready, open,
    bytes(m) { if (worker) worker.postMessage({ type: 'bytes', gen: m.gen, offset: m.offset, data: m.data }); },
    abort(gen, message) { if (worker) worker.postMessage({ type: 'abort', gen, message }); },
  };
}

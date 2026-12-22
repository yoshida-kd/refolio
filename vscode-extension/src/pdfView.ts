// pdfView.ts — Refolio's PDF viewer (custom editor `refolio.pdf`), the same screen as Octavo's `octavo.pdf` (PDFium in WASM).
//
// media/preview.js, media/preview.css and scripts/copy-pdfjs.mjs began as copies of Octavo's (same author, MIT), with
// pdfjs-dist at the same version. Since 2026-12-08 preview.js draws pages lazily (only near the screen) and takes the
// PDF as bytes (base64 still read); Octavo's copy has not followed.
// Octavo's extra controls (follow the cursor, the stale-analysis band) exist in the page but stay hidden here.
// Separate from Octavo's since 2026-12-22 (the user's decision): Octavo took the files of 5cd158d as its own code (from its
// 0.8.6) and nothing is synchronised. The two tell each other only of a new PDFium or a vulnerability in it, fixes to
// drawing / text layer / search / memory / range reads, and errors in the font or licence texts; each decides what to take.
// Which of the two viewers opens a PDF is decided in viewer.ts (the same rule as in Octavo).
import { promises as fsp } from 'fs';
import * as path from 'path';
import * as vscode from 'vscode';

export const PDF_VIEW_TYPE = 'refolio.pdf';

// A PDF larger than this, on a disk the extension host reads (scheme file: over Remote-SSH, the remote's), is sent as its
// size: the viewer's PDFium asks for the byte ranges it reads ('read'), so the first page shows without the whole file
// crossing the connection (docs/PLAN.md "ビューアを PDFium（WASM）へ").
const PARTS_ABOVE = 8 * 1024 * 1024;

function complete(bytes: Uint8Array): boolean {
    const tail = Buffer.from(bytes.subarray(Math.max(0, bytes.length - 1024))).toString('latin1');
    return tail.includes('%%EOF');
}

function nonce(): string {
    const abc = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789';
    return Array.from({ length: 32 }, () => abc[Math.floor(Math.random() * abc.length)]).join('');
}

// What the page last told about itself (page, zoom, labels, bookmarks); the status bar and the commands read it.
// The page owns this state: the extension only mirrors what the webview reports.
interface Shown {
    post: (m: unknown) => void;
    page: number;
    pageCount: number;
    labels: string[] | null;
    zoom: number;
    fit: string | null;
    outline: { title: string; level: number; page: number | null }[];
    name: string;
    back?: boolean;
    forward?: boolean;
}

export class PdfViewProvider implements vscode.CustomReadonlyEditorProvider {
    static register(context: vscode.ExtensionContext): vscode.Disposable {
        const provider = new PdfViewProvider(vscode.Uri.joinPath(context.extensionUri, 'media'));
        const on = (f: (v: Shown) => unknown) => (): void => {
            if (provider.active) {
                void f(provider.active);
            }
        };
        return vscode.Disposable.from(
            vscode.window.registerCustomEditorProvider(PDF_VIEW_TYPE, provider,
                // enableFindWidget: Ctrl+F (Cmd+F) searches the PDF's text, including Refolio's text layer
                { webviewOptions: { retainContextWhenHidden: true, enableFindWidget: true } }),
            provider.pageItem, provider.zoomItem,
            vscode.commands.registerCommand('refolio.pdf.goToPage', on((v) => goToPage(v))),
            vscode.commands.registerCommand('refolio.pdf.goToSection', on((v) => goToSection(v))),
            vscode.commands.registerCommand('refolio.pdf.thumbnails', on((v) => v.post({ type: 'thumbnails' }))),
            vscode.commands.registerCommand('refolio.pdf.back', on((v) => v.post({ type: 'history', go: 'back' }))),
            vscode.commands.registerCommand('refolio.pdf.forward', on((v) => v.post({ type: 'history', go: 'forward' }))),
            vscode.commands.registerCommand('refolio.pdf.zoomIn', on((v) => v.post({ type: 'zoom', value: 'in' }))),
            vscode.commands.registerCommand('refolio.pdf.zoomOut', on((v) => v.post({ type: 'zoom', value: 'out' }))),
            // one button that cycles: automatic -> fit width -> whole page -> automatic (a set zoom goes to automatic)
            vscode.commands.registerCommand('refolio.pdf.fitWidth', on((v) => v.post({ type: 'zoom', value: 'cycle' }))),
            vscode.commands.registerCommand('refolio.pdf.selectZoom', on((v) => selectZoom(v))),
            vscode.commands.registerCommand('refolio.pdf.saveAs', on(() => vscode.commands.executeCommand('workbench.action.files.saveAs'))));
    }

    private active: Shown | undefined;
    private hasOutline = false;
    private history = '';
    private readonly pageItem = vscode.window.createStatusBarItem('refolio.pdf.page', vscode.StatusBarAlignment.Right, 102);
    private readonly zoomItem = vscode.window.createStatusBarItem('refolio.pdf.zoom', vscode.StatusBarAlignment.Right, 101);

    constructor(private readonly media: vscode.Uri) {
        this.pageItem.name = vscode.l10n.t('Refolio PDF page');
        this.pageItem.tooltip = vscode.l10n.t('Go to Page');
        this.pageItem.command = 'refolio.pdf.goToPage';
        this.zoomItem.name = vscode.l10n.t('Refolio PDF zoom');
        this.zoomItem.tooltip = vscode.l10n.t('Select Zoom Level');
        this.zoomItem.command = 'refolio.pdf.selectZoom';
    }

    private showStatus(): void {
        const v = this.active;
        const outline = !!v?.outline.length;
        if (outline !== this.hasOutline) {
            this.hasOutline = outline;
            void vscode.commands.executeCommand('setContext', 'refolio.pdf.hasOutline', outline);   // the bookmarks button
        }
        const history = `${!!v?.back}/${!!v?.forward}`;
        if (history !== this.history) {
            this.history = history;
            void vscode.commands.executeCommand('setContext', 'refolio.pdf.canGoBack', !!v?.back);       // back / forward
            void vscode.commands.executeCommand('setContext', 'refolio.pdf.canGoForward', !!v?.forward);
        }
        if (!v || !v.pageCount) {
            this.pageItem.hide();
            this.zoomItem.hide();
            return;
        }
        const label = v.labels?.[v.page - 1];
        this.pageItem.text = vscode.l10n.t('Page {0} of {1}', label && label !== String(v.page) ? `${label} (${v.page})` : v.page, v.pageCount);
        this.zoomItem.text = v.fit === 'auto' ? `${vscode.l10n.t('Automatic')} ${v.zoom}%`
            : v.fit === 'width' ? `${vscode.l10n.t('Fit Width')} ${v.zoom}%`
            : v.fit === 'page' ? `${vscode.l10n.t('Fit Page')} ${v.zoom}%` : `${v.zoom}%`;
        this.pageItem.show();
        this.zoomItem.show();
    }

    openCustomDocument(uri: vscode.Uri): vscode.CustomDocument {
        return { uri, dispose: () => undefined };
    }

    resolveCustomEditor(document: vscode.CustomDocument, panel: vscode.WebviewPanel): void {
        const uri = document.uri;
        const name = path.basename(uri.fsPath);
        const w = panel.webview;
        w.options = { enableScripts: true, localResourceRoots: [this.media] };
        w.html = this.html(w);
        let ready = false;
        const queued: unknown[] = [];
        const post = (m: unknown): void => {
            if (ready) {
                void w.postMessage(m);
            } else {
                queued.push(m);
            }
        };
        const subs: vscode.Disposable[] = [];
        let timer: NodeJS.Timeout | undefined;
        let closed = false;
        const shown: Shown = { post, page: 1, pageCount: 0, labels: null, zoom: 100, fit: null, outline: [], name };
        const focus = (): void => {
            if (panel.active) {
                this.active = shown;
            } else if (this.active === shown) {
                this.active = undefined;
            }
            this.showStatus();
        };
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        subs.push(w.onDidReceiveMessage((m: any) => {
            if (m?.type === 'open' && typeof m.url === 'string' && /^(https?|mailto):/i.test(m.url)) {
                void vscode.env.openExternal(vscode.Uri.parse(m.url));
            } else if (m?.type === 'ready') {
                ready = true;
                queued.splice(0).forEach((q) => void w.postMessage(q));
            } else if (m?.type === 'view') {
                shown.page = Number(m.page) || 1;
                shown.pageCount = Number(m.pageCount) || 0;
                shown.zoom = Number(m.zoom) || 100;
                shown.fit = typeof m.fit === 'string' ? m.fit : null;
                if (Array.isArray(m.labels) || m.labels === null) {
                    shown.labels = m.labels;
                }
                focus();
            } else if (m?.type === 'outline' && Array.isArray(m.items)) {
                shown.outline = m.items;
                focus();
            } else if (m?.type === 'history') {
                shown.back = !!m.back;
                shown.forward = !!m.forward;
                focus();
            } else if (m?.type === 'askPage') {
                void goToPage(shown);
            } else if (m?.type === 'password') {
                void askPassword(shown, !!m.incorrect);
            } else if (m?.type === 'read' && Array.isArray(m.ranges)) {
                void serveRead(String(m.gen), m.ranges);
            }
        }), panel.onDidChangeViewState(() => focus()));

        // the file read in parts: its version (mtime and size) is the mark the viewer sends back with each read, so that
        // bytes of an older version never mix with a newer one (Octavo's request, 12-14)
        let parts: { gen: string; file: Promise<fsp.FileHandle> } | undefined;
        const closeParts = (): void => {
            const old = parts;
            parts = undefined;
            void old?.file.then((h) => h.close(), () => undefined);
        };
        const serveRead = async (gen: string, ranges: unknown[]): Promise<void> => {
            const p = parts;
            if (!p || p.gen !== gen) {
                return;                                  // an older version: the newer one is on its way
            }
            try {
                const h = await p.file;
                for (const r of ranges) {
                    const [offset, length] = Array.isArray(r) ? r.map(Number) : [NaN, NaN];
                    if (!(offset >= 0 && length > 0 && length <= 256 * 1024 * 1024)) {
                        continue;
                    }
                    const data = new Uint8Array(length);
                    const { bytesRead } = await h.read(data, 0, length, offset);
                    if (parts !== p) {
                        return;
                    }
                    post({ type: 'bytes', gen, offset, data: bytesRead === length ? data : data.subarray(0, bytesRead) });
                }
            } catch (e) {
                if (parts === p) {
                    post({ type: 'bytes', gen, error: vscode.l10n.t('Refolio: could not read {0}.', name) });
                }
            }
        };
        // a big local PDF: sent as its size (true), or false to send it whole
        const loadParts = async (tries: number): Promise<boolean> => {
            if (uri.scheme !== 'file') {
                return false;
            }
            let st;
            try {
                st = await fsp.stat(uri.fsPath);
            } catch {
                return false;                            // the whole-file path reports the error and retries
            }
            if (st.size <= PARTS_ABOVE) {
                return false;
            }
            const file = fsp.open(uri.fsPath, 'r');
            let ok = false;
            try {
                const h = await file;
                const tail = new Uint8Array(1024);
                const { bytesRead } = await h.read(tail, 0, 1024, st.size - 1024);
                ok = complete(tail.subarray(0, bytesRead));
            } catch {
                ok = false;
            }
            if (!ok) {
                void file.then((h) => h.close(), () => undefined);
                if (tries > 0) {
                    later(tries - 1);                    // still being written
                } else {
                    post({ type: 'error', message: vscode.l10n.t('Refolio: could not read {0}.', name) });
                }
                return true;
            }
            closeParts();
            const gen = `${st.mtimeMs}:${st.size}`;
            parts = { gen, file };
            post({ type: 'pdfFile', label: name, size: st.size, gen });
            return true;
        };

        const load = async (tries: number): Promise<void> => {
            if (closed) {
                return;
            }
            if (await loadParts(tries)) {
                return;
            }
            closeParts();
            let bytes: Uint8Array;
            try {
                bytes = await vscode.workspace.fs.readFile(uri);
            } catch {
                if (tries > 0) {
                    later(tries - 1);
                } else {
                    post({ type: 'error', message: vscode.l10n.t('Refolio: could not read {0}.', name) });
                }
                return;
            }
            if (!complete(bytes) && tries > 0) {
                later(tries - 1);                        // still being written (refolio make writes in place)
                return;
            }
            // A plain Uint8Array: postMessage carries it as binary, without the base64 round trip. Not the Buffer
            // readFile gives on Node: JSON.stringify calls Buffer.toJSON first (a number per byte; a 5 MB PDF failed
            // with "RangeError: Invalid array length" in VS Code over SSH). VS Code's own viewer does the same copy.
            post({ type: 'pdf', label: name, data: new Uint8Array(bytes) });
        };
        const later = (tries: number, wait = 300): void => {
            clearTimeout(timer);
            timer = setTimeout(() => void load(tries), wait);
        };
        const watcher = vscode.workspace.createFileSystemWatcher(
            new vscode.RelativePattern(vscode.Uri.joinPath(uri, '..'), name));
        subs.push(watcher, watcher.onDidChange(() => later(10, 150)), watcher.onDidCreate(() => later(10, 150)));
        panel.onDidDispose(() => {
            closed = true;
            if (this.active === shown) {
                this.active = undefined;
                this.showStatus();
            }
            clearTimeout(timer);
            closeParts();
            subs.forEach((d) => d.dispose());
        });
        void load(10);
    }

    private html(w: vscode.Webview): string {
        const n = nonce();
        const uri = (f: string): vscode.Uri => w.asWebviewUri(vscode.Uri.joinPath(this.media, f));
        // PDFium's worker starts from a blob (engine.js): worker-src blob:
        const csp = [
            `default-src 'none'`,
            `img-src ${w.cspSource} blob: data:`,
            `style-src ${w.cspSource} 'unsafe-inline'`,
            // wasm-unsafe-eval: PDFium is WebAssembly
            `script-src 'nonce-${n}' ${w.cspSource} 'wasm-unsafe-eval'`,
            `worker-src ${w.cspSource} blob:`,
            `connect-src ${w.cspSource} blob:`,
            `font-src ${w.cspSource} data:`,
        ].join('; ');
        return `<!DOCTYPE html>
<html lang="${vscode.env.language}">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="${csp}">
<link rel="stylesheet" href="${uri('preview.css')}">
</head>
<body>
<div id="bar" style="display:none">
  <span id="label"></span>
  <button id="thumbs" title="${vscode.l10n.t('Page thumbnails')}">▤</button>
  <span id="spacer"></span>
  <button id="back" title="${vscode.l10n.t('Back (Alt+Left)')}" disabled>←</button>
  <button id="forward" title="${vscode.l10n.t('Forward (Alt+Right)')}" disabled>→</button>
  <button id="follow" style="display:none">⇅</button>
  <button id="out" title="${vscode.l10n.t('Zoom out')}">−</button>
  <button id="fit" title="${vscode.l10n.t('Fit to width')}">⤢</button>
  <button id="in" title="${vscode.l10n.t('Zoom in')}">＋</button>
  <button id="toc" title="${vscode.l10n.t('Bookmarks')}" style="display:none">☰</button>
  <span id="pages"></span>
</div>
<div id="outline"></div>
<div id="stale"><span id="stale-text"></span><button id="stale-run"></button><button id="stale-mark" class="secondary"></button><button id="stale-close" class="close">×</button></div>
<div id="view"><div id="pages-host"></div></div>
<div id="message"></div>
<script nonce="${n}" type="module" src="${uri('preview.js')}"></script>
</body>
</html>`;
    }
}

function isPage(v: Shown, text: string): boolean {
    const n = Number(text);
    return !!v.labels?.includes(text) || (Number.isInteger(n) && n >= 1 && n <= v.pageCount);
}

async function goToPage(v: Shown): Promise<void> {
    const page = await vscode.window.showInputBox({
        prompt: vscode.l10n.t('Type a page number between 1 and {0}, or a page label', v.pageCount),
        value: v.labels?.[v.page - 1] || String(v.page),
        validateInput: (t) => isPage(v, t.trim()) ? undefined : vscode.l10n.t('This document has no page {0}.', t),
    });
    if (page) {
        v.post({ type: 'goToPage', page: page.trim() });
    }
}

async function goToSection(v: Shown): Promise<void> {
    if (!v.outline.length) {
        void vscode.window.showInformationMessage(vscode.l10n.t('This PDF has no bookmarks.'));
        return;
    }
    const pick = await vscode.window.showQuickPick(v.outline.map((it, index) => ({
        label: '\u00a0'.repeat(it.level * 4) + it.title,
        description: it.page ? vscode.l10n.t('Page {0}', v.labels?.[it.page - 1] || it.page) : undefined,
        index,
    })), { placeHolder: vscode.l10n.t('Go to a section of the document'), matchOnDescription: true });
    if (pick) {
        v.post({ type: 'goToOutline', index: pick.index });
    }
}

async function selectZoom(v: Shown): Promise<void> {
    const pick = await vscode.window.showQuickPick([
        { label: vscode.l10n.t('Automatic'), value: 'auto' },
        { label: vscode.l10n.t('Fit Width'), value: 'width' },
        { label: vscode.l10n.t('Fit Page'), value: 'page' },
        ...[0.5, 0.75, 1, 1.25, 1.5, 2, 3, 4].map((z) => ({ label: `${z * 100}%`, value: String(z) })),
    ], { placeHolder: vscode.l10n.t('Select Zoom Level') });
    if (pick) {
        v.post({ type: 'zoom', value: pick.value });
    }
}

async function askPassword(v: Shown, incorrect: boolean): Promise<void> {
    const password = await vscode.window.showInputBox({
        password: true,
        ignoreFocusOut: true,
        prompt: incorrect ? vscode.l10n.t('Wrong password. Enter the password of {0} again.', v.name)
            : vscode.l10n.t('The PDF is protected by a password. Enter it to open {0}.', v.name),
    });
    v.post({ type: 'password', password });
    if (typeof password !== 'string') {
        // the webview stops opening and shows nothing itself: the message is the host's (localised)
        v.post({ type: 'error', message: vscode.l10n.t('{0} was not opened: no password was given.', v.name) });
    }
}

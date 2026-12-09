// pdfView.ts — Refolio's PDF viewer (custom editor `refolio.pdf`), the same pdf.js screen as Octavo's `octavo.pdf`.
//
// media/preview.js, media/preview.css and scripts/copy-pdfjs.mjs began as copies of Octavo's (same author, MIT), with
// pdfjs-dist at the same version. Since 2026-12-08 preview.js draws pages lazily (only near the screen) and takes the
// PDF as bytes (base64 still read); Octavo's copy has not followed.
// Octavo's extra controls (follow the cursor, the stale-analysis band) exist in the page but stay hidden here.
// Shared with Octavo (12-09): Octavo ships a pinned copy of media/preview.js and preview.css, unchanged, with its own
// host html (the in-page bar shown) and its own messages (pdf with timing, state, sync, follow, busy, stale). So the two
// files carry no Refolio-only assumption (what is hidden here is hidden by this html), the message protocol stays
// backward compatible, and Octavo's session is told when they change, to copy them again.
// Which of the two viewers opens a PDF is decided in viewer.ts (the same rule as in Octavo).
import * as path from 'path';
import * as vscode from 'vscode';

export const PDF_VIEW_TYPE = 'refolio.pdf';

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
            vscode.commands.registerCommand('refolio.pdf.zoomIn', on((v) => v.post({ type: 'zoom', value: 'in' }))),
            vscode.commands.registerCommand('refolio.pdf.zoomOut', on((v) => v.post({ type: 'zoom', value: 'out' }))),
            // one button that cycles: automatic -> fit width -> whole page -> automatic (a set zoom goes to automatic)
            vscode.commands.registerCommand('refolio.pdf.fitWidth', on((v) => v.post({ type: 'zoom', value: 'cycle' }))),
            vscode.commands.registerCommand('refolio.pdf.selectZoom', on((v) => selectZoom(v))),
            vscode.commands.registerCommand('refolio.pdf.saveAs', on(() => vscode.commands.executeCommand('workbench.action.files.saveAs'))));
    }

    private active: Shown | undefined;
    private hasOutline = false;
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
            } else if (m?.type === 'askPage') {
                void goToPage(shown);
            } else if (m?.type === 'password') {
                void askPassword(shown, !!m.incorrect);
            }
        }), panel.onDidChangeViewState(() => focus()));

        const load = async (tries: number): Promise<void> => {
            if (closed) {
                return;
            }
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
            subs.forEach((d) => d.dispose());
        });
        void load(10);
    }

    private html(w: vscode.Webview): string {
        const n = nonce();
        const uri = (f: string): vscode.Uri => w.asWebviewUri(vscode.Uri.joinPath(this.media, f));
        // pdf.js starts its worker from a blob: script-src by nonce, worker-src blob:
        const csp = [
            `default-src 'none'`,
            `img-src ${w.cspSource} blob: data:`,
            `style-src ${w.cspSource} 'unsafe-inline'`,
            // wasm-unsafe-eval: pdf.js's JPEG 2000 / JBIG2 / colour-profile decoders are WebAssembly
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
  <span id="spacer"></span>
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
}

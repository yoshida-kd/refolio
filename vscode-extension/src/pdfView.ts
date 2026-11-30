// pdfView.ts — Refolio's PDF viewer (custom editor `refolio.pdf`), the same pdf.js screen as Octavo's `octavo.pdf`.
//
// media/preview.js, media/preview.css and scripts/copy-pdfjs.mjs are copies of Octavo's (same author, MIT), with
// pdfjs-dist at the same version, so the two viewers look and behave the same. Keep them in step when one changes.
// Octavo's extra controls (follow the cursor, the stale-analysis band) exist in the page but stay hidden here.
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

export class PdfViewProvider implements vscode.CustomReadonlyEditorProvider {
    static register(context: vscode.ExtensionContext): vscode.Disposable {
        return vscode.window.registerCustomEditorProvider(
            PDF_VIEW_TYPE, new PdfViewProvider(vscode.Uri.joinPath(context.extensionUri, 'media')),
            // enableFindWidget: Ctrl+F (Cmd+F) searches the PDF's text, including Refolio's text layer
            { webviewOptions: { retainContextWhenHidden: true, enableFindWidget: true } });
    }

    constructor(private readonly media: vscode.Uri) {}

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
        subs.push(w.onDidReceiveMessage((m: { type?: string; url?: string }) => {
            if (m?.type === 'open' && typeof m.url === 'string' && /^(https?|mailto):/i.test(m.url)) {
                void vscode.env.openExternal(vscode.Uri.parse(m.url));
            } else if (m?.type === 'ready') {
                ready = true;
                queued.splice(0).forEach((q) => void w.postMessage(q));
            }
        }));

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
            post({ type: 'pdf', label: name, data: Buffer.from(bytes).toString('base64') });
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
            `script-src 'nonce-${n}' ${w.cspSource}`,
            `worker-src ${w.cspSource} blob:`,
            `connect-src ${w.cspSource} blob:`,
            `font-src ${w.cspSource}`,
        ].join('; ');
        return `<!DOCTYPE html>
<html lang="${vscode.env.language}">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="${csp}">
<link rel="stylesheet" href="${uri('preview.css')}">
</head>
<body>
<div id="bar">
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

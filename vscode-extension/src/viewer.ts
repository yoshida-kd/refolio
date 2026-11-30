// viewer.ts — which viewer opens a PDF. The same rule lives in Octavo (shared both ways, docs/PLAN.md):
//   1. the user's association for *.pdf (workbench.editorAssociations), if it names Octavo's or Refolio's viewer
//   2. else Octavo's viewer (octavo.pdf) when Octavo is installed
//   3. else Refolio's own viewer (refolio.pdf)
import * as vscode from 'vscode';

const OCTAVO = 'yoshida-kd.octavo';
const OURS = new Set(['octavo.pdf', 'refolio.pdf']);

function associated(): string | undefined {
    const a = vscode.workspace.getConfiguration('workbench').get<unknown>('editorAssociations');
    if (Array.isArray(a)) {                                   // the old form: [{ viewType, filenamePattern }]
        const hit = a.find((x) => x && OURS.has(x.viewType) && /\*\.pdf$/i.test(String(x.filenamePattern)));
        return hit?.viewType;
    }
    if (a && typeof a === 'object') {
        for (const [pattern, viewType] of Object.entries(a as Record<string, string>)) {
            if (/\*\.pdf$/i.test(pattern) && OURS.has(viewType)) {
                return viewType;
            }
        }
    }
    return undefined;
}

function available(viewType: string): boolean {
    if (viewType === 'octavo.pdf') {
        return vscode.extensions.getExtension(OCTAVO) !== undefined;
    }
    return viewType === 'refolio.pdf';                         // always here (this extension)
}

export function viewerFor(): string | undefined {
    const a = associated();
    if (a && available(a)) {
        return a;
    }
    if (available('octavo.pdf')) {
        return 'octavo.pdf';
    }
    return available('refolio.pdf') ? 'refolio.pdf' : undefined;
}

export async function openPdf(uri: vscode.Uri): Promise<void> {
    const v = viewerFor();
    if (v) {
        await vscode.commands.executeCommand('vscode.openWith', uri, v);
    } else {
        await vscode.commands.executeCommand('vscode.open', uri);
    }
}

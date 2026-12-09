// extension.ts — commands and the sidebar. Every action is one `refolio ... --json` run (cli.ts).
import * as fs from 'fs';
import * as path from 'path';
import * as vscode from 'vscode';
import { cliVersion, DocsResult, DoctorResult, MakeResult, refolioCommand, run } from './cli';
import * as runtime from './runtime';
import { describeFolder, Job, Tree } from './tree';
import { badName, collect, DEFAULT_NAME, hasPdfsBelow, namePattern, OutputRule, outputDir, outputFor } from './output';
import { PdfViewProvider } from './pdfView';
import { openPdf } from './viewer';

let out: vscode.OutputChannel;
let tree: Tree;

export function activate(context: vscode.ExtensionContext): void {
    runtime.init(context);
    out = vscode.window.createOutputChannel('Refolio');
    tree = new Tree();
    context.subscriptions.push(
        out,
        vscode.window.registerTreeDataProvider('refolio.main', tree),
        PdfViewProvider.register(context),
        vscode.commands.registerCommand('refolio.make', (uri?: vscode.Uri) => make(uri)),
        vscode.commands.registerCommand('refolio.makeFolder', (uri?: vscode.Uri) => makeFolder(uri)),
        vscode.commands.registerCommand('refolio.setOutputFolder', () => setOutputFolder()),
        vscode.commands.registerCommand('refolio.setOutputName', () => setOutputName()),
        vscode.commands.registerCommand('refolio.toggleSuperResolution', () => toggle('superResolution')),
        vscode.commands.registerCommand('refolio.toggleTextLayer', () => toggle('textLayer')),
        vscode.commands.registerCommand('refolio.toggleCompact', () => toggle('compact')),
        vscode.commands.registerCommand('refolio.toggleFast', () => toggle('fast')),
        vscode.commands.registerCommand('refolio.setQuality', () => setQuality()),
        vscode.commands.registerCommand('refolio.setup', () => setup()),
        vscode.commands.registerCommand('refolio.doctor', () => doctor(false)),
        vscode.commands.registerCommand('refolio.doctorGpu', () => doctor(true)),
        vscode.commands.registerCommand('refolio.showDocs', () => showDocs()),
        vscode.commands.registerCommand('refolio.refresh', () => refreshStatus()),
        vscode.commands.registerCommand('refolio.openResult', (uri: vscode.Uri) => openPdf(uri)),
        vscode.workspace.onDidChangeConfiguration((e) => {
            if (e.affectsConfiguration('refolio.command')) {
                void refreshStatus();
            } else if (e.affectsConfiguration('refolio')) {
                tree.refresh();                            // the settings shown in the sidebar
            }
        }),
    );
    void refreshStatus();
}

export function deactivate(): void { /* nothing held */ }

function report(e: unknown): void {
    if (e instanceof vscode.CancellationError) {
        return;
    }
    const msg = e instanceof Error ? e.message : String(e);
    out.appendLine(msg);
    void vscode.window.showErrorMessage(`Refolio: ${msg}`);
}

let updateTried = false;

async function refreshStatus(): Promise<void> {
    const cmd = refolioCommand();
    tree.doctor = undefined;
    tree.problem = undefined;
    if (cmd) {
        let v = await cliVersion(cmd);
        const explicit = !!vscode.workspace.getConfiguration('refolio').get<string>('command', '');
        const own = !explicit && cmd === runtime.envRefolio();
        // the environment from an earlier version of the extension: update it once, at start (it is ours)
        if (own && v && v !== runtime.extensionVersion() && !runtime.customInstall() && !updateTried) {
            updateTried = true;
            try {
                await runtime.update(out);
                v = await cliVersion(cmd);
            } catch (e) {
                report(e);
            }
        }
        runtime.exposeOnPath(own && !!v && (v === runtime.extensionVersion() || runtime.customInstall()));
        if (v && (explicit || v === runtime.extensionVersion())) {
            try {
                tree.doctor = await run<DoctorResult>(['doctor']);
            } catch (e) {
                tree.problem = e instanceof Error ? e.message : String(e);
            }
        } else if (v) {
            tree.problem = vscode.l10n.t('refolio {0} is installed; this extension needs {1}', v, runtime.extensionVersion());
        }
    }
    void vscode.commands.executeCommand('setContext', 'refolio.ready', !!tree.doctor);
    tree.refresh();
}

/** Ready to run, or offers to set up. */
async function ensureReady(): Promise<boolean> {
    if (tree.doctor) {
        return true;
    }
    await refreshStatus();
    if (tree.doctor) {
        return true;
    }
    const go = vscode.l10n.t('Set up');
    const pick = await vscode.window.showInformationMessage(
        vscode.l10n.t('Refolio needs a one-time set up: uv downloads Python and Refolio into VS Code\'s storage for this extension. Nothing else is installed.'),
        go);
    if (pick !== go) {
        return false;
    }
    await setup();
    return !!tree.doctor;
}

async function setup(): Promise<void> {
    try {
        await runtime.setup(out);
        await refreshStatus();
        if (tree.doctor) {
            void vscode.window.showInformationMessage(vscode.l10n.t('Refolio {0} is ready.', tree.doctor.version));
        }
    } catch (e) {
        report(e);
    }
}

function rule(): OutputRule {
    const conf = vscode.workspace.getConfiguration('refolio');
    return { folder: conf.get<string>('outputFolder', ''), name: conf.get<string>('outputName', DEFAULT_NAME) };
}

interface MakeOptions { quality: number; useSr: boolean; useOcr: boolean; compact: boolean; fast: boolean; size: string }

/** Before a run: installs, after asking, what the settings turn on (once a session). */
async function prepare(): Promise<MakeOptions> {
    const conf = vscode.workspace.getConfiguration('refolio');
    // on (the default): used when the engine is installed (the first setup installs it); off: never
    const useSr = conf.get<boolean>('superResolution', true);
    if (useSr && tree.doctor && !tree.doctor.sr.engine && !srAsked) {
        srAsked = true;                                  // asked once a session; declined: pages stay as scanned
        await setupSr();
    }
    // the text layer is off by default (about 0.5 GB on disk, and it about doubles the time); turned on, the text
    // recognition is installed after asking
    const useOcr = conf.get<boolean>('textLayer', false);
    if (useOcr && tree.doctor && !tree.doctor.ocr.engine && !ocrAsked) {
        ocrAsked = true;
        await setupOcr();
    }
    return { quality: conf.get<number>('quality', 80), useSr, useOcr, compact: conf.get<boolean>('compact', true),
        fast: conf.get<boolean>('fast', false),
        size: conf.get<string>('paperSize', 'auto') };
}

function stageName(stage?: string): string {
    return stage === 'ocr' ? vscode.l10n.t('reading the text')
        : stage === 'sr' ? vscode.l10n.t('super-resolution')
        : stage === 'analyse' ? vscode.l10n.t('looking at the scans') : vscode.l10n.t('making the pages');
}

/** One `refolio make`, shown as a job in the sidebar. Throws on failure (a cancelled run removes its half-written
 * result). */
async function makeOne(src: string, dst: string, opts: MakeOptions,
    token: vscode.CancellationToken, onProgress: (message: string, fraction: number) => void): Promise<MakeResult> {
    const job: Job = { src, dst, state: 'running', done: 0, total: 0 };
    tree.jobs.push(job);
    tree.refresh();
    try {
        fs.mkdirSync(path.dirname(dst), { recursive: true });
        const args = ['make', src, dst, '--quality', String(opts.quality), '--sr', opts.useSr ? 'auto' : 'off',
            '--ocr', opts.useOcr ? 'auto' : 'off', '--size', opts.size, '--compact', opts.compact ? 'on' : 'off',
            // only when on: a refolio older than the option (the CLI set up for an earlier extension) still runs
            ...(opts.fast ? ['--fast', 'on'] : [])];
        const r = await run<MakeResult>(args, {
            token,
            onProgress: (p) => {
                onProgress(`${stageName(p.stage)} ${p.done}/${p.total}`, p.total ? p.done / p.total : 0);
                job.done = p.done;
                job.total = p.total;
                tree.refresh();
            },
        });
        job.state = 'done';
        job.total = r.pages;
        tree.refresh();
        return r;
    } catch (e) {
        job.state = e instanceof vscode.CancellationError ? 'cancelled' : 'failed';
        job.message = e instanceof Error ? e.message : String(e);
        tree.refresh();
        if (e instanceof vscode.CancellationError && fs.existsSync(dst)) {
            fs.rmSync(dst, { force: true });               // half-written
        }
        throw e;
    }
}

async function make(uri?: vscode.Uri): Promise<void> {
    if (!uri) {
        const picked = await vscode.window.showOpenDialog({
            canSelectMany: false,
            filters: { PDF: ['pdf'] },
            openLabel: vscode.l10n.t('Make a clean PDF'),
        });
        uri = picked?.[0];
    }
    if (!uri || !(await ensureReady())) {
        return;
    }
    const src = uri.fsPath;
    if (badName(rule().name)) {
        report(new Error(vscode.l10n.t('The file name pattern cannot be used: change it in the sidebar.')));
        return;
    }
    const dst = outputFor(src, rule());
    if (path.resolve(dst) === path.resolve(src)) {
        report(new Error(vscode.l10n.t('The result would overwrite the scan: change the output folder or the file name in the sidebar.')));
        return;
    }
    if (fs.existsSync(dst)) {
        const yes = vscode.l10n.t('Replace');
        if (await vscode.window.showWarningMessage(vscode.l10n.t('{0} exists. Replace it?', path.basename(dst)),
            { modal: true }, yes) !== yes) {
            return;
        }
    }
    const opts = await prepare();
    await vscode.window.withProgress({
        location: vscode.ProgressLocation.Notification,
        title: vscode.l10n.t('Refolio: {0}', path.basename(src)),
        cancellable: true,
    }, async (progress, token) => {
        try {
            let last = 0;
            const r = await makeOne(src, dst, opts, token, (message, f) => {
                progress.report({ message, increment: Math.max(0, (f - last) * 100) });
                last = f;
            });
            const open = vscode.l10n.t('Open');
            let msg = vscode.l10n.t('Wrote {0} ({1} pages, {2} s).', path.basename(r.dst), String(r.pages), String(r.seconds));
            if (r.sr) {
                msg += ' ' + vscode.l10n.t('Super-resolution: {0} pages used, {1} kept as scanned by the glyph guard.',
                    String(r.sr.accepted), String(r.sr.rejected));
                if (r.sr.error) {
                    msg += ' ' + vscode.l10n.t('It stopped: {0}', r.sr.error);
                }
            }
            void vscode.window.showInformationMessage(msg, open)
                .then((p) => { if (p === open) { void openPdf(vscode.Uri.file(r.dst)); } });
        } catch (e) {
            report(e);
        }
    });
}

/** Every PDF in a folder (and its subfolders, if asked), one after another. */
async function makeFolder(uri?: vscode.Uri): Promise<void> {
    if (!uri) {
        const picked = await vscode.window.showOpenDialog({
            canSelectFiles: false,
            canSelectFolders: true,
            canSelectMany: false,
            openLabel: vscode.l10n.t('Make clean PDFs of this folder'),
        });
        uri = picked?.[0];
    }
    if (!uri || !(await ensureReady())) {
        return;
    }
    const root = uri.fsPath;
    const r = rule();
    if (badName(r.name)) {
        report(new Error(vscode.l10n.t('The file name pattern cannot be used: change it in the sidebar.')));
        return;
    }
    let recursive = false;
    if (hasPdfsBelow(root, r)) {
        const only = collect(root, r, false).items.length;
        const all = collect(root, r, true).items.length;
        const here = vscode.l10n.t('This folder only ({0} PDFs)', String(only));
        const below = vscode.l10n.t('Including subfolders ({0} PDFs)', String(all));
        const pick = await vscode.window.showQuickPick([here, below],
            { placeHolder: vscode.l10n.t('Which PDFs of {0}?', path.basename(root)) });
        if (!pick) {
            return;
        }
        recursive = pick === below;
    }
    const batch = collect(root, r, recursive);
    let items = batch.items;
    if (!items.length) {
        void vscode.window.showInformationMessage(vscode.l10n.t('There are no scans to make in {0}.', path.basename(root)));
        return;
    }
    if (items.some(([s, d]) => path.resolve(s) === path.resolve(d))) {
        report(new Error(vscode.l10n.t('The result would overwrite the scan: change the output folder or the file name in the sidebar.')));
        return;
    }
    let skipped = 0;
    if (batch.existing) {
        const skip = vscode.l10n.t('Skip them');
        const redo = vscode.l10n.t('Make them again');
        const pick = await vscode.window.showWarningMessage(
            vscode.l10n.t('{0} of the {1} PDFs have been made already.', String(batch.existing), String(items.length)),
            { modal: true }, skip, redo);
        if (!pick) {
            return;
        }
        if (pick === skip) {
            const before = items.length;
            items = items.filter(([, d]) => !fs.existsSync(d));
            skipped = before - items.length;
        }
    }
    if (!items.length) {
        void vscode.window.showInformationMessage(vscode.l10n.t('All PDFs in {0} have been made already.', path.basename(root)));
        return;
    }
    const opts = await prepare();
    let made = 0;
    const failed: string[] = [];
    await vscode.window.withProgress({
        location: vscode.ProgressLocation.Notification,
        title: vscode.l10n.t('Refolio: {0}', path.basename(root)),
        cancellable: true,
    }, async (progress, token) => {
        let last = 0;
        for (const [i, [src, dst]] of items.entries()) {
            if (token.isCancellationRequested) {
                break;
            }
            const head = `${i + 1}/${items.length} ${path.basename(src)}`;
            try {
                await makeOne(src, dst, opts, token, (message, f) => {
                    const total = (i + f) / items.length;
                    progress.report({ message: `${head} — ${message}`, increment: Math.max(0, (total - last) * 100) });
                    last = total;
                });
                made++;
            } catch (e) {
                if (e instanceof vscode.CancellationError) {
                    break;
                }
                failed.push(path.basename(src));
                out.appendLine(`${src}: ${e instanceof Error ? e.message : String(e)}`);
            }
        }
    });
    const parts = [vscode.l10n.t('Made {0} of {1} PDFs.', String(made), String(items.length))];
    if (skipped) {
        parts.push(vscode.l10n.t('{0} made before were skipped.', String(skipped)));
    }
    if (failed.length) {
        parts.push(vscode.l10n.t('Failed: {0} (see the "Refolio" output).', failed.join(', ')));
    }
    const show = vscode.l10n.t('Show the folder');
    const where = outputDir(path.join(root, 'x.pdf'), r, root);
    const msg = parts.join(' ');
    const shown = failed.length ? vscode.window.showWarningMessage(msg, show) : vscode.window.showInformationMessage(msg, show);
    void shown.then((p) => {
        if (p === show) {
            void vscode.commands.executeCommand('revealFileInOS', vscode.Uri.file(fs.existsSync(where) ? where : root));
        }
    });
}

// ---- settings from the sidebar (a person never needs the settings editor or a command)

async function setConf(key: string, value: unknown): Promise<void> {
    await vscode.workspace.getConfiguration('refolio').update(key, value, vscode.ConfigurationTarget.Global);
}

async function setOutputFolder(): Promise<void> {
    const cur = rule().folder;
    const beside = vscode.l10n.t('Beside the scan');
    const out = vscode.l10n.t('In an "out" folder beside the scan');
    const named = vscode.l10n.t('In a folder beside the scan, with a name of your choice…');
    const fixed = vscode.l10n.t('In one folder I choose…');
    const pick = await vscode.window.showQuickPick([beside, out, named, fixed], {
        placeHolder: vscode.l10n.t('Where should the clean PDFs go? (now: {0})', describeFolder(cur)),
    });
    if (pick === beside) {
        await setConf('outputFolder', '');
    } else if (pick === out) {
        await setConf('outputFolder', 'out');
    } else if (pick === named) {
        const name = await vscode.window.showInputBox({
            prompt: vscode.l10n.t('The name of the folder made beside each scan'),
            value: cur && !path.isAbsolute(cur) ? cur : 'out',
            validateInput: (v) => (!v.trim() || path.isAbsolute(v.trim()) || v.includes('..'))
                ? vscode.l10n.t('A folder name, such as out') : undefined,
        });
        if (name !== undefined) {
            await setConf('outputFolder', name.trim());
        }
    } else if (pick === fixed) {
        const picked = await vscode.window.showOpenDialog({
            canSelectFiles: false, canSelectFolders: true, canSelectMany: false,
            openLabel: vscode.l10n.t('Put the clean PDFs here'),
        });
        if (picked?.[0]) {
            await setConf('outputFolder', picked[0].fsPath);
        }
    }
}

async function setOutputName(): Promise<void> {
    const cur = namePattern(rule().name);
    const v = await vscode.window.showInputBox({
        prompt: vscode.l10n.t('The name of a clean PDF. {name} is the name of the scan.'),
        value: cur,
        validateInput: (v) => {
            if (badName(v)) {
                return vscode.l10n.t('A file name cannot contain / \\ < > : " | ? *');
            }
            return { message: vscode.l10n.t('book.pdf → {0}', path.basename(outputFor('book.pdf', { folder: '', name: v }))),
                severity: vscode.InputBoxValidationSeverity.Info };
        },
    });
    if (v !== undefined) {
        await setConf('outputName', namePattern(v));
    }
}

async function toggle(key: 'superResolution' | 'textLayer' | 'compact' | 'fast'): Promise<void> {
    const conf = vscode.workspace.getConfiguration('refolio');
    await setConf(key, !conf.get<boolean>(key, key !== 'textLayer' && key !== 'fast'));
}

async function setQuality(): Promise<void> {
    const cur = vscode.workspace.getConfiguration('refolio').get<number>('quality', 80);
    const v = await vscode.window.showInputBox({
        prompt: vscode.l10n.t('Image quality of the pages, 30 to 100 (higher makes larger files; 80 is the default)'),
        value: String(cur),
        validateInput: (v) => /^\d+$/.test(v.trim()) && +v >= 30 && +v <= 100 ? undefined
            : vscode.l10n.t('A number from 30 to 100'),
    });
    if (v !== undefined) {
        await setConf('quality', Number(v.trim()));
    }
}

let srAsked = false;
let ocrAsked = false;

/** Install the text recognition (`refolio setup --ocr`, NDLOCR-Lite and its models), after asking. */
async function setupOcr(): Promise<boolean> {
    const go = vscode.l10n.t('Install');
    if (await vscode.window.showInformationMessage(
        vscode.l10n.t('The text layer is on, but the text recognition (NDLOCR-Lite, about 0.5 GB) is not installed. Install it?'),
        go) !== go) {
        return false;
    }
    try {
        await vscode.window.withProgress({
            location: vscode.ProgressLocation.Notification,
            title: vscode.l10n.t('Refolio: installing the text recognition'),
        }, () => run<Record<string, string>>(['setup', '--ocr'], { env: { REFOLIO_UV: runtime.uvPath() } }));
        await refreshStatus();
        return !!tree.doctor?.ocr.engine;
    } catch (e) {
        report(e);
        return false;
    }
}

/** Install the super-resolution engine (`refolio setup --sr`), after asking. */
async function setupSr(): Promise<boolean> {
    const go = vscode.l10n.t('Install');
    if (await vscode.window.showInformationMessage(
        vscode.l10n.t('Super-resolution is on, but its engine (Real-ESRGAN, about 47 MB) is not installed. Install it?'),
        go) !== go) {
        return false;
    }
    try {
        await vscode.window.withProgress({
            location: vscode.ProgressLocation.Notification,
            title: vscode.l10n.t('Refolio: installing the super-resolution engine'),
        }, () => run<Record<string, string>>(['setup', '--sr']));
        await refreshStatus();
        return !!tree.doctor?.sr.engine;
    } catch (e) {
        report(e);
        return false;
    }
}

async function doctor(gpu: boolean): Promise<void> {
    if (!(await ensureReady())) {
        return;
    }
    try {
        const r = await vscode.window.withProgress({
            location: vscode.ProgressLocation.Notification,
            title: gpu ? vscode.l10n.t('Refolio: checking the GPU') : vscode.l10n.t('Refolio: checking'),
        }, () => run<DoctorResult>(gpu ? ['doctor', '--gpu'] : ['doctor']));
        out.show(true);
        out.appendLine(JSON.stringify(r, null, 2));
        if (gpu) {
            if (!r.sr.engine) {
                void vscode.window.showWarningMessage(vscode.l10n.t('The super-resolution engine is not installed.'));
            } else if (r.sr.ok) {
                void vscode.window.showInformationMessage(vscode.l10n.t('GPU works: {0}',
                    (r.sr.gpus ?? []).map((g) => g.name).join(', ') || '?'));
            } else {
                void vscode.window.showWarningMessage(vscode.l10n.t('GPU does not work: {0}', String(r.sr.error ?? '')));
            }
        }
    } catch (e) {
        report(e);
    }
}

async function showDocs(): Promise<void> {
    if (!(await ensureReady())) {
        return;
    }
    try {
        const r = await run<DocsResult>(['docs']);
        const doc = await vscode.workspace.openTextDocument({ language: 'markdown', content: r.text });
        await vscode.window.showTextDocument(doc, { preview: true });
    } catch (e) {
        report(e);
    }
}

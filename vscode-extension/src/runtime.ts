// runtime.ts — the Python environment the extension builds and keeps, with uv.
//
// The .vsix for each OS carries the uv binary (bin/uv, put there by scripts/fetch-uv.mjs at packaging). Set up:
//   uv venv <globalStorage>/env --python 3.12 --python-preference only-managed
//   uv pip install --python <env> refolio==<this extension's version>
//   refolio setup --ocr        (NDLOCR-Lite in its own environment, with the same uv: REFOLIO_UV)
// so the user installs nothing by hand: uv downloads its own Python. The setting refolio.installFrom replaces the
// requirement (e.g. `-e /path/to/refolio-dev` while developing, before the version is on PyPI).
// The env's bin folder is prepended to PATH in VS Code's terminals, so AI agents running there find `refolio`.
import * as cp from 'child_process';
import * as fs from 'fs';
import * as path from 'path';
import * as vscode from 'vscode';

const PYTHON = '3.12';
let ctx: vscode.ExtensionContext | undefined;

export function init(context: vscode.ExtensionContext): void {
    ctx = context;
    exposeOnPath();
}

function envDir(): string | undefined {
    return ctx ? path.join(ctx.globalStorageUri.fsPath, 'env') : undefined;
}

function binDir(env: string): string {
    return process.platform === 'win32' ? path.join(env, 'Scripts') : path.join(env, 'bin');
}

/** The refolio inside the extension's environment (it may not exist yet). */
export function envRefolio(): string | undefined {
    const env = envDir();
    if (!env) {
        return undefined;
    }
    return path.join(binDir(env), process.platform === 'win32' ? 'refolio.exe' : 'refolio');
}

function envPython(env: string): string {
    return path.join(binDir(env), process.platform === 'win32' ? 'python.exe' : 'python');
}

/** The uv carried in the .vsix, else uv on PATH. */
export function uvPath(): string {
    const exe = process.platform === 'win32' ? 'uv.exe' : 'uv';
    if (ctx) {
        const bundled = path.join(ctx.extensionPath, 'bin', exe);
        if (fs.existsSync(bundled)) {
            // the .vsix is a zip, and unpacking it may drop the executable bit (macOS, Linux): set it again
            if (process.platform !== 'win32') {
                try {
                    fs.chmodSync(bundled, 0o755);
                } catch {
                    // a read-only install: run it as it is
                }
            }
            return bundled;
        }
    }
    return exe;
}

/** The version of the refolio CLI this extension needs: `refolioCli` in package.json (a beta of the CLI, 0.1.0b1,
 * goes with the extension 0.1.0 published as a pre-release: the Marketplace takes only major.minor.patch). */
export function extensionVersion(): string {
    const p = ctx?.extension.packageJSON;
    return String(p?.refolioCli ?? p?.version ?? '0.0.0');
}

function requirement(): string[] {
    const from = (vscode.workspace.getConfiguration('refolio').get<string>('installFrom', '') || '').trim();
    if (from) {
        return from.startsWith('-e ') ? ['-e', from.slice(3).trim()] : [from];
    }
    return [`refolio==${extensionVersion()}`];
}

function exposeOnPath(): void {
    const env = envDir();
    if (!ctx || !env) {
        return;
    }
    const col = ctx.environmentVariableCollection;
    col.clear();
    if (fs.existsSync(envRefolio()!)) {
        col.prepend('PATH', binDir(env) + path.delimiter);
        col.description = vscode.l10n.t('Adds Refolio\'s `refolio` command to the terminal.');
    }
}

function step(out: vscode.OutputChannel, cmd: string, args: string[], token?: vscode.CancellationToken,
    env: Record<string, string> = {}): Promise<void> {
    out.appendLine(`$ ${cmd} ${args.join(' ')}`);
    return new Promise((resolve, reject) => {
        const child = cp.spawn(cmd, args, { env: { ...process.env, UV_NO_PROGRESS: '1', ...env } });
        const cancel = token?.onCancellationRequested(() => child.kill());
        child.stdout.on('data', (d) => out.append(String(d)));
        child.stderr.on('data', (d) => out.append(String(d)));
        child.on('error', (e) => { cancel?.dispose(); reject(e); });
        child.on('close', (code) => {
            cancel?.dispose();
            if (token?.isCancellationRequested) {
                reject(new vscode.CancellationError());
            } else if (code === 0) {
                resolve();
            } else {
                reject(new Error(vscode.l10n.t('{0} failed (exit {1}). See the "Refolio" output.', path.basename(cmd), String(code))));
            }
        });
    });
}

/** Build (or rebuild) the environment. */
export async function setup(out: vscode.OutputChannel): Promise<void> {
    const env = envDir();
    if (!env) {
        throw new Error('not initialised');
    }
    const uv = uvPath();
    out.show(true);
    await vscode.window.withProgress({
        location: vscode.ProgressLocation.Notification,
        title: vscode.l10n.t('Refolio: setting up'),
        cancellable: true,
    }, async (progress, token) => {
        progress.report({ message: vscode.l10n.t('Python {0}', PYTHON) });
        await step(out, uv, ['venv', env, '--python', PYTHON, '--python-preference', 'only-managed', '--allow-existing'], token);
        progress.report({ message: requirement().join(' ') });
        await step(out, uv, ['pip', 'install', '--python', envPython(env), ...requirement()], token);
        // the text recognition (NDLOCR-Lite, about 0.5 GB) is not installed here: it is off by default and
        // installed when the text layer is turned on (extension.ts setupOcr)
        // super-resolution is on by default; a machine without Vulkan simply leaves pages as scanned
        progress.report({ message: vscode.l10n.t('super-resolution engine (Real-ESRGAN)') });
        await step(out, envRefolio()!, ['setup', '--sr'], token);
    });
    exposeOnPath();
}

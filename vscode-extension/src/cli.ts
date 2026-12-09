// cli.ts — running `refolio ... --json` and the types of its lines.
//
// The extension holds no state: everything goes through the CLI. The CLI prints JSON Lines on stdout: zero or more
// "progress" lines, then exactly one "result" or "error" line. The interfaces here are the contract that
// tests/test_cli_json.py pins on the Python side; change both together.
//
// Which refolio (the first that exists):
//   1. the setting refolio.command
//   2. the environment the extension built with uv (runtime.ts)
//   3. refolio on PATH
import * as cp from 'child_process';
import * as fs from 'fs';
import * as vscode from 'vscode';
import { envRefolio } from './runtime';

export interface ProgressLine {
    event: 'progress';
    done: number;
    total: number;
    /** make: "pages" (making the pages), then "ocr" (reading them) */
    stage?: string;
}

export interface MakeResult {
    src: string;
    dst: string;
    pages: number;
    seconds: number;
    /** whether the PDF got a text layer */
    ocr: boolean;
    /** only with --sr */
    sr: SrStats | null;
    /** null with --layout off */
    layout: LayoutInfo | null;
    /** the GPU the grain was smoothed on (make --gpu), or null: on the CPU */
    gpu: string | null;
}

export interface LayoutInfo {
    /** paper size of the output: "a5", "b5", "a4", ... */
    size: string;
    mm: [number, number];
    dpi: number;
    scale: number;
    /** how many scans were spreads (split into two pages) */
    spreads: number;
    /** scans (1-based) whose split is out of line with their neighbours: worth a look */
    split_check: number[];
    /** pages whose curl near the spine was flattened */
    dewarped: number;
    /** how many scans were taken from above (SV600): pages straightened between their edges, hands made white */
    overhead: number;
    /** output pages (1-based) where a hand lies on the print: left as scanned, worth a look */
    hand_check: number[];
}

export interface SrStats {
    accepted: number;
    rejected: number;
    skipped: number;
    error: string | null;
    rejected_pages: number[];
}

export interface OcrStatus {
    engine: string | null;
    gpu_runtime: boolean;
}

export interface SrStatus {
    engine: string | null;
    /** only with `doctor --gpu` */
    ok?: boolean;
    gpus?: { index: number; name: string }[];
    error?: string | null;
}

/** The settings file shared with Priorwork and Octavo (~/.config/refolio/env). Values are not shown, only where
 * each setting comes from: "env" (REFOLIO_* in the environment) or "file". */
export interface ConfigStatus {
    path: string;
    exists: boolean;
    sources: Record<string, 'env' | 'file'>;
}

export interface DoctorResult {
    version: string;
    python: string;
    platform: string;
    home: string;
    packages: { opencv: string; numpy: string; pypdfium2: string };
    ocr: OcrStatus;
    sr: SrStatus;
    config: ConfigStatus;
}

export interface DocsResult {
    text: string;
}

export class CliError extends Error {}

/** The language the CLI should print in: VS Code's display language. */
export function displayLang(): string {
    return vscode.env.language.toLowerCase().startsWith('ja') ? 'ja' : 'en';
}

export function refolioCommand(): string | undefined {
    const explicit = (vscode.workspace.getConfiguration('refolio').get<string>('command', '') || '').trim();
    if (explicit) {
        return explicit;
    }
    const env = envRefolio();
    if (env && fs.existsSync(env)) {
        return env;
    }
    return undefined;
}

/** Run refolio with --json. Resolves with the "result" line, rejects with CliError on an "error" line. */
export function run<T>(args: string[], opts: {
    onProgress?: (p: ProgressLine) => void;
    token?: vscode.CancellationToken;
    cwd?: string;
    env?: Record<string, string>;
} = {}): Promise<T> {
    const cmd = refolioCommand() ?? 'refolio';
    return new Promise<T>((resolve, reject) => {
        const child = cp.spawn(cmd, [...args, '--json'], {
            cwd: opts.cwd,
            env: { ...process.env, REFOLIO_LANG: displayLang(), PYTHONIOENCODING: 'utf-8', ...opts.env },
        });
        let buf = '';
        let stderr = '';
        let last: Record<string, unknown> | undefined;
        const cancel = opts.token?.onCancellationRequested(() => child.kill());
        child.stdout.setEncoding('utf8');
        child.stdout.on('data', (chunk: string) => {
            buf += chunk;
            let i: number;
            while ((i = buf.indexOf('\n')) >= 0) {
                const line = buf.slice(0, i).trim();
                buf = buf.slice(i + 1);
                if (!line) {
                    continue;
                }
                let d: Record<string, unknown>;
                try {
                    d = JSON.parse(line);
                } catch {
                    continue;            // not ours (a library printing to stdout)
                }
                if (d.event === 'progress') {
                    opts.onProgress?.(d as unknown as ProgressLine);
                } else {
                    last = d;
                }
            }
        });
        child.stderr.setEncoding('utf8');
        child.stderr.on('data', (chunk: string) => { stderr += chunk; });
        child.on('error', (e) => {
            cancel?.dispose();
            reject(new CliError(vscode.l10n.t('Could not start refolio ({0}). Run "Refolio: Set up".', e.message)));
        });
        child.on('close', (code) => {
            cancel?.dispose();
            if (opts.token?.isCancellationRequested) {
                reject(new vscode.CancellationError());
            } else if (last?.event === 'result') {
                const { event: _e, ...rest } = last;
                resolve(rest as T);
            } else if (last?.event === 'error') {
                reject(new CliError(String(last.message)));
            } else {
                reject(new CliError(stderr.trim().split('\n').pop() || vscode.l10n.t('refolio exited with code {0}', String(code))));
            }
        });
    });
}

/** `refolio --version` -> "0.1.0", or undefined when it does not run. */
export function cliVersion(cmd: string): Promise<string | undefined> {
    return new Promise((resolve) => {
        cp.execFile(cmd, ['--version'], { timeout: 20000 }, (err, stdout) => {
            const m = /refolio\s+(\S+)/.exec(String(stdout));
            resolve(err || !m ? undefined : m[1]);
        });
    });
}

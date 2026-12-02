// output.ts — where a clean PDF goes and what it is called, and which PDFs of a folder to make.
// No vscode import: the rules are plain functions (tests/test_extension_output.py runs them with node).
//
// The rule has two parts, both settings:
//   folder  ''           → beside the scan
//           'out'        → a folder of that name beside the scan (made when needed); 'a/b' works too
//           '/abs/path'  → that folder; for a folder of scans, the subfolders are kept under it
//   name    '{name}_refolio'  → {name} is the scan's name without .pdf; '.pdf' is added
import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';

export interface OutputRule {
    folder: string;
    name: string;
}

export const DEFAULT_NAME = '{name}_refolio';
/** The default up to 0.1.3: a second dot in the name confused other programs. Its results are still results. */
export const OLD_DEFAULT_NAME = '{name}.refolio';

/** The name pattern as it will be used: trimmed, without a trailing .pdf; a pattern without {name} gets it in front
 * (so '_refolio' means '{name}_refolio'). */
export function namePattern(name: string): string {
    let n = (name || '').trim().replace(/\.pdf$/i, '');
    if (!n) {
        n = DEFAULT_NAME;
    }
    return n.includes('{name}') ? n : `{name}${n}`;
}

/** Why a name pattern cannot be used, or undefined. */
export function badName(name: string): string | undefined {
    const n = namePattern(name);
    if (/[\\/]/.test(n.replace(/\{name\}/g, ''))) {
        return 'slash';
    }
    if (/[<>:"|?*\u0000-\u001f]/.test(n.replace(/\{name\}/g, ''))) {
        return 'character';
    }
    return undefined;
}

function expand(p: string): string {
    return p.startsWith('~') ? path.join(os.homedir(), p.slice(1)) : p;
}

/** The folder the result of `src` goes to. `root`: the folder chosen for a batch (keeps subfolders under an absolute
 * output folder). */
export function outputDir(src: string, rule: OutputRule, root?: string): string {
    const dir = path.dirname(path.resolve(src));
    const f = expand((rule.folder || '').trim());
    if (!f) {
        return dir;
    }
    if (path.isAbsolute(f)) {
        const rel = root ? path.relative(path.resolve(root), dir) : '';
        return rel && !rel.startsWith('..') ? path.join(f, rel) : f;
    }
    return path.join(dir, f);
}

export function outputFor(src: string, rule: OutputRule, root?: string): string {
    const stem = path.parse(src).name;
    const name = namePattern(rule.name).replace(/\{name\}/g, stem);
    return path.join(outputDir(src, rule, root), `${name}.pdf`);
}

/** Is `file` itself a result by its name (e.g. book_refolio.pdf for '{name}_refolio')? Only for patterns with text
 * around {name}; '{name}' alone says nothing. With the default name, a result of the old default (book.refolio.pdf)
 * is one too, so it is not made again. */
export function looksLikeResult(file: string, rule: OutputRule): boolean {
    const n = namePattern(rule.name);
    if (n === '{name}') {
        return false;
    }
    const like = (pattern: string): boolean => {
        const esc = pattern.split('{name}').map((s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
        return new RegExp(`^${esc.join('.+')}$`, 'i').test(path.parse(file).name);
    };
    return like(n) || (n === DEFAULT_NAME && like(OLD_DEFAULT_NAME));
}

export interface Batch {
    /** [scan, result] in name order */
    items: [string, string][];
    /** results that exist already */
    existing: number;
    /** PDFs left out because they are results */
    skippedResults: number;
}

const SKIP_DIRS = new Set(['.git', 'node_modules', '.venv', '__pycache__']);

/** The PDFs of `root` (and its subfolders if `recursive`) to make, with their results. Results are left out: files
 * named like a result, files that are the result of another scan, and anything inside an output folder. */
export function collect(root: string, rule: OutputRule, recursive: boolean): Batch {
    root = path.resolve(root);
    const outDirs = new Set<string>();
    const pdfs: string[] = [];
    const walk = (dir: string): void => {
        if (dir !== root && outDirs.has(dir)) {
            return;
        }
        const od = path.resolve(outputDir(path.join(dir, 'x.pdf'), rule, root));
        if (od !== dir) {
            outDirs.add(od);                               // results beside the scans: nothing to leave out here
        }
        let entries: fs.Dirent[];
        try {
            entries = fs.readdirSync(dir, { withFileTypes: true });
        } catch {
            return;
        }
        entries.sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }));
        for (const e of entries) {
            const p = path.join(dir, e.name);
            if (e.isFile() && /\.pdf$/i.test(e.name)) {
                pdfs.push(p);
            }
        }
        if (recursive) {
            for (const e of entries) {
                if (e.isDirectory() && !e.name.startsWith('.') && !SKIP_DIRS.has(e.name)) {
                    walk(path.join(dir, e.name));
                }
            }
        }
    };
    walk(root);
    const results = new Set(pdfs.map((p) => path.resolve(outputFor(p, rule, root))));
    const items: [string, string][] = [];
    let skippedResults = 0;
    for (const p of pdfs) {
        const inOut = outDirs.has(path.dirname(p));
        if (inOut || results.has(path.resolve(p)) || looksLikeResult(p, rule)) {
            skippedResults++;
            continue;
        }
        items.push([p, outputFor(p, rule, root)]);
    }
    return { items, existing: items.filter(([, d]) => fs.existsSync(d)).length, skippedResults };
}

/** Does `root` have PDFs in its subfolders (outside the output folders)? Decides whether to ask "subfolders too?". */
export function hasPdfsBelow(root: string, rule: OutputRule): boolean {
    const all = collect(root, rule, true).items.length;
    return all > collect(root, rule, false).items.length;
}

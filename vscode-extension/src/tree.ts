// tree.ts — the sidebar: the environment's status, the actions, the settings (each one changed by clicking it), and
// this session's jobs. A person never needs a command or the settings editor.
// Nothing is stored here: the status comes from `refolio doctor --json`, the settings from VS Code's settings, the
// jobs live only while VS Code runs.
import * as path from 'path';
import * as vscode from 'vscode';
import { DoctorResult } from './cli';
import { DEFAULT_NAME, outputFor } from './output';

export interface Job {
    src: string;
    dst: string;
    state: 'running' | 'done' | 'failed' | 'cancelled';
    done: number;
    total: number;
    message?: string;
}

type Setting = 'folder' | 'name' | 'sr' | 'ocr' | 'compact' | 'fast' | 'quality';

type Node =
    | { kind: 'status' }
    | { kind: 'make' }
    | { kind: 'makeFolder' }
    | { kind: 'settings' }
    | { kind: 'setting'; which: Setting }
    | { kind: 'jobs' }
    | { kind: 'job'; job: Job };

/** Where the results go, in words. */
export function describeFolder(folder: string): string {
    const f = (folder || '').trim();
    if (!f) {
        return vscode.l10n.t('beside the scan');
    }
    return path.isAbsolute(f) || f.startsWith('~') ? f : vscode.l10n.t('"{0}" beside the scan', f);
}

export class Tree implements vscode.TreeDataProvider<Node> {
    private changed = new vscode.EventEmitter<Node | undefined>();
    readonly onDidChangeTreeData = this.changed.event;
    doctor: DoctorResult | undefined;
    problem: string | undefined;
    readonly jobs: Job[] = [];

    refresh(): void {
        this.changed.fire(undefined);
    }

    getChildren(n?: Node): Node[] {
        if (!n) {
            const top: Node[] = [{ kind: 'status' }, { kind: 'make' }, { kind: 'makeFolder' }, { kind: 'settings' }];
            return this.jobs.length ? [...top, { kind: 'jobs' }] : top;
        }
        if (n.kind === 'settings') {
            return (['folder', 'name', 'sr', 'ocr', 'compact', 'fast', 'quality'] as Setting[]).map((which) => ({ kind: 'setting', which }));
        }
        if (n.kind === 'jobs') {
            return [...this.jobs].reverse().map((job) => ({ kind: 'job', job }));
        }
        return [];
    }

    getTreeItem(n: Node): vscode.TreeItem {
        const C = vscode.TreeItemCollapsibleState;
        switch (n.kind) {
            case 'status': {
                if (!this.doctor) {
                    const it = new vscode.TreeItem(vscode.l10n.t('Not set up'), C.None);
                    it.description = this.problem;
                    it.iconPath = new vscode.ThemeIcon('warning');
                    it.command = { command: 'refolio.setup', title: '' };
                    it.tooltip = vscode.l10n.t('Click to set up (uv installs Python and Refolio; nothing else is needed).');
                    return it;
                }
                const d = this.doctor;
                const it = new vscode.TreeItem(`Refolio ${d.version}`, C.None);
                it.description = [
                    d.ocr.engine ? vscode.l10n.t('text layer ready') : vscode.l10n.t('no text recognition'),
                    d.sr.engine ? vscode.l10n.t('super-resolution ready') : vscode.l10n.t('super-resolution not installed'),
                ].join(' · ');
                it.iconPath = new vscode.ThemeIcon('pass');
                it.tooltip = `Python ${d.python} · ${d.platform}\n` +
                    Object.entries(d.packages).map(([k, v]) => `${k} ${v}`).join(', ');
                it.command = { command: 'refolio.doctor', title: '' };
                return it;
            }
            case 'make': {
                const it = new vscode.TreeItem(vscode.l10n.t('Make a clean PDF…'), C.None);
                it.iconPath = new vscode.ThemeIcon('file-pdf');
                it.command = { command: 'refolio.make', title: '' };
                return it;
            }
            case 'makeFolder': {
                const it = new vscode.TreeItem(vscode.l10n.t('Make clean PDFs of a folder…'), C.None);
                it.iconPath = new vscode.ThemeIcon('files');
                it.tooltip = vscode.l10n.t('Every PDF in a folder, one after another. PDFs made before can be skipped.');
                it.command = { command: 'refolio.makeFolder', title: '' };
                return it;
            }
            case 'settings': {
                const it = new vscode.TreeItem(vscode.l10n.t('Settings'), C.Expanded);
                it.iconPath = new vscode.ThemeIcon('settings-gear');
                return it;
            }
            case 'setting':
                return this.setting(n.which);
            case 'jobs': {
                return new vscode.TreeItem(vscode.l10n.t('This session'), C.Expanded);
            }
            case 'job': {
                const j = n.job;
                const it = new vscode.TreeItem(path.basename(j.dst), C.None);
                it.tooltip = `${j.src}\n→ ${j.dst}${j.message ? '\n' + j.message : ''}`;
                if (j.state === 'running') {
                    it.description = j.total ? `${j.done}/${j.total}` : '…';
                    it.iconPath = new vscode.ThemeIcon('sync~spin');
                } else if (j.state === 'done') {
                    it.description = vscode.l10n.t('{0} pages', String(j.total));
                    it.iconPath = new vscode.ThemeIcon('check');
                    it.command = { command: 'refolio.openResult', title: '', arguments: [vscode.Uri.file(j.dst)] };
                } else {
                    it.description = j.state === 'cancelled' ? vscode.l10n.t('cancelled') : vscode.l10n.t('failed');
                    it.iconPath = new vscode.ThemeIcon(j.state === 'cancelled' ? 'circle-slash' : 'error');
                }
                return it;
            }
        }
    }

    private setting(which: Setting): vscode.TreeItem {
        const conf = vscode.workspace.getConfiguration('refolio');
        const onOff = (b: boolean) => (b ? vscode.l10n.t('on') : vscode.l10n.t('off'));
        let label: string;
        let value: string;
        let command: string;
        let icon: string;
        switch (which) {
            case 'folder':
                label = vscode.l10n.t('Output folder');
                value = describeFolder(conf.get<string>('outputFolder', ''));
                command = 'refolio.setOutputFolder';
                icon = 'folder';
                break;
            case 'name':
                label = vscode.l10n.t('File name');
                value = vscode.l10n.t('book.pdf → {0}', path.basename(outputFor('book.pdf',
                    { folder: '', name: conf.get<string>('outputName', DEFAULT_NAME) })));
                command = 'refolio.setOutputName';
                icon = 'edit';
                break;
            case 'sr':
                label = vscode.l10n.t('Super-resolution');
                value = onOff(conf.get<boolean>('superResolution', true));
                command = 'refolio.toggleSuperResolution';
                icon = 'zoom-in';
                break;
            case 'ocr':
                label = vscode.l10n.t('Text layer');
                value = onOff(conf.get<boolean>('textLayer', false));
                command = 'refolio.toggleTextLayer';
                icon = 'search';
                break;
            case 'compact':
                label = vscode.l10n.t('Smaller PDF');
                value = onOff(conf.get<boolean>('compact', true));
                command = 'refolio.toggleCompact';
                icon = 'fold';
                break;
            case 'fast':
                label = vscode.l10n.t('Speed first');
                value = onOff(conf.get<boolean>('fast', false));
                command = 'refolio.toggleFast';
                icon = 'rocket';
                break;
            default:
                label = vscode.l10n.t('Image quality');
                value = String(conf.get<number>('quality', 80));
                command = 'refolio.setQuality';
                icon = 'symbol-color';
        }
        const it = new vscode.TreeItem(label, vscode.TreeItemCollapsibleState.None);
        it.description = value;
        it.iconPath = new vscode.ThemeIcon(icon);
        it.tooltip = vscode.l10n.t('Click to change');
        it.command = { command, title: '' };
        return it;
    }
}

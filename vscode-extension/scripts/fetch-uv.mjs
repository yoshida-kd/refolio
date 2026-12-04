// Put the uv binary for one VS Code target into bin/ (run before `vsce package --target <target>`).
//   node scripts/fetch-uv.mjs linux-x64
// The version is pinned (UV_VERSION) and the archive is checked against the .sha256 published next to it.
import { createHash } from 'node:crypto';
import { execFileSync } from 'node:child_process';
import { chmodSync, copyFileSync, existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const UV_VERSION = '0.12.18';
const TRIPLES = {
  'linux-x64': 'x86_64-unknown-linux-gnu',
  'linux-arm64': 'aarch64-unknown-linux-gnu',
  'darwin-x64': 'x86_64-apple-darwin',
  'darwin-arm64': 'aarch64-apple-darwin',
  'win32-x64': 'x86_64-pc-windows-msvc',
};

const target = process.argv[2];
const triple = TRIPLES[target];
if (!triple) {
  console.error(`usage: node scripts/fetch-uv.mjs <${Object.keys(TRIPLES).join('|')}>`);
  process.exit(2);
}
const win = target.startsWith('win32');
const name = `uv-${triple}.${win ? 'zip' : 'tar.gz'}`;
const base = `https://github.com/astral-sh/uv/releases/download/${UV_VERSION}/${name}`;

async function get(url) {
  const r = await fetch(url);
  if (!r.ok) {
    throw new Error(`${url}: HTTP ${r.status}`);
  }
  return Buffer.from(await r.arrayBuffer());
}

const archive = await get(base);
const want = (await get(base + '.sha256')).toString().trim().split(/\s+/)[0];
const got = createHash('sha256').update(archive).digest('hex');
if (want !== got) {
  throw new Error(`${name}: sha256 ${got}, expected ${want}`);
}
const tmp = mkdtempSync(join(tmpdir(), 'refolio-uv-'));
try {
  const file = join(tmp, name);
  writeFileSync(file, archive);
  // the release packs every target on ubuntu, whose GNU tar does not read .zip (0.1.5's win32-x64 failed there):
  // unzip on Linux; bsdtar on Windows and macOS reads .zip too
  if (win && process.platform === 'linux') {
    execFileSync('unzip', ['-q', '-o', file, '-d', tmp]);
  } else {
    execFileSync('tar', ['-xf', file, '-C', tmp]);
  }
  const exe = win ? 'uv.exe' : 'uv';
  const found = [join(tmp, exe), join(tmp, `uv-${triple}`, exe)].find((p) => existsSync(p));
  if (!found) {
    throw new Error(`${exe} not found in ${name}`);
  }
  const root = join(dirname(fileURLToPath(import.meta.url)), '..');
  const bin = join(root, 'bin');
  rmSync(bin, { recursive: true, force: true });
  mkdirSync(bin);
  copyFileSync(found, join(bin, exe));
  chmodSync(join(bin, exe), 0o755);
  writeFileSync(join(bin, 'UV_VERSION'), `${UV_VERSION} ${target} ${got}\n`);
  console.log(`bin/${exe}: uv ${UV_VERSION} for ${target}`);
} finally {
  rmSync(tmp, { recursive: true, force: true });
}

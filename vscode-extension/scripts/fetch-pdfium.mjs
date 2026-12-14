// PDFium as WebAssembly (pdfium-lib, paulocoutinhox, MIT build scripts; PDFium BSD-3-Clause and its third-party parts)
// into media/pdfium/. Downloaded once and checked against a pinned SHA-256, so the 5 MB wasm is not in the repository
// (the .vsix has it). Runs from vscode:prepublish; `npm run fetch-pdfium` by hand. Kept in ~/.cache between runs.
import { createHash } from 'node:crypto';
import { existsSync, mkdirSync, readFileSync, writeFileSync, copyFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { inflateRawSync } from 'node:zlib';

const RELEASE = '8046d';
const URL_ZIP = `https://github.com/paulocoutinhox/pdfium-lib/releases/download/${RELEASE}/wasm.zip`;
const SHA256 = '062d10055de90a01120acf307ce16e0022021a32203f4aeae4877750f9a08427';
const WANT = { 'release/node/pdfium.esm.js': 'pdfium.esm.js', 'release/node/pdfium.esm.wasm': 'pdfium.esm.wasm' };

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const to = join(root, 'media', 'pdfium');
const cache = join(process.env.XDG_CACHE_HOME || join(homedir(), '.cache'), 'refolio-build', `pdfium-lib-${RELEASE}-wasm.zip`);

const sha = (b) => createHash('sha256').update(b).digest('hex');

let zip = existsSync(cache) ? readFileSync(cache) : null;
if (!zip || sha(zip) !== SHA256) {
  console.log('downloading', URL_ZIP);
  const r = await fetch(URL_ZIP);
  if (!r.ok) throw new Error(`${URL_ZIP}: ${r.status}`);
  zip = Buffer.from(await r.arrayBuffer());
  if (sha(zip) !== SHA256) throw new Error(`pdfium-lib ${RELEASE}: SHA-256 ${sha(zip)} is not the pinned ${SHA256}`);
  mkdirSync(dirname(cache), { recursive: true });
  writeFileSync(cache, zip);
}

// the zip's central directory: name, method, sizes, where the local header is
const eocd = zip.lastIndexOf(Buffer.from([0x50, 0x4b, 0x05, 0x06]));
let at = zip.readUInt32LE(eocd + 16);
const count = zip.readUInt16LE(eocd + 10);
mkdirSync(to, { recursive: true });
let found = 0;
for (let i = 0; i < count; i++) {
  const method = zip.readUInt16LE(at + 10), csize = zip.readUInt32LE(at + 20);
  const nlen = zip.readUInt16LE(at + 28), xlen = zip.readUInt16LE(at + 30), clen = zip.readUInt16LE(at + 32);
  const local = zip.readUInt32LE(at + 42);
  const name = zip.toString('utf8', at + 46, at + 46 + nlen);
  at += 46 + nlen + xlen + clen;
  if (!WANT[name]) continue;
  const start = local + 30 + zip.readUInt16LE(local + 26) + zip.readUInt16LE(local + 28);
  const raw = zip.subarray(start, start + csize);
  writeFileSync(join(to, WANT[name]), method === 8 ? inflateRawSync(raw) : raw);
  console.log('pdfium:', WANT[name]);
  found++;
}
if (found !== Object.keys(WANT).length) throw new Error('pdfium-lib: files missing in wasm.zip');
// the license texts of PDFium and the parts built into the wasm go with the copy
copyFileSync(join(root, 'third_party', 'pdfium', 'LICENSES.md'), join(to, 'LICENSES.md'));
// the notices of everything third-party go in the package root (as copy-pdfjs.mjs did before)
copyFileSync(join(root, '..', 'THIRD_PARTY_NOTICES.md'), join(root, 'THIRD_PARTY_NOTICES.md'));

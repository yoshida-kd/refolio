// pdf.js を media/pdfjs/ に置く。npm の devDependency から**コピーする**ので、
// ビルド済みの 1.5MB をリポジトリに入れずに済む（.vsix には入る）。
// vscode:prepublish から走るので、vsce package すれば必ず揃う。
import { mkdirSync, copyFileSync, existsSync, readdirSync, rmSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const from = join(root, 'node_modules', 'pdfjs-dist', 'legacy', 'build');
const to = join(root, 'media', 'pdfjs');

if (!existsSync(from)) {
  console.error('pdfjs-dist がない。npm ci してから。');
  process.exit(1);
}
mkdirSync(to, { recursive: true });
// **.js に置き換えて**置く。webview はファイルを拡張子で配るので、.mjs だと
// JavaScript として配られないことがある。module かどうかは <script type=module>
// と import 側が決めるので、拡張子が .js でも module として読める。
for (const [f, as] of [['pdf.min.mjs', 'pdf.min.js'],
                       ['pdf.worker.min.mjs', 'pdf.worker.min.js']]) {
  copyFileSync(join(from, f), join(to, as));
  console.log('copied', f, '->', as);
}
// Data pdf.js fetches on demand (useWorkerFetch: false, so from the page): CMaps (Adobe, BSD-3) for PDFs whose
// CJK fonts are not embedded, the standard fonts (Foxit, BSD-3) for the 14 base fonts, wasm decoders (OpenJPEG BSD-2,
// JBIG2 from PDFium BSD-3, qcms MIT) for JPEG 2000 / JBIG2 images and colour profiles. Each folder keeps its LICENSE files.
// The Liberation fonts (GPL-2.0 with a font exception) are left out: pdf.js falls back to the Foxit / system fonts.
const dist = join(root, 'node_modules', 'pdfjs-dist');
for (const dir of ['cmaps', 'standard_fonts', 'wasm', 'iccs']) {
  rmSync(join(to, dir), { recursive: true, force: true });
  mkdirSync(join(to, dir), { recursive: true });
  for (const f of readdirSync(join(dist, dir))) {
    if (/Liberation/i.test(f)) continue;
    copyFileSync(join(dist, dir, f), join(to, dir, f));
  }
  console.log('copied', dir);
}
// Apache-2.0: its license text goes with the copy; the notices of everything third-party go in the package root
copyFileSync(join(root, 'node_modules', 'pdfjs-dist', 'LICENSE'), join(to, 'LICENSE'));
copyFileSync(join(root, '..', 'THIRD_PARTY_NOTICES.md'), join(root, 'THIRD_PARTY_NOTICES.md'));

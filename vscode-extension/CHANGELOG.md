# Changelog

## 0.2.7 — refolio 0.2.7

- Page curl on faintly printed pages: the first or last glyphs of the rows at the spine no longer come out sheared.
  In the binding shadow the paper's grain hid them from the measure, and where few rows reach the spine the bend of a
  row far up or down the page was given to straight ones.
- Viewer: words can be selected by dragging over them again.

## 0.2.6 — refolio 0.2.6

- Page curl: glyphs in the middle of a line are no longer torn. Since 0.2.4, on a few straightened pages of a book, a
  line could step up or down between two glyphs, or through one. Make those books again with this version. The
  0.2.4 change behind it is taken back, so normally printed pages are straightened as in 0.2.3.
- Page curl on faintly printed pages: a line measured wrongly, bending against the lines around it, is left out. The
  improvement of 0.2.5 on these pages stays.

## 0.2.5 — refolio 0.2.5

- Page curl on faintly printed pages: the lines of print are found with the lighter strokes too, and the broken pieces
  of a glyph are taken together. On such pages 0.2.4 could move the end of a nearly straight line up or down; those
  lines stay straight now, and about half as many names or fewer end high or low at the spine. A slight curl is
  straightened on them too. Normally printed pages come out as in 0.2.4.
- PDF viewer: unused code taken out; nothing changes on the screen.

## 0.2.4 — refolio 0.2.4

- PDF viewer: page thumbnails in a sidebar (a button in the title bar); a click jumps to the page.
- PDF viewer: back and forward (Alt+Left / Alt+Right, and buttons) after a link, a bookmark, a section or a page jump.
- PDF viewer: Ctrl+F searches the whole of a PDF over 100 MB when it has text, not only the 20 pages around the one
  shown. The far pages' text is added while the viewer is idle, so wait a little after opening.
- PDF viewer: Ctrl+F colours what it finds over the print. Before, the hidden text was written in black on top and hid
  the scan.
- PDF viewer: selections and matches sit on the glyphs when a line's letter spacing is uneven.
- Page curl: the last one or two glyphs of a line at the spine hang or rise less often. Most straightened pages change
  a little, and the text may sit a few pixels elsewhere on the page.
- A thin dark streak along the spine edge is wiped; print in the text block is kept.

## 0.2.3 — refolio 0.2.3

- PDF viewer: PDFium (as WebAssembly) draws the pages instead of pdf.js: two to three times faster on scans.
  A PDF over 8 MB on the machine VS Code works on (the remote one over Remote-SSH) is no longer sent whole: the
  viewer asks for the parts it reads, so an 838 MB scan shows its first page in under a second. Text to select and
  find comes from PDFium's character positions (vertical lines too). Japanese text whose font the PDF does not embed
  is drawn with a bundled Noto Sans CJK JP (OFL). On PDFs over 100 MB read in parts, text to find is made for the 20
  pages before and after the one shown.
- Fit page puts the page in the middle of the view exactly in it.
- The name in the Marketplace says what it also is: "Refolio: Scan Cleanup and a Fast PDF Viewer".
- The CLI is unchanged (the version follows the extension's).

## 0.2.2 — refolio 0.2.2

- `refolio layout`: the side line of a printed frame in the outer margin (an advert's box) is kept again; 0.2.1 wiped
  it with the margin once the margin's dirt no longer widened the text block (METI 1971 / 2014 / 2016 index_0_L).
- PDF viewer: the same viewer as Octavo 0.8.2's preview (Octavo ships a copy of it). It keeps which source a preview
  shows, reports how long the first pages took, and reads a PDF sent as a Node Buffer's JSON form.

## 0.2.1 — refolio 0.2.1

- `refolio layout --compact`: grey pages as PNGs in 4 tones (2 bits, the same name with .png; pages with photographs
  stay JPEG, and so do the `--plain` pages), about a quarter of the JPEG's size (METI 2009: 1084 -> 255 KB a page).
  Off by default; the map and grids do not change.
- `refolio layout`: a dark outer edge (the paper's edge line, its grain and the corner's shadow) no longer counts as
  print. In 0.2.0 it made the text block start at the paper's edge on some pages, which came out up to 6% smaller
  and pushed toward the spine (METI 1971 138_L, 2007 140_L, 2015 162_L, 2021 182_L / 374_L).

## 0.2.0 — refolio 0.2.0

- Page curl: a short line of 3-4 glyphs at the spine whose fit turned back between its glyphs (a kana paragraph with
  few tall kanji) no longer bends the straight lines below it (METI 2009 40_L; 12 of 882 pages of three volumes change,
  none worse). Pages whose curl is measured once now (`refolio layout`) move by a few pixels near the spine.
- Faster on grey scans: they are cut, straightened and dewarped on one channel instead of three, and work done twice
  per page is done once (the same pixels as before). Large books are limited by the memory's speed when many pages run
  at once: per-pixel steps now run over strips of 64 rows (the same pixels). METI 2009 (306 pages, `refolio layout`,
  20 processes): 351 s -> 180 s on the CPU, 133 s with the GPU.
- `refolio layout --gpu auto|on|off` (as make), and the page curl is measured once per page (it was measured three times:
  analysis, cut, grid).
- More processes by default: one per CPU, as many as the free memory holds (1.5 GB each); it was half the CPUs, which
  left half of a CPU without two threads a core idle (79 pages on a 20-core CPU: 82 s -> 62-64 s).
- The grain is smoothed on the GPU when there is one (`refolio make --gpu auto`, the default; Vulkan, Metal or DX12
  through WebGPU, so NVIDIA, AMD, Intel and Apple alike): the same look as on the CPU (a pixel at most 1 level apart),
  10 flatbed pages on one process 85 s -> 45 s. The extension installs `refolio[gpu]`; where that part cannot be
  installed, Refolio runs on the CPU.
- Speed first (`refolio make --fast`, setting "Speed first", off by default): the grain is smoothed with a light blur
  instead of the slower denoising: almost twice as fast (10 flatbed pages on one process: 100 s -> 38 s with the other speed-ups); its 4-tone pages are compressed less hard (7% larger). A little more
  grain stays on the paper; the glyphs are the same.
- Viewer: the zoom is Automatic by default (as in VS Code's own viewer: tall pages fit the width up to 125%, wide
  pages such as spreads fit whole); the zoom-out / fit (automatic, width, whole page in turn) / zoom-in / bookmarks / save-as buttons are in the editor's title
  bar, next to Split Editor, and the page and zoom in the status bar (the toolbar inside the page is gone).
- Refolio's PDF viewer opens every PDF (it is now the default for `*.pdf`, in place of VS Code's own); Refolio's
  commands no longer hand PDFs to Octavo's viewer. Another viewer: Reopen Editor With, or an association for `*.pdf`.
- The PDF viewer shows the first page at once and draws only the pages near the screen, so a long scanned book opens
  and zooms quickly and needs far less memory (76 pages of 600 dpi scans: first page 9 s -> 0.4 s, zoom 9 s -> 0.2 s).
  Search (Ctrl+F) still finds text on every page.
- The viewer uses PDF.js 6.4 (was 4.0) and brings the data it needs: CMaps for PDFs whose Japanese fonts are not
  embedded, the standard fonts, and the decoders for JPEG 2000 and JBIG2 images.
- Viewer: the page and zoom in the status bar; Go to page (Ctrl+G, by number or by the PDF's page label such as ii),
  Go to a section (Ctrl+Shift+O, from the bookmarks), Select zoom (fit width, fit page, 50-400%); Ctrl+wheel zooms;
  the fit button switches between fit width and fit page; zooming answers at once (the page is stretched first,
  then drawn sharp) and keeps the place in view; PDFs with a password ask for it; the place is kept when the tab is
  hidden and shown again.
- Viewer, faster than before in long scans: pages just left keep their drawing (up to about 160 MB) and older ones
  a small copy, so scrolling back shows a page at once; the next pages in the direction of scrolling are drawn
  first; zooming keeps the text and link layers instead of rebuilding them on every page.

## 0.1.7 — refolio 0.1.7

- Experimental: books scanned from above on a black ground (ScanSnap SV600) are recognised and made into pages: each
  spread is split along its crease (a slanted one too), each page straightened between its curved top and bottom
  edges, the hands holding the book painted white, rows bent beside a pressing finger levelled, and the pages put on
  the A size nearest the book (`refolio make --overhead auto|on|off`). A hand over the print is left as scanned and
  reported. Tried on one book (a 3 cm B6 handbook) so far. Known limit: within about 1-3 cm of the gutter the print
  stays narrower than elsewhere (the paper turns away from the camera there). A thick book comes out sharper raised
  about 5 cm (the SV600's focus is fixed). The scanning tips on the website have the ScanSnap Home settings.
- New setting "Paper size" (`refolio.paperSize`): the paper of the made PDF (`auto`, or a named size).
- "Smaller PDF" (`--compact`) is on by default. The text layer is still read from the page in full tones.
- A line the text recognition gave twice is written into the text layer once (search found it twice, and a copy
  held it twice).
- Cleaner pages at the gutter of flatbed scans: wedge-shaped shadows in the corners, grain in the deep shadow, glyphs
  at the spine joined to their furigana, page edges as dark as the scanner's ground.
- `--sr`: the page is upscaled after the shadow is evened out, and the scan is kept where the binding shadow is
  deep. A model the engine does not have is refused instead of giving a black page.
- After the extension is updated, it brings its own Python environment to the refolio version it needs when it
  starts (before, the environment kept the refolio of the first set up until "Refolio: Set up" was run again).
- The environment's `refolio` is put on the terminals' PATH only when it is that version.

## 0.1.6 — refolio 0.1.6

The same as 0.1.5, which reached PyPI only: the extension could not be packaged for Windows, so none was published.
Everything listed under 0.1.5 comes to the extension with this version.

## 0.1.5 (PyPI only) — refolio 0.1.5

- New command `refolio text`: the text of a PDF as Markdown, one `=== page N ===` section per page. Per page it
  takes the PDF's own text layer, else NDLOCR-Lite (`refolio setup --ocr`), else a vision model on this machine
  (an OpenAI-compatible `/chat/completions`). Pages are sent only to localhost or a host in `AI_ALLOW` /
  `--ai-allow`, never with a key. It only reads: the PDF is not changed. Priorwork and Octavo call it for scanned
  PDFs.
- A settings file shared with Priorwork and Octavo: `~/.config/refolio/env` on every OS (`KEY=value` lines).
  `REFOLIO_HOME`, `REFOLIO_ESRGAN`, `REFOLIO_NDLOCR`, `REFOLIO_UV` and `REFOLIO_LANG` can be set there as well as in
  the environment; `refolio doctor` shows where each comes from.
- `refolio make --compact` (the extension's "smaller PDF" setting): grey pages in 4 tones instead of JPEG, about a
  third of the size.
- `make` no longer stops on a page that has no strip to wipe along its outer edge.
- The binding shadow: the grey wedges in the corners at the spine are wiped whole; the grain in the deep shadow is
  smoothed more and glyphs sunk in it are darker; faint print, glyphs in the shadow and thumb tabs cut by the
  paper's edge are kept.
- The outer margin is wiped also where black ground or clumps of grain sit in the corner, and stripes of thin lines
  along the outer edge are no longer taken for the text block.
- Curl flattening: the bend of a line is fitted on full-height glyphs only, and no longer follows rows that join
  glyphs of different columns or that lie far from the spine (names in the outer column were torn). `layout
  --dewarp` straightens lines too.
- macOS and Windows: text encodings and paths are guarded; the extension is built for four platforms.

## 0.1.4 — refolio 0.1.4

The first release that is not a pre-release.

- Deskew also straightens a scan that is sheared, not only turned: the lines of print were level but the column
  rules leaned 0.15 to 0.5 degrees, on most pages of the test books. The page is turned by a long level rule (or the
  lines of print) and its upright rules are then made upright; `refolio layout` records both in the map.
- The grainy strip the scanner's ground and the stacked page edges leave along the outer edge is removed; before,
  its specks were taken for glyphs and stopped the cleanup at the page's edge. The page's own thumb tabs stay.
- `refolio layout`: the grey wedge in the top corner at the spine and the grain beside the last column are removed.
  Nothing inside the text block is touched, also where a line has sunk into the shadow.
- `refolio layout --dewarp auto` (off by default): the glyphs squeezed by the page curl at the spine are widened
  back where the curl is visible (lines are not moved). Such a page's map is not affine: its row names a grid file
  (`grid/<name>.json`) with the output position of every 32nd scan pixel, bilinear in between.
- The default name of a result is `{name}_refolio` (`book.pdf` → `book_refolio.pdf`), without a second dot, which
  some programs took for the end of the name. A name you set yourself is kept. Results made with the old default
  (`book.refolio.pdf`) are still recognised as results when a folder is made.

## 0.1.3 (pre-release) — refolio 0.1.3b1

- Lines along the page's edge (the corner of the scan, a line at the top or bottom) are removed from the margins;
  rules printed on the page and the spine side of a spread are left.
- Thumb tabs (white letters on a grey block at the outer edge) are kept; before, they were wiped with the edges of
  the other pages.
- New command `refolio layout` for page images that are already split (`_L` / `_R` in the name): the same cleanup
  and one paper size for the book, without curl flattening, writing one JPEG per page and the affine map of each
  page as CSV. `--plain` writes the same pages as scanned (only cut, straightened and placed), on the same place.
  All of a page's print is kept on the paper: the page is moved, or that page alone is reduced.

## 0.1.2 (pre-release) — refolio 0.1.2b1

- Glyphs deep in the binding shadow at the spine are kept at every resolution: at 400 dpi and below the first glyphs
  of a line could be wiped, and at 600 dpi grey grain was left in the fold.
- Page curl: glyphs at the spine are no longer stretched where they are not squeezed (a deep shadow alone stretched
  them up to 1.7 times and smeared them).
- "Set up" is called セットアップ in Japanese, as in Octavo.

## 0.1.1 (pre-release) — refolio 0.1.1b1

Replaces 0.1.0 / refolio 0.1.0b1, which were withdrawn. Same features; the extension is now published with Trusted
Publishing.

- Make every PDF in a folder (right-click the folder, or from the sidebar); PDFs made before can be skipped.
- Choose where the results go (beside the scan, an `out` folder beside it, or one folder) and how they are named
  (`refolio.outputFolder`, `refolio.outputName`, replacing `refolio.outputSuffix`).
- The settings are in the sidebar: click one to change it.
- A web guide in English and Japanese, with scanning tips: https://yoshida-kd.github.io/refolio/

## 0.1.0 (pre-release) — refolio 0.1.0b1

The first beta.

- Clean PDFs from scans of bound books: spreads split at the gutter, straightened, trimmed, page curl near the
  spine flattened, one standard paper size for the book with the text block at the same place on every page.
- Binding shadow, paper grain, scanner ground and the edges of the other pages beside the page are removed; glyph
  shapes are never changed.
- Optional invisible text layer from NDLOCR-Lite v2 (`refolio.textLayer`, off by default; CPU, or an NVIDIA GPU
  with `refolio setup --ocr --gpu`).
- Super-resolution (Real-ESRGAN) for grey pages below 300 dpi, on by default, each page checked by the glyph guard.
- Sidebar, commands, a PDF viewer shared with Octavo, and a `refolio` command for the terminal and AI agents
  (`--json`, `refolio docs`).

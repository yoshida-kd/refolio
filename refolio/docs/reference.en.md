# Refolio reference (for AI agents)

Refolio turns scans of bound books into clean PDFs. It never changes the shape of a glyph: every step either moves
pixels geometrically (and records how) or multiplies them by a smooth brightness gain.

If it is not installed: `pip install refolio`. Where the VS Code extension has been
set up, the command works in VS Code's terminal as it is.

Run commands with `--json` and read the JSON Lines on stdout: zero or more `progress` lines, then exactly one
`result` or `error` line. The exit code is 0 on success, 1 on an error or a failed check (`guard`, `upscale`).

```
{"event": "progress", "done": 3, "total": 61}
{"event": "result", ...}
{"event": "error", "message": "..."}
```

## Commands

| Command | What it does | `result` fields |
|---|---|---|
| `refolio make IN.pdf OUT.pdf [--ocr auto\|on\|off] [--sr auto\|on\|off] [--size auto\|a5\|b5\|a4\|...] [--binding left\|right] [--layout on\|off] [--overhead auto\|on\|off] [--quality 80] [--compact on\|off] [--fast on\|off] [--gpu auto\|on\|off] [--workers N]` | A scanned book, easier to read. Spreads (scans wider than tall; `--split auto\|on\|off`) are split into pages at the gutter; each page is straightened, trimmed to the paper (the scanner ground is cleared) and placed on one standard paper size for the whole book, with the text block at the same place on every page (`--size auto`: the smallest standard size the pages fit in at 1:1; a named size enlarges or reduces to fit). Output resolution at most 400 dpi (`--dpi`). Page curl near the spine is flattened where it is visible (`--dewarp auto\|on\|off`). `--binding right`: the right page of a spread comes first (vertical text). Spreads scanned from above (SV600 and the like: book on a black ground; `--overhead auto` finds them, `on`, `off`) are cut along the page edges, each page straightened between its top and bottom edges, with `--size auto` put on the A size (A6 to A3) nearest the page (the book is held above the scanner's base, so its size is known only roughly, and A and B sizes have one shape: a B6 book goes on A5; give `--size b6` and the like for the book's own size), and hands holding the book made white; a hand on the print is left as scanned and reported. Then: binding shadow removed, paper white, grain smoothed, and an invisible text layer (search, copy) when the text recognition is installed (`--ocr auto`). Colour pages stay colour, 1-bit pages stay 1-bit. `--compact on` (the default): a smaller PDF (about a third): grey pages in 4 tones instead of JPEG (pages with smooth grey areas, such as photographs, stay JPEG); `--compact off`: grey pages in JPEG. `--fast on`: speed first (almost twice as fast): the grain is smoothed with a light blur instead of the slower denoising, so a little more grain stays on the paper; glyphs are the same (`off`, the default: accuracy first). `--gpu auto` (the default): the grain is smoothed on the GPU when there is one (Vulkan, Metal or DX12; installed with `pip install refolio[gpu]`): the same look as on the CPU (a pixel at most 1 level apart), several times faster; `on` stops with an error when there is no GPU, `off` stays on the CPU. `--layout off`: every scan stays one page, same size and resolution, only the brightness changes. Super-resolution (`--sr auto`, the default: when the engine is installed; `on`, `off`): grey pages scanned below 300 dpi (`--sr-below`) are super-resolved on the GPU to 400 dpi (`--sr-target`): the page is flattened first, and where the binding shadow is deep the scan is kept (glyphs there were misread after super-resolution); each page only if the glyph guard passes. `progress` lines carry `stage`: `sr`, `analyse`, `pages`, then `ocr`. | `src`, `dst`, `pages`, `seconds`, `ocr`, `sr` (`null`, or `accepted`, `rejected`, `skipped`, `error`, `rejected_pages`), `gpu` (the GPU's name, or `null`: on the CPU), `layout` (`null` with `--layout off`, or `size`, `mm`, `dpi`, `scale`, `spreads`, `dewarped`, `split_check`: scans whose split is out of line with their neighbours, worth a look; `overhead`: scans taken from above; `hand_check`: pages where a hand lies on the print) |
| `refolio layout IMAGE_OR_FOLDER... --out DIR [--map CSV] [--size auto\|b5\|...] [--dpi 400] [--src-dpi N] [--deskew on\|off] [--binding left\|right] [--plain DIR] [--dewarp auto\|on\|off] [--gpu auto\|on\|off]` | Page images that are already split (`_L` / `_R` in the name: left / right page; otherwise a single page): each is straightened, trimmed and cleaned as in `make` (no curl flattening, no split) and placed on one paper size for the book; one JPEG per page, same name, in `--out`. All of a page's print stays on the paper (the page is moved, or that page alone is reduced). `--map`: CSV of the affine map per page, scan pixel to output pixel: x' = a·x + b·y + c, y' = d·x + e·y + f (columns `name`, `src_w`, `src_h`, `out_w`, `out_h`, `a`..`f`, `angle`, ...). `--plain DIR`: the same pages as scanned (only cut, straightened and placed), on the same place, so one map serves both. `--src-dpi` when the images do not say their resolution. `--dewarp auto` (default `off`): the page curl at the spine is flattened where it is visible (the squeezed glyphs are widened back, and lines that bend are straightened); such a page's map is not affine: its row's `grid` names `grid/<name>.json` beside the map, with `step`, `nx`, `ny` and `x`, `y` ([row][column]): the output point of every `step`-th scan pixel, bilinear in between; its `a`..`f` are only the closest affine. `--gpu`: as `make --gpu`. | `out`, `map`, `pages`, `gpu`, `size`, `mm`, `dpi`, `scale` |
| `refolio text IN.pdf [--out OUT.md] [--engine auto\|layer\|ndlocr\|ai] [--pages 1-5,8] [--clean] [--ocr-device auto\|cpu\|cuda] [--ai-url URL] [--ai-model NAME] [--ai-allow HOST,...]` | The text of a PDF as Markdown, one `=== page N ===` section per page (N = the page number in the PDF). It only reads: the PDF is not changed. `--engine auto` chooses per page: the PDF's own text layer when the page has one (20 characters or more), else NDLOCR-Lite when installed (`refolio setup --ocr`), else an AI on this machine (an OpenAI-compatible `/chat/completions`; the page is sent as a 150 dpi PNG). `layer` and `ndlocr` send nothing anywhere. `ai` sends only to localhost, a loopback address or a host in `--ai-allow` (else `AI_ALLOW`); any other host is refused before anything is sent, and no key is sent. `--ai-url` / `--ai-model` replace `AI_URL` / `AI_MODEL` of the settings file (then neither is read from it). `--clean`: straighten and lift the binding shadow before reading (off by default; its effect on reading is not measured yet). Without `--out` the Markdown goes to stdout (with `--json`: into the result's `text`). `progress` lines carry `stage`: `pages`, `ndlocr` or `ai`. | `src`, `pages`, `engines` (page number as a string -> `layer`, `ndlocr` or `ai`), `out` (`null` without `--out`), `text` (only without `--out`) |
| `refolio setup [--ocr [--gpu]] [--sr]` | `--ocr`: the text recognition (NDLOCR-Lite, in its own environment, with uv) and its models (about 151 MB); `--gpu`: onnxruntime-gpu (NVIDIA). `--sr`: the super-resolution engine (Real-ESRGAN, a 47 MB download, checked by SHA-256). | `ocr`, `sr` (the engines' paths) |
| `refolio doctor [--gpu]` | What is installed. `--gpu` runs the super-resolution engine once on a tiny image (uses the GPU; takes a few seconds). | `version`, `python`, `platform`, `home`, `packages`, `ocr` (`engine`, `gpu_runtime`), `sr` (`engine`; with `--gpu` also `ok`, `gpus`, `error`), `config` (`path`, `exists`, `sources`: setting -> `env` or `file`) |
| `refolio docs [--lang en\|ja]` | This text. | `text` |
| `refolio spreads BOOK.pdf` | Where each spread would be split, and spreads whose split jumps against the rest of the book (`outlier`). | `rows` |
| `refolio pages PAGE.jpg...` | Defect measures of split pages: `edge_cut`, `shadow_depth`, `shadow_width`, `curvature`. | `rows` |
| `refolio guard ORIGINAL PROCESSED` | Glyph-by-glyph agreement of two images with the same geometry. Exit 1 if any glyph changed. | `glyphs`, `worst_iou`, `n_failed`, `failed` |
| `refolio upscale PAGE --out FILE [--scale 4]` | Super-resolution (Real-ESRGAN, on the GPU). The result is written only if `guard` passes; otherwise `FILE.rejected.*` is written for inspection and the exit code is 1. | `accepted`, `out`, `rejected`, `glyphs`, `n_failed` |

`split`, `process`, `view` and `inbox` also exist (one-step tools and a folder watcher); see `refolio --help`.

## Settings

One settings file per machine, shared with Priorwork and Octavo: `~/.config/refolio/env` on every OS (Windows:
`%USERPROFILE%\.config\refolio\env`; on Linux `$XDG_CONFIG_HOME/refolio/env` when that is set; `REFOLIO_CONFIG`
names another file). `KEY=value` lines, `#` comment lines, values may be quoted; unknown keys are ignored. It should be
mode 600 (Refolio warns otherwise). Refolio reads `REFOLIO_HOME`, `REFOLIO_ESRGAN`, `REFOLIO_NDLOCR`, `REFOLIO_UV`,
`REFOLIO_LANG` and, for `text --engine ai`, `AI_URL`, `AI_MODEL`, `AI_TIMEOUT` (seconds), `AI_ALLOW` (comma-separated
hosts that count as this machine). The environment wins over the file under Refolio's names (`REFOLIO_HOME`,
`REFOLIO_AI_URL`, ...); a bare `AI_URL` in the environment is not read. Refolio reads no AI key. `doctor` shows
where each setting comes from.

## How to use it for a person

- Write the output next to the input with a new name (`book.pdf` -> `book_refolio.pdf`); never overwrite the scan.
- `make` took about 70 seconds for a 61-page, 130 MB book (CPU, without the text layer). The text layer roughly doubles the time (4 pages of a 600 dpi book: 10 s without, 21 s with). Show progress from the `progress` lines.
- Do not promise better OCR from super-resolution: it is on by default (when installed) for legibility, but its effect on reading accuracy is not shown yet.
- Report the numbers Refolio prints; do not estimate them by eye.

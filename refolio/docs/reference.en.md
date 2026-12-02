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
| `refolio make IN.pdf OUT.pdf [--ocr auto\|on\|off] [--sr auto\|on\|off] [--size auto\|a5\|b5\|a4\|...] [--binding left\|right] [--layout on\|off] [--quality 80] [--workers N]` | A scanned book, easier to read. Spreads (scans wider than tall; `--split auto\|on\|off`) are split into pages at the gutter; each page is straightened, trimmed to the paper (the scanner ground is cleared) and placed on one standard paper size for the whole book, with the text block at the same place on every page (`--size auto`: the smallest standard size the pages fit in at 1:1; a named size enlarges or reduces to fit). Output resolution at most 400 dpi (`--dpi`). Page curl near the spine is flattened where it is visible (`--dewarp auto\|on\|off`). `--binding right`: the right page of a spread comes first (vertical text). Then: binding shadow removed, paper white, grain smoothed, and an invisible text layer (search, copy) when the text recognition is installed (`--ocr auto`). Colour pages stay colour, 1-bit pages stay 1-bit. `--layout off`: every scan stays one page, same size and resolution, only the brightness changes. Super-resolution (`--sr auto`, the default: when the engine is installed; `on`, `off`): grey pages scanned below 300 dpi (`--sr-below`) are super-resolved on the GPU to 400 dpi (`--sr-target`), each only if the glyph guard passes. `progress` lines carry `stage`: `sr`, `analyse`, `pages`, then `ocr`. | `src`, `dst`, `pages`, `seconds`, `ocr`, `sr` (`null`, or `accepted`, `rejected`, `skipped`, `error`, `rejected_pages`), `layout` (`null` with `--layout off`, or `size`, `mm`, `dpi`, `scale`, `spreads`, `dewarped`, `split_check`: scans whose split is out of line with their neighbours, worth a look) |
| `refolio layout IMAGE_OR_FOLDER... --out DIR [--map CSV] [--size auto\|b5\|...] [--dpi 400] [--src-dpi N] [--deskew on\|off] [--binding left\|right] [--plain DIR]` | Page images that are already split (`_L` / `_R` in the name: left / right page; otherwise a single page): each is straightened, trimmed and cleaned as in `make` (no curl flattening, no split) and placed on one paper size for the book; one JPEG per page, same name, in `--out`. All of a page's print stays on the paper (the page is moved, or that page alone is reduced). `--map`: CSV of the affine map per page, scan pixel to output pixel: x' = a·x + b·y + c, y' = d·x + e·y + f (columns `name`, `src_w`, `src_h`, `out_w`, `out_h`, `a`..`f`, `angle`, ...). `--plain DIR`: the same pages as scanned (only cut, straightened and placed), on the same place, so one map serves both. `--src-dpi` when the images do not say their resolution. `--dewarp auto` (default `off`): the glyphs squeezed by the page curl at the spine are widened back where it is visible (lines are not moved); such a page's map is not affine: its row's `grid` names `grid/<name>.json` beside the map, with `step`, `nx`, `ny` and `x`, `y` ([row][column]): the output point of every `step`-th scan pixel, bilinear in between; its `a`..`f` are only the closest affine. | `out`, `map`, `pages`, `size`, `mm`, `dpi`, `scale` |
| `refolio setup [--ocr [--gpu]] [--sr]` | `--ocr`: the text recognition (NDLOCR-Lite, in its own environment, with uv) and its models (about 151 MB); `--gpu`: onnxruntime-gpu (NVIDIA). `--sr`: the super-resolution engine (Real-ESRGAN, a 47 MB download, checked by SHA-256). | `ocr`, `sr` (the engines' paths) |
| `refolio doctor [--gpu]` | What is installed. `--gpu` runs the super-resolution engine once on a tiny image (uses the GPU; takes a few seconds). | `version`, `python`, `platform`, `home`, `packages`, `ocr` (`engine`, `gpu_runtime`), `sr` (`engine`; with `--gpu` also `ok`, `gpus`, `error`) |
| `refolio docs [--lang en\|ja]` | This text. | `text` |
| `refolio spreads BOOK.pdf` | Where each spread would be split, and spreads whose split jumps against the rest of the book (`outlier`). | `rows` |
| `refolio pages PAGE.jpg...` | Defect measures of split pages: `edge_cut`, `shadow_depth`, `shadow_width`, `curvature`. | `rows` |
| `refolio guard ORIGINAL PROCESSED` | Glyph-by-glyph agreement of two images with the same geometry. Exit 1 if any glyph changed. | `glyphs`, `worst_iou`, `n_failed`, `failed` |
| `refolio upscale PAGE --out FILE [--scale 4]` | Super-resolution (Real-ESRGAN, on the GPU). The result is written only if `guard` passes; otherwise `FILE.rejected.*` is written for inspection and the exit code is 1. | `accepted`, `out`, `rejected`, `glyphs`, `n_failed` |

`split`, `process`, `view` and `inbox` also exist (one-step tools and a folder watcher); see `refolio --help`.

## How to use it for a person

- Write the output next to the input with a new name (`book.pdf` -> `book_refolio.pdf`); never overwrite the scan.
- `make` took about 70 seconds for a 61-page, 130 MB book (CPU, without the text layer). The text layer roughly doubles the time (4 pages of a 600 dpi book: 10 s without, 21 s with). Show progress from the `progress` lines.
- Do not promise better OCR from super-resolution: it is on by default (when installed) for legibility, but its effect on reading accuracy is not shown yet.
- Report the numbers Refolio prints; do not estimate them by eye.

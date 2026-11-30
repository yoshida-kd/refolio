# Changelog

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

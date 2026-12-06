# Scanning tips

Text sunk into the fold, missing from the scan or the copy, cannot be brought back by any processing. Small changes to
how a book is scanned make a large difference.

## Press the gutter flat

Press the spine gently so the gutter does not lift. Curl and shadow at the gutter do the most damage to the text.

## Thick books one page at a time

In a spread the gutter sinks. Put the gutter against the edge of the glass and scan one page at a time; the page stays
flat right up to the spine. Refolio takes page-by-page scans as they are.

## Use a book cradle

A stand that holds the book open at an angle keeps the gutter flat without straining the binding.

## Keep other pages out of the picture

The edges of the pages beside the page show up as a band of shadow. Refolio removes it, but covering the outside of
the book with black or white paper gives a cleaner scan.

## Go lighter

A darker setting on a copier merges the shadow with the text and fills in the glyphs. A lighter copy leaves clearer
text once the shadow is removed.

## 300 dpi or more, in greyscale

Black-and-white scanning keeps glyphs in the shadow with their gaps in them. Scans below 300 dpi are helped by
super-resolution, but finer scans give better results.

## Overhead scanners (ScanSnap SV600)

With a scanner that reads the book from above, like the SV600, Refolio splits the spread into pages, straightens each
curled page between its top and bottom edges, and paints the hands holding the book white. For that it needs to see
the black ground around the book, the colour of the skin, and the edges of the pages. In ScanSnap Home set the
following (names as in the ScanSnap Home 2.x help; other versions may differ).

### ScanSnap Home settings

| Where | Setting | Value | Why |
|---|---|---|---|
| Scan settings | Colour mode | **Colour** | Hands are found by the colour of the skin. Grey scans are straightened too, but hands stay |
| Scan settings | Image quality | **Excellent** (600 dpi) | Glyphs near the gutter come out squeezed; Super Fine (300 dpi) works, finer is better |
| Feed options | Make the color in the scanned image darker | **On** (required) | Off, the colour correction washes the paper out and thin strokes and pale glyphs fade. Refolio makes the paper white again |
| Feed options | Document type to scan | Flat document | Don't use the corrections for books and magazines (straightening, splitting, painting fingers): Refolio works from the uncorrected spread |
| Feed options | Paper size | The whole scan area (A3) | The black ground on every side tells Refolio the scan was made from above |
| Feed options | Correct distorted text | Off | Refolio straightens the rows; straightening twice bends them |
| Scan options | Correct skewed text automatically | Off | Refolio does this too |
| Detailed settings (Scan) | Remove blank pages automatically | Off | Keeps the page order |
| Detailed settings (File format) | File format | PDF | One PDF per book, for Refolio |
| Detailed settings (File format) | Convert to searchable PDF | Off | Refolio adds a text layer to the finished pages |
| Detailed settings (File size) | Compression | Low (quality first) | Fine glyphs at the gutter survive |
| Feed options | Condition to start the next scan | Page turning detection (optional) | Turning the page starts the next scan |

### Placing and holding the book

- Put the book on the black background pad (or black cloth or paper) so black ground shows all around it.
- Hold the book by its outer edges. Keep your fingers off the print: a page with a finger on the print is left as
  scanned, hand and all, and reported at the end.
- Where a finger presses, the paper goes down and the rows around it bend toward the finger. Refolio levels them, but
  hold as far out in the margin as you can.
- The gutter sinks under the book's weight. Don't force a stiff book flat: Refolio straightens the curl. Within about
  1-3 cm of the gutter the print stays narrower than the rest for now.
- A thick book (a few cm) can come out blurred: the SV600's focus is fixed. Raising the book about 5 cm on something of
  the same size or smaller (another book, a box) made every glyph sharp on a 3 cm handbook, and NDLOCR read more of
  its index correctly. Keep black ground around the book, and the open book inside the scan area: raised, it looks
  larger.

### On the Refolio side

Refolio recognises spreads scanned from above by itself. The book is held above the base, so its size is known only
roughly (more so when it is raised), and the pages are put on the nearest A size (a B6 book on A5). For the book's own size choose it in the VS Code
setting **Refolio: Paper Size** (`refolio.paperSize`).

"""Book-level page geometry: decide margins once per book, separately for left and right pages, instead of page by
page; use the printed page number as the reference point.

Nothing here crops by default: callers that store coordinates against the uncropped page can use the offsets only.
"""
import cv2
import numpy as np

from .illum import flatten
from .metrics import char_height


def _thin(st, ch, thin, at_edge=False):
    """A broken line, not glyphs: most pieces (70%) narrower than `thin` glyphs and two or more of them taller than
    1.2 glyphs (a column of 〃 is as narrow, but no taller than a glyph). at_edge: the strip lies against the
    paper's edge, where no text is printed: narrow pieces are enough (test book 2013 180: stripes broken into pieces
    no taller than a glyph made the text block 145 mm wide; the page came out with a wide outer margin and the
    text against the spine)."""
    narrow = (st[:, 2] <= thin * ch).mean() >= .7
    return narrow and (at_edge or (st[:, 3] > 1.2 * ch).sum() >= 2)


def _edge_strips(st, ch, sides=(1, -1), gap=2, span=2.5, thin=.8, width=None, edge=.03):
    """Components in a strip at either side of the page that is no wider than `span` glyphs, stands `gap` glyphs or
    more apart from the rest and is made of thin pieces (_thin): the stripes of the book's other
    pages at the edge of a copy, which the copier breaks into glyph-tall pieces (test book 2013, 2026-11-29: they made the text block the whole paper, 150 mm wide on a
    155 mm page, on most left pages; two stripes with their grey edges were up to 1.8 glyphs wide). The text block only
    places the page, but glyphs must stay in it: a column of glyphs at the spine (室 on test book 2013 175) is a strip
    too, and is kept because its pieces are glyph-wide."""
    out = np.zeros(len(st), bool)
    if len(st) < 2:
        return out
    for sign in sides:                         # 1: from the left edge (x0 rising), -1: from the right (-x1 rising)
        for _ in range(4):                     # a speck before the strip, then the strip(s)
            live = np.nonzero(~out)[0]
            s = st[live]
            near = s[:, 0] if sign == 1 else -(s[:, 0] + s[:, 2])
            far = s[:, 0] + s[:, 2] if sign == 1 else -s[:, 0]
            o = np.argsort(near)
            reach = np.maximum.accumulate(far[o])        # how far the strip reaches after the first k components
            cut = np.nonzero(near[o][1:] - reach[:-1] >= gap * ch)[0]
            if not len(cut):
                break
            k = cut[0] + 1
            at_edge = width is not None and (near[o][0] if sign == 1 else width + near[o][0]) <= edge * width
            if reach[k - 1] - near[o][0] > span * ch or k >= .2 * len(st) or not _thin(s[o[:k]], ch, thin, at_edge):
                break
            out[live[o[:k]]] = True
    return out


def text_box(gray, scale=4, outer=None):
    """(x0, y0, x1, y1) of the text block at full resolution: 1st/99th percentile of glyph component edges
    (robust to specks and to a crease line at the edge). outer: "left" / "right", the page's outer side (a half of a
    spread), where the edges of the other pages are taken out (_edge_strips); only there: at the spine a column of 〃
    in the shadow passed for a strip (test book 2013 173)."""
    H, W = gray.shape
    small = cv2.resize(gray, (W // scale, H // scale), interpolation=cv2.INTER_AREA)
    m = flatten(small) < 150
    ch = char_height(m) or 8
    n, _, st, _ = cv2.connectedComponentsWithStats(m.astype(np.uint8), connectivity=8)
    ok = st[1:][(st[1:, 3] >= .3 * ch) & (st[1:, 3] <= 3 * ch) & (st[1:, 2] <= 4 * ch)]
    if outer:
        ok = ok[~_edge_strips(ok, ch, (1,) if outer == "left" else (-1,), width=small.shape[1])]
    if len(ok) < 10:
        return None
    x0 = np.percentile(ok[:, 0], 1); y0 = np.percentile(ok[:, 1], 1)
    x1 = np.percentile(ok[:, 0] + ok[:, 2], 99); y1 = np.percentile(ok[:, 1] + ok[:, 3], 99)
    return [int(v * scale) for v in (x0, y0, x1, y1)]


def page_number(gray, band=.08, scale=4):
    """Centre (x, y) of the printed page number in the bottom band (a short run of glyphs near the horizontal
    middle, e.g. "— 200 —"), or None."""
    H, W = gray.shape
    small = cv2.resize(gray, (W // scale, H // scale), interpolation=cv2.INTER_AREA)
    h, w = small.shape
    m = flatten(small) < 150
    ch = char_height(m) or 8
    y0 = int((1 - band) * h)
    n, _, st, cen = cv2.connectedComponentsWithStats(m[y0:].astype(np.uint8), connectivity=8)
    c = [(cen[i][0], cen[i][1] + y0) for i in range(1, n)
         if .3 * ch <= st[i, 3] <= 1.5 * ch and st[i, 4] >= 4 and .25 * w <= cen[i][0] <= .75 * w]
    if not c:
        return None
    xs = np.array([p[0] for p in c]); ys = np.array([p[1] for p in c])
    keep = np.abs(xs - np.median(xs)) <= 4 * ch
    return [float(np.mean(xs[keep]) * scale), float(np.median(ys[keep]) * scale)]


def book_offsets(numbers):
    """numbers: {key: (x, y) or None} for pages of one side. Returns {key: (dx, dy)} that moves each page number to
    the side's median position (pages without a number get (0, 0))."""
    pts = np.array([v for v in numbers.values() if v is not None], float)
    if not len(pts):
        return {k: (0.0, 0.0) for k in numbers}
    med = np.median(pts, axis=0)
    return {k: ((float(med[0] - v[0]), float(med[1] - v[1])) if v is not None else (0.0, 0.0)) for k, v in numbers.items()}


def book_box(boxes, pad=.02):
    """One crop box for all pages of one side: the 90th-percentile extent of the text boxes, plus pad (share of
    the box size). boxes: list of (x0, y0, x1, y1) in a common frame (after book_offsets)."""
    b = np.array([x for x in boxes if x is not None], float)
    x0, y0 = np.percentile(b[:, 0], 10), np.percentile(b[:, 1], 10)
    x1, y1 = np.percentile(b[:, 2], 90), np.percentile(b[:, 3], 90)
    px, py = pad * (x1 - x0), pad * (y1 - y0)
    return [int(x0 - px), int(y0 - py), int(x1 + px), int(y1 + py)]

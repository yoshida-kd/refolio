"""Measures of scan defects, each tied to a failure a reader actually reported.

- edge_cut: glyphs cut by the page edge (a wrong spread split). 2009 176_R / 184_R / 190_R / 198_R / 200_R.
- shadow: how dark and how wide the binding shadow is on a page.
- curvature: how much text lines bend near the spine (page curl).
"""
import cv2
import numpy as np

from .illum import flatten, background


def char_height(m):
    """Typical glyph height of a boolean ink mask (0 if none). A kanji is several components (radicals, strokes),
    so the strokes are first closed together with a kernel of half the median component size, then the median
    height of the merged components that are at least that size is taken."""
    u = m.astype(np.uint8)
    n, _, st, _ = cv2.connectedComponentsWithStats(u, connectivity=8)
    hs = st[1:, 3][(st[1:, 4] >= 6) & (st[1:, 3] >= 4)]
    if not len(hs):
        return 0.0
    h0 = float(np.median(hs))
    k = max(3, int(h0 * .5))
    n, _, st, _ = cv2.connectedComponentsWithStats(cv2.morphologyEx(u, cv2.MORPH_CLOSE, np.ones((k, k), np.uint8)), connectivity=8)
    hs = st[1:, 3][(st[1:, 3] >= h0) & (st[1:, 2] <= 4 * st[1:, 3])]
    return float(np.median(hs)) if len(hs) else h0


def edge_cut(gray, side, depth=None, scale=4):
    """Share of text rows whose ink touches the page edge on the spine side.
    side: "left" (a right-hand page: its spine is on the left) or "right" (a left-hand page).
    A clean split leaves a strip of paper; a cut one leaves glyph halves touching the edge.
    Only glyph-sized components count (the crease line is tall and thin; specks are tiny)."""
    H, W = gray.shape
    small = cv2.resize(gray, (W // scale, H // scale), interpolation=cv2.INTER_AREA)
    m = flatten(small) < 150
    ch = char_height(m) or 8
    d = depth or max(2, int(ch * .15))
    n, lab, st, _ = cv2.connectedComponentsWithStats(m.astype(np.uint8), connectivity=8)
    h, w = m.shape
    ok = (st[:, 3] >= .3 * ch) & (st[:, 3] <= 2.5 * ch) & (st[:, 2] <= 3 * ch) & (st[:, 4] >= 4)
    ok[0] = False
    strip = lab[int(.05 * h):int(.95 * h), :d] if side == "left" else lab[int(.05 * h):int(.95 * h), w - d:]
    touched = np.isin(strip, np.nonzero(ok)[0]).any(axis=1)
    rows = m[int(.05 * h):int(.95 * h)].any(axis=1)
    return float(touched.sum() / max(1, rows.sum()))


def shadow(gray, side):
    """(depth, width): 1 - darkest/typical paper brightness, and the share of the width darker than 85% of the
    paper, measured from the spine side."""
    h, w = gray.shape
    small = cv2.resize(gray, (w // 4, h // 4), interpolation=cv2.INTER_AREA)
    prof = background(small)[int(.1 * small.shape[0]):int(.9 * small.shape[0])].mean(axis=0)
    paper = np.percentile(prof, 90)
    p = prof if side == "right" else prof[::-1]
    dark = p < .85 * paper
    k = 0
    for v in dark[::-1]:
        if not v:
            break
        k += 1
    return float(1 - p.min() / paper), float(k / len(p))


def text_lines(m, ch):
    """Group glyph components of a boolean mask into horizontal text lines: list of arrays (x_center, y_bottom, w, h)."""
    n, _, st, cen = cv2.connectedComponentsWithStats(m.astype(np.uint8), connectivity=8)
    comps = [(cen[i][0], st[i, 1] + st[i, 3], st[i, 2], st[i, 3]) for i in range(1, n)
             if .5 * ch <= st[i, 3] <= 1.6 * ch and st[i, 2] <= 2 * ch]
    comps.sort()
    lines = []
    for c in comps:
        best = None
        for L in lines:
            x, y = L[-1][0], L[-1][1]
            if 0 < c[0] - x <= 2.5 * ch and abs(c[1] - y) <= .35 * ch:
                if best is None or abs(c[1] - y) < abs(c[1] - best[-1][1]):
                    best = L
        if best is None:
            lines.append([c])
        else:
            best.append(c)
    return [np.array(L, float) for L in lines if len(L) >= 4]


def curvature(gray, scale=2):
    """Median over text lines of the bend: max |deviation| of a quadratic fit from its chord, in glyph heights.
    0 for a flat page; page curl near the spine gives 0.1-0.5."""
    H, W = gray.shape
    small = cv2.resize(gray, (W // scale, H // scale), interpolation=cv2.INTER_AREA)
    m = flatten(small) < 150
    ch = char_height(m)
    if not ch:
        return 0.0
    bends = []
    for L in text_lines(m, ch):
        x, y = L[:, 0], L[:, 1]
        if x.max() - x.min() < 6 * ch:
            continue
        p = np.polyfit(x, y, 2)
        xs = np.linspace(x.min(), x.max(), 20)
        fit = np.polyval(p, xs)
        chord = fit[0] + (fit[-1] - fit[0]) * (xs - xs[0]) / (xs[-1] - xs[0])
        bends.append(np.abs(fit - chord).max() / ch)
    return float(np.median(bends)) if bends else 0.0

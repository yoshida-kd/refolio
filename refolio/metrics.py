"""Measures of scan defects, each tied to a failure a reader actually reported.

- edge_cut: glyphs cut by the page edge (a wrong spread split). 2009 176_R / 184_R / 190_R / 198_R / 200_R.
- shadow: how dark and how wide the binding shadow is on a page.
- curvature: how much text lines bend near the spine (page curl).
"""
import cv2
import numpy as np

from .illum import flatten, background


def components(m):
    """(n, stats, centroids) of the 8-connected components of a boolean mask: the callers that measure the same mask
    (dewarp: char_height, text_lines, _spine_ruby, the stretch) take it once as `cc`."""
    n, _, st, cen = cv2.connectedComponentsWithStats(m.astype(np.uint8), connectivity=8)
    return n, st, cen


def char_height(m, cc=None):
    """Typical glyph height of a boolean ink mask (0 if none). A kanji is several components (radicals, strokes),
    so the strokes are first closed together with a kernel of half the median component size, then the median
    height of the merged components that are at least that size is taken. cc: components(m), when known."""
    u = m.astype(np.uint8)
    n, st, _ = cc or components(m)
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


def column_index(m, ch):
    """Index of the column each x lies in: vertical rules (a run of ink over 8 glyphs tall, allowed to wander 2 px
    sideways) split the page. Glyphs are never chained across one."""
    d = cv2.dilate(m.astype(np.uint8), np.ones((1, 5), np.uint8))
    rule = cv2.morphologyEx(d, cv2.MORPH_OPEN, np.ones((max(3, int(8 * ch)), 1), np.uint8))
    on = rule.any(0).astype(int)
    return np.cumsum(np.diff(np.r_[0, on]) == 1) * 2 - on      # 0, rule, 2, rule, 4 ...: halved below


def text_lines(m, ch, spine=None, near=0, cc=None, gap=2.5, columns=None):
    """Group glyph components of a boolean mask into horizontal text lines: list of arrays (x_center, y_bottom, w, h).
    spine ("left" / "right"): also take the spine-most glyph joined to its furigana (_spine_ruby), within `near`
    pixels of that edge; the arrays then have a 5th column, 1 for such a glyph. cc: components(m), when known.
    gap: the farthest two neighbours of a line may be apart (centre to centre, glyph heights).
    columns: column_index(m, ch): no line goes across a vertical rule."""
    n, st, cen = cc = cc or components(m)
    comps = [(cen[i][0], st[i, 1] + st[i, 3], st[i, 2], st[i, 3]) for i in range(1, n)
             if .5 * ch <= st[i, 3] <= 1.6 * ch and st[i, 2] <= 2 * ch]
    comps.sort()
    lines = []
    for c in comps:
        best = None
        for L in lines:
            x, y = L[-1][0], L[-1][1]
            if 0 < c[0] - x <= gap * ch and abs(c[1] - y) <= .35 * ch:
                if columns is not None and columns[int(x)] // 2 != columns[int(c[0])] // 2:
                    continue
                if best is None or abs(c[1] - y) < abs(c[1] - best[-1][1]):
                    best = L
        if best is None:
            lines.append([c])
        else:
            best.append(c)
    if spine in ("left", "right"):
        # a name of 3 glyphs plus its joined last one makes 4: lines of 3 may still grow
        grown = _spine_ruby([np.c_[np.array(L, float), np.zeros(len(L))] for L in lines if len(L) >= 3],
                            [c for L in lines if len(L) < 3 for c in L], m, ch, spine, near, cc)
        return [L for L in grown if len(L) >= 4]
    return [np.array(L, float) for L in lines if len(L) >= 4]


def _spine_ruby(lines, loose, m, ch, spine, near, cc=None):
    """The spine-most glyph of a line, joined to the furigana under it, is one component 1.2-2 glyphs tall whose
    bottom is the furigana's: it fits no line by its bottom and was left out, and the dewarp left that last glyph low
    or high where the curl is (METI 2010 58_L 博, 74_L 紀, 66_L 幸; 2026-12-05). Such a component, within `near` of
    the spine and just beyond a line's spine end with its top level with that end glyph's top, is added to the line
    with the line's glyph height (its bottom set from its top). Only there: anywhere in a page a tall component taken
    this way tore rows (2010 232_R 上席総括審査官)."""
    n, st, cen = cc or components(m)
    W = m.shape[1]
    tall = [(cen[i][0], st[i, 1] + st[i, 3], st[i, 2], st[i, 3]) for i in range(1, n)
            if 1.2 * ch < st[i, 3] <= 2 * ch and st[i, 2] <= 2 * ch]
    tall += [c for c in loose if c[3] > 1.2 * ch]
    members = {(round(g[0], 1), round(g[1], 1)) for L in lines for g in L}
    tall = [c for c in tall if (round(c[0], 1), round(c[1], 1)) not in members and c[2] >= .6 * ch]
    out = []
    for L in lines:
        t = L[L[:, 3] >= .8 * ch]
        # a real line of print: at least 3 full glyphs over 4 glyphs' width (a 4-point fit over 2.5 glyphs bent the
        # field by half a glyph: METI 2010 46_L, 2026-12-05)
        if len(t) < 3 or t[:, 0].max() - t[:, 0].min() < 4 * ch:
            out.append(L)
            continue
        end = L[np.argmax(L[:, 0])] if spine == "right" else L[np.argmin(L[:, 0])]
        top = end[1] - end[3]
        hs = L[(L[:, 3] >= .8 * ch) & (L[:, 3] <= 1.2 * ch), 3]
        h = float(np.median(hs)) if len(hs) else float(ch)
        best = None
        for c in tall:
            gap = (c[0] - end[0]) if spine == "right" else (end[0] - c[0])
            zone = (W - c[0]) if spine == "right" else c[0]
            if .5 * ch < gap <= 2.5 * ch and zone <= near and abs((c[1] - c[3]) - top) <= .35 * ch:
                if best is None or gap < best[0]:
                    best = (gap, c)
        if best is not None:
            c = best[1]
            L = np.vstack([L, [c[0], c[1] - c[3] + h, c[2], h, 1]])
        out.append(L)
    return out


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

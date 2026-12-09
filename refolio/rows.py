"""Rows of print on a laid-out page (`refolio layout` output), and their place on the original scan.

page_rows finds rows from glyph components, not from an ink projection, so a page that still bends a little, a
name set with wide even spacing, or glyphs sunk in the binding shadow do not break rows apart or join them:
  - components .5-1.6 glyph tall (furigana and dots are left out; one 1.6-2.4 tall, a glyph joined to the furigana
    under it, is cut at its thinnest row; parts at least .5 wide stacked within 1.2, as 吉, 三 or 管, are one) are chained left to right while the gap is at
    most GAP glyphs and the bottoms are within .35 glyph (metrics.text_lines' rule, kept for any length);
  - the pieces are joined into one row when their bottoms (median of the full-height glyphs) are within JOIN_DY
    glyph and the gap between them is at most JOIN_GAP glyphs; neither step crosses a vertical rule (a column's edge);
  - rows of one column overlapping by half the lower one's height, at most JOIN_GAP glyphs apart and together at
    most 1.3 glyph tall (unless one is a lone glyph's piece within the other's width, or a narrow one touching it: the 忄 of 情), are one row (a name set between the two lines of a wrapped title stays its own row; a
    glyph joined to its furigana, a part of a glyph whose bottom is off the line, a first glyph standing apart);
  - a flat part left over (一, a stroke of 三) whose middle lies within a row's height, near it, joins it;
  - furigana that came in anyway are put out again: the baseline is fitted once more without glyphs .15 glyph off
    it, pieces wholly under it (.1 glyph) leave the row, and glyph boxes end .25 glyph under it;
  - each row's baseline is a quadratic through the bottoms of its full-height glyphs (a line through two, a constant
    through one), in output pixels.
to_source carries output points back to the scan: the map row's affine, or for a dewarped page its grid (the
output point of every step-th scan pixel, bilinear in between), inverted by Newton's method from the nearest grid point.
Asked for by meti-handbook (2026-12-05) to cut name rows for NDLOCR in place of an ink projection (rowbands.py)."""
import csv
import json
import os

import cv2
import numpy as np

from .paths import default_workers
from .illum import flatten
from .metrics import char_height

GAP, JOIN_DY, JOIN_GAP = 2.5, .3, 6.0


def _rules(m, ch):
    """Index of the column each x lies in: vertical rules (a run of ink over 8 glyphs tall, allowed to wander 2 px
    sideways) split the page. Glyphs are never chained across one."""
    d = cv2.dilate(m.astype(np.uint8), np.ones((1, 5), np.uint8))
    rule = cv2.morphologyEx(d, cv2.MORPH_OPEN, np.ones((max(3, int(8 * ch)), 1), np.uint8))
    on = rule.any(0).astype(int)
    return np.cumsum(np.diff(np.r_[0, on]) == 1) * 2 - on      # 0, rule, 2, rule, 4 ...: halved below


def page_rows(gray):
    """Rows of one page image (grey). Returns (ch, rows): rows are dicts with column (0, 1, ...: between vertical
    rules, counted from the left), box [x0, y0, x1, y1], baseline [a, b, c] (y = a x^2 + b x + c), glyphs [[x0, y0, x1, y1]]
    left to right; in the image's pixels, top to bottom."""
    m = flatten(gray) < 150
    n, lab, st, cen = cv2.connectedComponentsWithStats(m.astype(np.uint8), connectivity=8)
    ch = char_height(m, (n, st, cen))
    if not ch:
        return 0, []
    comps, parts, stacks = [], [], []
    for i in range(1, n):
        x, y, w, h = (int(v) for v in st[i, :4])
        if w > 2 * ch:
            continue
        if 1.6 * ch < h <= 2.4 * ch:                          # a glyph joined to the furigana under it: cut at the
            ink = (lab[y:y + h, x:x + w] == i).sum(1)         # thinnest row .8-1.4 glyph from its top
            lo, hi = int(.8 * ch), min(h - 1, int(1.4 * ch))
            if hi <= lo:
                continue
            h = lo + int(np.argmin(ink[lo:hi]))
        if h < ch and w >= .5 * ch:                          # may be a part of a glyph stacked on another
            parts.append([x, y, x + w, y + h])
        elif .5 * ch <= h <= 1.6 * ch:
            comps.append((float(x), float(y), float(x + w), float(y + h)))
    for p in sorted(parts, key=lambda p: p[1]):               # 吉 (士 over 口), 三, 管 (竹 over the rest): parts
        # at least .5 glyph wide (furigana are narrower) stacked within 1.2 glyph are one glyph
        for q in stacks:
            ox = min(p[2], q[2]) - max(p[0], q[0])
            if ox >= .5 * min(p[2] - p[0], q[2] - q[0]) and 0 <= p[1] - q[3] <= .3 * ch and p[3] - q[1] <= 1.2 * ch:
                q[:] = [min(p[0], q[0]), q[1], max(p[2], q[2]), p[3]]
                break
        else:
            stacks.append(list(p))
    comps += [tuple(float(v) for v in q) for q in stacks if .5 * ch <= q[3] - q[1] <= 1.6 * ch]
    comps.sort()
    col = _rules(m, ch)
    at = lambda x: int(col[min(max(int(x), 0), len(col) - 1)]) // 2   # noqa: E731  column between rules
    pieces = []
    for c in comps:
        best = None
        for P in pieces:
            last = P[-1]
            if 0 <= c[0] - last[2] <= GAP * ch and abs(c[3] - last[3]) <= .35 * ch and at(last[2]) == at(c[0]):
                if best is None or abs(c[3] - last[3]) < abs(c[3] - best[-1][3]):
                    best = P
        if best is None:
            pieces.append([c])
        else:
            best.append(c)

    def bottom(P):
        t = [g[3] for g in P if g[3] - g[1] >= .8 * ch]
        return float(np.median(t if t else [g[3] for g in P]))
    rows = []
    for P in sorted(pieces, key=lambda P: P[0][0]):
        yb, a = bottom(P), P[0][0]
        best = None
        for R in rows:
            z = R["glyphs"][-1][2]
            if z <= a <= z + JOIN_GAP * ch and abs(R["yb"] - yb) <= JOIN_DY * ch and at(z) == at(a):
                if best is None or abs(R["yb"] - yb) < abs(best["yb"] - yb):
                    best = R
        if best is None:
            rows.append(dict(yb=yb, glyphs=list(P)))
        else:
            best["glyphs"] += P
            best["yb"] = bottom(best["glyphs"])
    # one printed line can still be several rows: a glyph joined to its furigana sits lower, a first glyph stands
    # apart. Rows of one column that overlap by half the lower one's height, with at most JOIN_GAP glyphs between
    # them, are one row (two lines of a wrapped title overlap far less: they are a line apart).
    kept = []
    for R in rows:
        g = np.array(R["glyphs"])
        kept.append(dict(glyphs=list(R["glyphs"]), box=[g[:, 0].min(), g[:, 1].min(), g[:, 2].max(), g[:, 3].max()]))
    def score(A, B):
        a, b = A["box"], B["box"]
        lo = min(a[3] - a[1], b[3] - b[1])
        ov = (min(a[3], b[3]) - max(a[1], b[1])) / max(lo, 1)
        gap = max(a[0], b[0]) - min(a[2], b[2])
        tall = max(a[3], b[3]) - min(a[1], b[1])
        g1 = min((A, B), key=lambda K: len(K["glyphs"]))      # a lone glyph's piece within the other's width
        pw = g1["box"][2] - g1["box"][0]
        piece = len(g1["glyphs"]) == 1 and (min(a[2], b[2]) - max(a[0], b[0]) >= .5 * pw or
                                            (pw < .5 * ch and gap <= .25 * ch))   # or a narrow one beside it
        if ov < .5 or (tall > 1.3 * ch and not piece) or gap > JOIN_GAP * ch or at(min(a[2], b[2])) != at(max(a[0], b[0])) or at(a[0]) != at(b[0]):
            return None
        return ov - abs((a[1] + a[3]) - (b[1] + b[3])) / (2 * ch)   # the best overlap, then the nearest middle
    while True:                                              # best pair first: a name set between the two lines of
        best = None                                          # a wrapped title is not pulled to one of them before
        for i, A in enumerate(kept):                         # its own glyphs are together
            for B in kept[i + 1:]:
                v = score(A, B)
                if v is not None and (best is None or v > best[0]):
                    best = (v, A, B)
        if best is None:
            break
        _, A, B = best
        a, b = A["box"], B["box"]
        A["glyphs"] += B["glyphs"]
        A["box"] = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
        kept.remove(B)
    for q in stacks:                                         # what is left flat (一, a stroke of 三) whose middle
        if q[3] - q[1] >= .5 * ch:                           # lies within a row's height, near it, is in that row;
            continue                                         # furigana lie under the row and stay out
        cy = (q[1] + q[3]) / 2
        for K in kept:
            b = K["box"]
            gap = max(q[0], b[0]) - min(q[2], b[2])
            if b[1] <= cy <= b[3] and gap <= GAP * ch and at(q[0]) == at(b[0]):
                K["glyphs"].append(tuple(float(v) for v in q))
                K["box"] = [min(b[0], q[0]), min(b[1], q[1]), max(b[2], q[2]), max(b[3], q[3])]
                break
    out = []
    for R in kept:
        g = np.array(sorted(R["glyphs"]), float)
        hh = g[:, 3] - g[:, 1]
        full = g[(hh >= .8 * ch) & (hh <= 1.25 * ch)]               # not a glyph joined to its furigana
        t = full if len(full) else g

        def fit(t):
            x, y = (t[:, 0] + t[:, 2]) / 2, t[:, 3]
            deg = min(2, len(np.unique(np.round(x))) - 1)
            p = np.polyfit(x, y, deg) if deg > 0 else np.array([np.median(y)])
            return np.r_[np.zeros(3 - len(p)), p]
        p = fit(t)
        if len(t) >= 3:                                      # once more without a glyph off the line (one that
            off = np.abs(np.polyval(p, (t[:, 0] + t[:, 2]) / 2) - t[:, 3]) > .15 * ch   # took furigana with it)
            if (~off).sum() >= 2:
                p = fit(t[~off])
        base = np.polyval(p, (g[:, 0] + g[:, 2]) / 2)
        g = g[g[:, 1] <= base + .1 * ch]                     # furigana: wholly under the line
        base = np.polyval(p, (g[:, 0] + g[:, 2]) / 2)
        g[:, 3] = np.minimum(g[:, 3], base + .25 * ch)       # a glyph that took furigana with it ends at the line
        if not len(g):
            continue
        out.append(dict(column=int(at(g[0, 0])),
                        box=[float(g[:, 0].min()), float(g[:, 1].min()), float(g[:, 2].max()), float(g[:, 3].max())],
                        baseline=[float(v) for v in p], glyphs=g.tolist()))
    out.sort(key=lambda r: (r["box"][1] + r["box"][3], r["box"][0]))
    return float(ch), out


# ---------------------------------------------------------------- output -> scan

def load_map(map_csv, name):
    """The map row of one page (by its image name) and its grid (or None), from `refolio layout`'s map.csv."""
    with open(map_csv, newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            if r["name"] == name:
                grid = None
                if r.get("grid"):
                    with open(os.path.join(os.path.dirname(map_csv), r["grid"]), encoding="utf-8") as g:
                        grid = json.load(g)
                return r, grid
    raise KeyError(name)


def _forward(src, grid):
    """Scan points (n, 2) -> output points through the grid: bilinear between its points, linear beyond its edge
    (not clipped: a flat edge would leave Newton's method without a slope)."""
    gx, gy, s = np.asarray(grid["x"], float), np.asarray(grid["y"], float), grid["step"]
    u, v = src[:, 0] / s, src[:, 1] / s
    j = np.clip(np.floor(u).astype(int), 0, gx.shape[1] - 2)
    i = np.clip(np.floor(v).astype(int), 0, gx.shape[0] - 2)
    fu, fv = u - j, v - i

    def lerp(a):
        return ((a[i, j] * (1 - fu) + a[i, j + 1] * fu) * (1 - fv) + (a[i + 1, j] * (1 - fu) + a[i + 1, j + 1] * fu) * fv)
    return np.c_[lerp(gx), lerp(gy)]


def to_source(pts, row, grid=None, iters=30):
    """Output points (n, 2) -> points on the original scan. row: the page's map.csv row; grid: its grid (load_map).
    With a grid: Newton's method on the grid's forward map, from the nearest grid point, each step at most one grid
    step long."""
    pts = np.asarray(pts, float).reshape(-1, 2)
    if grid is None:
        a, b, c, d, e, f = (float(row[k]) for k in "abcdef")
        return np.linalg.solve(np.array([[a, b], [d, e]]), (pts - [c, f]).T).T
    gx, gy, s = np.asarray(grid["x"], float), np.asarray(grid["y"], float), grid["step"]
    g = np.c_[gx.ravel(), gy.ravel()]
    src = np.empty_like(pts)
    for k in range(0, len(pts), 512):                        # nearest grid point as the start
        q = pts[k:k + 512]
        n = np.argmin(((q[:, None, :] - g[None]) ** 2).sum(-1), axis=1)
        src[k:k + 512] = np.c_[n % gx.shape[1], n // gx.shape[1]] * s
    h = .5
    for _ in range(iters):
        y = _forward(src, grid)
        r = y - pts
        if np.abs(r).max() < .01:
            break
        jx = (_forward(src + [h, 0], grid) - y) / h
        jy = (_forward(src + [0, h], grid) - y) / h
        det = jx[:, 0] * jy[:, 1] - jy[:, 0] * jx[:, 1]
        det = np.where(np.abs(det) < 1e-6, 1e-6, det)
        dx = np.c_[(jy[:, 1] * r[:, 0] - jy[:, 0] * r[:, 1]) / det, (-jx[:, 1] * r[:, 0] + jx[:, 0] * r[:, 1]) / det]
        size = np.linalg.norm(dx, axis=1, keepdims=True)
        src = src - dx * np.minimum(1, s / np.maximum(size, 1e-9))
    return src


def to_output(pts, row, grid=None):
    """Scan points (n, 2) -> output points (the other way, for a check or for marks kept on the scan)."""
    pts = np.asarray(pts, float).reshape(-1, 2)
    if grid is not None:
        return _forward(pts, grid)
    a, b, c, d, e, f = (float(row[k]) for k in "abcdef")
    return np.c_[a * pts[:, 0] + b * pts[:, 1] + c, d * pts[:, 0] + e * pts[:, 1] + f]


def page_json(image, map_csv=None):
    """page_rows of one laid-out page, as written by `refolio rows`: with map_csv, every box and glyph also on the
    scan (as the 4 corners, since a box on the output is not a box there), and the baseline as points on both."""
    gray = cv2.imread(image, cv2.IMREAD_GRAYSCALE)
    if gray is None:
        raise OSError(image)
    ch, rows = page_rows(gray)
    name = os.path.basename(image)
    m = load_map(map_csv, name) if map_csv else None

    def corners(b):
        return [[b[0], b[1]], [b[2], b[1]], [b[2], b[3]], [b[0], b[3]]]
    out = []
    for k, r in enumerate(rows):
        xs = np.linspace(r["box"][0], r["box"][2], 9)
        base = np.c_[xs, np.polyval(r["baseline"], xs)]
        item = dict(row=k, column=r["column"], box=[round(v, 1) for v in r["box"]],
                    baseline=r["baseline"], baseline_points=np.round(base, 1).tolist(),
                    glyphs=[[round(v, 1) for v in g] for g in r["glyphs"]])
        if m:
            row, grid = m
            item["source"] = dict(
                box=np.round(to_source(corners(r["box"]), row, grid), 1).tolist(),
                baseline_points=np.round(to_source(base, row, grid), 1).tolist(),
                glyphs=[np.round(to_source(corners(g), row, grid), 1).tolist() for g in r["glyphs"]])
        out.append(item)
    return dict(name=name, width=gray.shape[1], height=gray.shape[0], char_height=round(ch, 1),
                source=dict(width=int(m[0]["src_w"]), height=int(m[0]["src_h"])) if m else None, rows=out)


def main(argv=None):
    """python -m refolio.rows OUT_DIR MAP_CSV [IMAGE ...]: one JSON per page (page_json) in OUT_DIR; with no image,
    every page map.csv names, from its folder. Not a refolio command (yet): no --json events, no translation."""
    import sys
    from concurrent.futures import ProcessPoolExecutor
    args = sys.argv[1:] if argv is None else argv
    if len(args) < 2:
        print(main.__doc__)
        return 2
    out, map_csv, images = args[0], args[1], args[2:]
    if not images:
        with open(map_csv, newline="", encoding="utf-8") as fh:
            images = [os.path.join(os.path.dirname(map_csv), r["name"]) for r in csv.DictReader(fh)]
    os.makedirs(out, exist_ok=True)
    with ProcessPoolExecutor(default_workers()) as ex:
        for f, d in zip(images, ex.map(page_json, images, [map_csv] * len(images))):
            with open(os.path.join(out, os.path.splitext(os.path.basename(f))[0] + ".json"), "w",
                      encoding="utf-8") as fh:
                json.dump(d, fh, ensure_ascii=False, separators=(",", ":"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

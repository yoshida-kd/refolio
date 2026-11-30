"""Where to split a two-page spread.

The usual rule "split at the darkest column" fails when the binding shadow is wide: text printed close to the spine
runs into the shadow, and the darkest column can sit on top of the first characters of the right page
(test book 2009, pages 176 and 184: the split cut 2-3 characters off every position title).

Here the split is the middle of the text-free band nearest the fold, found on the shadow-flattened image so that
text inside the shadow counts as text. Long vertical lines (the fold crease, column rules) are not text.
"""
from dataclasses import dataclass, asdict

import cv2
import numpy as np

from .illum import flatten, shadow_profile

SCALE = 4          # work on a 1/4 image (600 dpi -> 150 dpi): enough to see glyphs, 16x faster


@dataclass
class Split:
    x: int                 # split column in the full-resolution spread
    fold: int              # darkest column of the paper background (the spine)
    band: tuple            # (x0, x1) text-free band the split was taken from, full resolution; None if none was found
    method: str            # "band" | "fold"
    shadow_width: int      # columns around the fold darker than 85% of the page's paper brightness

    def to_dict(self):
        return asdict(self)


def _text_columns(small, rows=(.1, .9)):
    """Per column: number of rows with text ink, after removing long vertical lines."""
    h, w = small.shape
    f = flatten(small)
    m = (f < 150).astype(np.uint8)
    tall = cv2.morphologyEx(m, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(15, h // 8))))
    m = m & (1 - tall)
    m = m[int(rows[0] * h):int(rows[1] * h)]
    return m.sum(axis=0), m.shape[0]


def find_split(gray, window=(.40, .60), min_band=6, tol=.004, wide=.04):
    """gray: the whole spread (uint8). Returns a Split.
    window: where the spine may be, as a fraction of the width. min_band: narrowest usable gap (1/4-scale columns,
    6 = 24 px at 600 dpi). tol: share of rows allowed to have ink in a "blank" column (specks, show-through).
    wide: a band wider than this share of the width is split at the fold (kept inside the band), not in its middle."""
    H, W = gray.shape
    small = cv2.resize(gray, (W // SCALE, H // SCALE), interpolation=cv2.INTER_AREA)
    w = small.shape[1]
    lo, hi = int(window[0] * w), int(window[1] * w)
    prof = np.convolve(shadow_profile(small), np.ones(5) / 5, mode="same")
    fold = lo + int(np.argmin(prof[lo:hi]))
    paper = np.percentile(prof, 90)
    dark = prof < .85 * paper
    sw = 0
    if dark[fold]:
        a = fold
        while a > 0 and dark[a - 1]:
            a -= 1
        b = fold
        while b + 1 < w and dark[b + 1]:
            b += 1
        sw = (b - a + 1) * SCALE
    cols, n = _text_columns(small)
    blank = cols <= max(1, tol * n)
    bands, x = [], lo
    while x < hi:
        if blank[x]:
            e = x
            while e + 1 < w and blank[e + 1]:
                e += 1
            s = x
            while s > 0 and blank[s - 1]:
                s -= 1
            if e - s + 1 >= min_band:
                bands.append((s, e))
            x = e + 1
        else:
            x += 1
    if not bands:
        return Split(fold * SCALE, fold * SCALE, None, "fold", sw)
    # the band that holds the fold; otherwise the nearest one (the gap between the two pages is the widest gap
    # near the spine; a gap between columns farther away loses on distance)
    def cost(b):
        s, e = b
        d = 0 if s <= fold <= e else min(abs(fold - s), abs(fold - e))
        return d - .25 * (e - s)
    s, e = min(bands, key=cost)
    x = (s + e) // 2
    if e - s > wide * w:
        # a wide band is mostly a blank part of one page (test book 2009 246-247, 2026-11-28: the middle of a band of
        # 1,300 px fell 500 px short of the fold, and the left page's blank went onto the right page): the fold,
        # kept inside the band
        x = int(np.clip(fold, s + min_band // 2, e - min_band // 2))
    return Split(x * SCALE, fold * SCALE, (s * SCALE, e * SCALE), "band", sw)


def consistent(splits, widths, tol=.012):
    """Book-level check (the idea of fixing margins per book, not per page): the split as a share of the spread
    width should change slowly through a book. Returns the indices whose split is off the running median by more
    than tol (as a share of the width) - candidates to look at, not to move automatically."""
    r = np.array([s / w for s, w in zip(splits, widths)], float)
    out = []
    for i in range(len(r)):
        nb = np.r_[r[max(0, i - 5):i], r[i + 1:i + 6]]
        if len(nb) >= 3 and abs(r[i] - np.median(nb)) > tol:
            out.append(i)
    return out


def crossing(gray, x, scale=4):
    """How many glyphs a split at column x would cut: glyph-sized components of the flattened spread that lie on
    both sides of x (at least a quarter of their width on each side), per text row near x. Unlike measuring ink at
    a page edge, shadow grain does not count (it rarely forms a glyph-sized blob straddling one column), and it
    needs no page: it judges any proposed split on the spread itself."""
    from .metrics import char_height
    H, W = gray.shape
    small = cv2.resize(gray, (W // scale, H // scale), interpolation=cv2.INTER_AREA)
    m = flatten(small) < 150
    ch = char_height(m) or 8
    xs = x / scale
    n, _, st, _ = cv2.connectedComponentsWithStats(m.astype(np.uint8), connectivity=8)
    cut = 0
    for i in range(1, n):
        a, y, w, h, area = st[i]
        if not (.5 * ch <= h <= 2 * ch and .4 * ch <= w <= 3 * ch and area >= .1 * w * h):
            continue
        left, right = xs - a, a + w - xs
        if left >= .25 * w and right >= .25 * w:
            cut += 1
    band = m[:, max(0, int(xs - 3 * ch)):int(xs + 3 * ch)]
    rows = max(1, int(band.any(axis=1).sum() / ch))     # text rows near the split
    return cut / rows

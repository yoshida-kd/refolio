"""Deskew and the record of every geometric step, so that coordinates can be carried between the original scan
and the processed page (marks and boxes already stored against an older image must follow the new one)."""
import json
import os

import cv2
import numpy as np

from .illum import flatten


def vertical_lean(gray, limit=2.0, scale=2, min_len=.25, detail=False):
    """How far the page's upright printed rules lean once the text lines are level: dx/dy (x' = x + lean·y along a
    rule), or None if there is none. A scan can be sheared, not only turned: in METI 2009, 2013 and 2019 (and 1971)
    the column rules leaned 0.15 to 0.5 degrees against the lines of print, the same way on 94-100% of the pages,
    while the horizontal rules lay with the lines (0.06); turning the page by the rules tilted the lines instead.
    A rule: a straight upright line at least min_len of the page height, thin (within `limit` degrees, its stroke at
    most 3 px or .4% of the width at 1/scale, its middle within 1.5 px of a straight line: a shadow at the scan's
    edge is wider, 2019 134_L 16 px), not in the outer 8% on either side (the edges of the scan and of the other
    pages). Each rule's lean is a straight-line fit through its middle, row by row; the result is the median,
    weighted by length. detail: also return [(lean, length, box)]."""
    H, W = gray.shape
    small = cv2.resize(gray, (W // scale, H // scale), interpolation=cv2.INTER_AREA)
    m = (flatten(small) < 150).astype(np.uint8)
    h, w = m.shape
    k = max(3, round(h * .03))
    n, lab, st, _ = cv2.connectedComponentsWithStats(cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((k, 1), np.uint8)),
                                                     connectivity=8)
    found = []
    for i in range(1, n):
        x, y, bw, bh, _ = st[i]
        if bh < min_len * h or bw > bh * np.tan(np.radians(limit)) + 6 or not .08 * w < x + bw / 2 < .92 * w:
            continue
        ys, xs = np.nonzero(lab[y:y + bh, x:x + bw] == i)
        idx, width = np.unique(ys, return_counts=True)
        mid = np.bincount(ys, xs)[idx] / width
        slope, c0 = np.polyfit(idx, mid, 1)
        if np.median(width) > max(3, .004 * w) or np.sqrt(np.mean((mid - slope * idx - c0) ** 2)) > 1.5:
            continue
        found.append((float(slope), int(bh), tuple(int(v * scale) for v in (x, y, x + bw, y + bh))))
    found.sort()
    best = None
    if found:
        lean, wt = np.array([f[:2] for f in found]).T
        best = float(lean[np.searchsorted(np.cumsum(wt), wt.sum() / 2)])
    return (best, found) if detail else best


def estimate_skew(gray, limit=2.0, scale=4):
    """Text-line skew in degrees (positive = rotate counter-clockwise to fix): the angle that makes the row
    profile of the ink the most peaked. Coarse 0.1 deg search, then 0.02 deg around the best."""
    H, W = gray.shape
    small = cv2.resize(gray, (W // scale, H // scale), interpolation=cv2.INTER_AREA)
    m = (flatten(small) < 150).astype(np.float32)
    h, w = m.shape
    c = (w / 2, h / 2)

    def score(a):
        r = cv2.warpAffine(m, cv2.getRotationMatrix2D(c, a, 1), (w, h), flags=cv2.INTER_NEAREST)
        p = r.sum(axis=1)
        return float(np.sum(np.diff(p) ** 2))

    best = max(np.arange(-limit, limit + 1e-9, .1), key=score)
    return float(max(np.arange(best - .1, best + .1 + 1e-9, .02), key=score))


def straighten_matrix(w, h, angle, shear=0.0):
    """2x3: turn by angle degrees about the centre (as rotate), then x' = x + shear·(y - h/2) (uprights upright)."""
    R = np.vstack([cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1), [0, 0, 1]])
    S = np.float64([[1, shear, -shear * h / 2], [0, 1, 0], [0, 0, 1]])
    return (S @ R)[:2]


def straighten(img, angle, shear=0.0, border=255):
    """img (grey or colour) turned and sheared by straighten_matrix, same size. Returns (image, M)."""
    h, w = img.shape[:2]
    M = straighten_matrix(w, h, angle, shear)
    bv = border if img.ndim == 2 else (border,) * 3
    return cv2.warpAffine(img, M, (w, h), flags=cv2.INTER_CUBIC, borderValue=bv), M


def rotate(gray, angle, border=255):
    h, w = gray.shape
    M = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1)
    return cv2.warpAffine(gray, M, (w, h), flags=cv2.INTER_CUBIC, borderValue=border), M


class Record:
    """A chain of steps from the source spread to one output page. Each step maps points forward (source ->
    output) and backward. Steps: crop (x0, y0), affine (2x3), warp (dense maps saved next to the record);
    other steps (flatten) change no coordinates."""

    def __init__(self, source="", side=""):
        self.source, self.side, self.steps = source, side, []
        self._maps = {}

    def crop(self, x0, y0, x1, y1):
        self.steps.append(dict(op="crop", box=[int(x0), int(y0), int(x1), int(y1)]))

    def affine(self, M):
        self.steps.append(dict(op="affine", M=np.asarray(M, float).tolist()))

    def warp(self, map_x, map_y, key):
        """map_x/map_y: for every STEP-th output pixel, the input pixel it was taken from (cv2.remap convention)."""
        self._maps[key] = (map_x.astype(np.float32), map_y.astype(np.float32))
        self.steps.append(dict(op="warp", key=key, shape=list(map_x.shape)))

    # -- points
    def forward(self, pts):
        p = np.asarray(pts, float).reshape(-1, 2).copy()
        for s in self.steps:
            if s["op"] == "crop":
                p -= s["box"][:2]
            elif s["op"] == "affine":
                M = np.array(s["M"])
                p = p @ M[:, :2].T + M[:, 2]
            elif s["op"] == "warp":
                p = _invert_map(self._maps[s["key"]], p)
        return p

    def backward(self, pts):
        p = np.asarray(pts, float).reshape(-1, 2).copy()
        for s in reversed(self.steps):
            if s["op"] == "crop":
                p += s["box"][:2]
            elif s["op"] == "affine":
                M = np.vstack([np.array(s["M"]), [0, 0, 1]])
                Mi = np.linalg.inv(M)[:2]
                p = p @ Mi[:, :2].T + Mi[:, 2]
            elif s["op"] == "warp":
                p = _sample_map(self._maps[s["key"]], p)
        return p

    # -- files
    def save(self, path):
        d = dict(source=self.source, side=self.side, steps=self.steps)
        if self._maps:
            npz = path.rsplit(".", 1)[0] + ".npz"
            np.savez_compressed(npz, **{f"{k}_x": v[0] for k, v in self._maps.items()},
                                **{f"{k}_y": v[1] for k, v in self._maps.items()})
            d["maps"] = os.path.basename(npz)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(d, fh, ensure_ascii=False, indent=1)

    @classmethod
    def load(cls, path):
        with open(path, encoding="utf-8") as fh:
            d = json.load(fh)
        r = cls(d["source"], d["side"])
        r.steps = d["steps"]
        if "maps" in d:
            z = np.load(os.path.join(os.path.dirname(path), d["maps"]))
            for s in r.steps:
                if s["op"] == "warp":
                    r._maps[s["key"]] = (z[f"{s['key']}_x"], z[f"{s['key']}_y"])
        return r


def _sample_map(maps, p):
    """Output point -> input point by bilinear lookup in the (possibly coarse) remap tables; outside them, the edge
    cell carried on linearly (clamped, the inversion of a point near the page's edge ran off: METI 2009 50_R, the
    grid's column at x = 0 drifted by hundreds of pixels)."""
    mx, my = maps
    gh, gw = mx.shape
    p = np.asarray(p, float).reshape(-1, 2)
    gx, gy = p[:, 0] / STEP, p[:, 1] / STEP
    x0, y0 = np.clip(np.floor(gx), 0, gw - 2).astype(int), np.clip(np.floor(gy), 0, gh - 2).astype(int)
    fx, fy = gx - x0, gy - y0

    def bil(a):
        return (a[y0, x0] * (1 - fx) * (1 - fy) + a[y0, x0 + 1] * fx * (1 - fy)
                + a[y0 + 1, x0] * (1 - fx) * fy + a[y0 + 1, x0 + 1] * fx * fy)
    return np.c_[bil(mx), bil(my)]


STEP = 8           # warp tables are stored every STEP output pixels (full tables of a 600 dpi page are 150 MB)


def _invert_map(maps, p, iters=30):
    """Input point -> output point: fixed-point iteration on the backward map (the warps here are smooth and
    close to identity, so this converges in a few steps)."""
    q = p.copy()
    for _ in range(iters):
        d = _sample_map(maps, q) - p
        q -= d
        if np.abs(d).max() < .05:
            break
    return q

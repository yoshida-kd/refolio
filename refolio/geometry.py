"""Deskew and the record of every geometric step, so that coordinates can be carried between the original scan
and the processed page (marks and boxes already stored against an older image must follow the new one)."""
import json

import cv2
import numpy as np

from .illum import flatten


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
            d["maps"] = npz.rsplit("/", 1)[-1]
        json.dump(d, open(path, "w"), ensure_ascii=False, indent=1)

    @classmethod
    def load(cls, path):
        d = json.load(open(path))
        r = cls(d["source"], d["side"])
        r.steps = d["steps"]
        if "maps" in d:
            z = np.load(path.rsplit("/", 1)[0] + "/" + d["maps"] if "/" in path else d["maps"])
            for s in r.steps:
                if s["op"] == "warp":
                    r._maps[s["key"]] = (z[f"{s['key']}_x"], z[f"{s['key']}_y"])
        return r


def _sample_map(maps, p):
    """Output point -> input point by bilinear lookup in the (possibly coarse) remap tables."""
    mx, my = maps
    gh, gw = mx.shape
    out = np.empty_like(p)
    for i, (x, y) in enumerate(p):
        gx, gy = np.clip(x / STEP, 0, gw - 1.001), np.clip(y / STEP, 0, gh - 1.001)
        x0, y0 = int(gx), int(gy)
        fx, fy = gx - x0, gy - y0
        def bil(a):
            return (a[y0, x0] * (1 - fx) * (1 - fy) + a[y0, x0 + 1] * fx * (1 - fy)
                    + a[y0 + 1, x0] * (1 - fx) * fy + a[y0 + 1, x0 + 1] * fx * fy)
        out[i] = bil(mx), bil(my)
    return out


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

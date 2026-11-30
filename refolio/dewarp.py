"""Flatten page curl near the spine, using the text lines themselves as the measuring grid.

Two effects of a bound page that does not lie flat:
- lines bend up or down as they approach the spine  -> vertical displacement field from per-line quadratic fits;
- glyphs get narrower as the paper turns away       -> horizontal stretch from the glyph aspect ratio.
Both fields are smooth and small (a fraction of a glyph), and the image is resampled once (bicubic), so glyph
shapes are kept; `sr.glyph_guard` checks that.
"""
import cv2
import numpy as np

from .geometry import STEP
from .illum import flatten
from .metrics import char_height, text_lines


def _vertical_field(lines, ch, w, spine, gw, gh, sc):
    """dy on a (gh, gw) grid of the input (STEP spacing, full resolution): input y = output y + dy."""
    samples = [[] for _ in range(gw)]
    for L in lines:
        x, y = L[:, 0], L[:, 1]
        if x.max() - x.min() < 6 * ch:
            continue
        p = np.polyfit(x, y, 2)
        far = x.max() if spine == "left" else x.min()
        ref = np.polyval(p, far)
        a, b = x.min() - ch, x.max() + ch            # extrapolate one glyph beyond the line, not more
        for gx in range(gw):
            xs = gx * STEP / sc
            if a <= xs <= b:
                d = np.polyval(p, xs) - ref
                if abs(d) <= 1.5 * ch:
                    samples[gx].append((ref * sc, d * sc))
    dy = np.zeros((gh, gw), np.float32)
    have = [i for i in range(gw) if len(samples[i]) >= 2]
    if not have:
        return dy, 0
    ys = np.arange(gh) * STEP
    for gx in range(gw):
        src = samples[gx] if len(samples[gx]) >= 2 else samples[min(have, key=lambda i: abs(i - gx))]
        src = sorted(src)
        dy[:, gx] = np.interp(ys, [s[0] for s in src], [s[1] for s in src])
    return cv2.GaussianBlur(dy, (0, 0), 3), len(have)


def _horizontal_scale(m, ch, w, spine, sc, reach=.25, max_s=1.6):
    """Stretch factor per input column (full resolution width w*sc): 1 away from the spine; > 1 where glyphs are
    narrower than the page's typical glyph (CJK glyphs are close to square)."""
    n, _, st, cen = cv2.connectedComponentsWithStats(m.astype(np.uint8), connectivity=8)
    ok = [(cen[i][0], st[i, 2] / st[i, 3]) for i in range(1, n)
          if .7 * ch <= st[i, 3] <= 1.4 * ch and .4 * ch <= st[i, 2] <= 1.6 * ch]
    if len(ok) < 30:
        return np.ones(int(w * sc), np.float32)
    xs = np.array([o[0] for o in ok]); rs = np.array([o[1] for o in ok])
    typical = np.median(rs)
    s = np.ones(w, np.float32)
    zone = range(0, int(reach * w)) if spine == "left" else range(int((1 - reach) * w), w)
    for x in zone:
        near = rs[np.abs(xs - x) <= 1.5 * ch]
        if len(near) >= 8:
            s[x] = np.clip(typical / np.median(near), 1, max_s)
    s = cv2.GaussianBlur(s.reshape(1, -1), (0, 0), 2 * ch).ravel()
    return cv2.resize(s.reshape(1, -1), (int(w * sc), 1), interpolation=cv2.INTER_LINEAR).ravel()


def _shade_scale(small, m, ch, spine, sc, reach=.3, max_s=2.5, k=None):
    """Stretch per input column from the binding shadow, its amount from the glyphs.
    Where the paper turns away from the glass it is both darker and narrower (both by the cosine of its tilt, to a
    first approximation; the lamp also falls off, so the shadow deepens faster): u(x) = paper / brightness - 1 has
    the shape of the squeeze and is known in every column, even where no glyph can be measured (the last glyphs at
    the spine). The amount k in s = 1 + k u is fitted per page on the glyphs within `reach` of the spine
    (typical aspect / glyph aspect - 1 against u, median of the ratios)."""
    from .illum import background
    h, w = small.shape
    rows = slice(int(.12 * h), int(.88 * h))
    prof = np.median(background(small, vertical=True)[rows].astype(np.float32), axis=0)
    paper = np.percentile(prof, 90)
    u = np.clip(paper / np.maximum(prof, 1) - 1, 0, None)
    far = np.arange(w) > reach * w if spine == "left" else np.arange(w) < (1 - reach) * w
    u[far] = 0
    n, _, st, cen = cv2.connectedComponentsWithStats(m.astype(np.uint8), connectivity=8)
    ok = [(cen[i][0], st[i, 2] / st[i, 3]) for i in range(1, n)
          if .7 * ch <= st[i, 3] <= 1.4 * ch and .2 * ch <= st[i, 2] <= 1.6 * ch]
    if k is not None:
        s = np.clip(1 + k * u, 1, max_s).astype(np.float32)
        return cv2.resize(s.reshape(1, -1), (int(w * sc), 1), interpolation=cv2.INTER_LINEAR).ravel(), float(k), 0
    if len(ok) < 30:
        return np.ones(int(w * sc), np.float32), 0.0, 0
    xs = np.array([o[0] for o in ok]); rs = np.array([o[1] for o in ok])
    xi = np.clip(xs.astype(int), 0, w - 1)
    typical = np.median(rs[u[xi] == 0]) if (u[xi] == 0).sum() >= 20 else np.median(rs)
    sel = u[xi] > .2
    if sel.sum() < 8:
        return np.ones(int(w * sc), np.float32), 0.0, int(sel.sum())
    k = float(np.clip(np.median((typical / rs[sel] - 1) / u[xi][sel]), 0, 1))
    s = np.clip(1 + k * u, 1, max_s).astype(np.float32)
    return cv2.resize(s.reshape(1, -1), (int(w * sc), 1), interpolation=cv2.INTER_LINEAR).ravel(), k, int(sel.sum())


FIT_MIN = 20     # glyphs in the shadow (u > .2) that make the shadow fit trustworthy enough to go below k_min


def dewarp(gray, spine, scale=2, stretch=True, method="glyphs", k=None, k_min=0.0, vertical=True):
    """gray: one page. spine: "left" (right-hand page) or "right". vertical=False: glyphs widened only, lines not
    moved (info still reports the bend it measured, dy_measured). Returns (out, map_x, map_y, info);
    map_x/map_y are the backward tables on the STEP grid of the output (geometry.Record.warp)."""
    H, W = gray.shape
    small = cv2.resize(gray, (W // scale, H // scale), interpolation=cv2.INTER_AREA)
    m = flatten(small) < 150
    ch = char_height(m)
    info = dict(char_px=ch * scale, lines=0, stretch_max=1.0, dy_max=0.0)
    if not ch:
        return gray.copy(), None, None, info
    lines = text_lines(m, ch)
    gw, gh = -(-W // STEP) + 1, -(-H // STEP) + 1
    dy, nl = _vertical_field(lines, ch, W, spine, gw, gh, scale)
    info["lines"] = nl
    info["dy_measured"] = float(np.abs(dy).max())
    if not vertical:
        dy[:] = 0
    if not stretch:
        s = np.ones(W, np.float32)
    elif method == "shade":
        s, info["k"], _ = _shade_scale(small, m, ch, spine, scale, k=k)
    elif method == "both":
        # the larger of the two per column: the shadow reaches the last glyphs at the spine, the glyphs catch a page
        # whose shadow fit fails; k_min: the least amount on the shadow, only where too few glyphs in the shadow were
        # measured to fit it (FIT_MIN). Where enough were and they are not squeezed, the deep shadow is lighting, not
        # a turned page: forcing k_min stretched them up to 1.7x and smeared them (2009 last spread, 0.1.1b1 trial
        # 2026-11-30: fit 0.07 on 20+ glyphs, k_min 0.5)
        s1 = _horizontal_scale(m, ch, small.shape[1], spine, scale)
        s2, kf, nfit = _shade_scale(small, m, ch, spine, scale, k=k)
        info["k_fit"], info["k_glyphs"] = kf, nfit
        if k is None and kf < k_min and nfit < FIT_MIN:
            s2, kf, _ = _shade_scale(small, m, ch, spine, scale, k=k_min)
        info["k"] = kf
        n = min(len(s1), len(s2))
        s = np.maximum(s1[:n], s2[:n])
    else:
        s = _horizontal_scale(m, ch, small.shape[1], spine, scale)
    s = s[:W] if len(s) >= W else np.pad(s, (0, W - len(s)), constant_values=1)
    X = np.concatenate([[0], np.cumsum(s)])                     # output x of each input column edge
    Wout = int(round(X[-1]))
    info.update(stretch_max=float(s.max()), dy_max=float(np.abs(dy).max()), width_in=W, width_out=Wout)
    # backward tables on the output grid
    gwo = -(-Wout // STEP) + 1
    xo = np.arange(gwo) * STEP
    xin = np.interp(xo, X, np.arange(W + 1)).astype(np.float32)
    yo = np.arange(gh) * STEP
    mx = np.tile(xin, (gh, 1))
    dy_at = np.stack([np.interp(xin, np.arange(gw) * STEP, dy[r]) for r in range(gh)]).astype(np.float32)
    my = (yo[:, None] + dy_at).astype(np.float32)
    # the grid spans (g-1)*STEP pixels end to end (>= the image), so resize to that span and cut
    fx = cv2.resize(mx, ((gwo - 1) * STEP + 1, (gh - 1) * STEP + 1), interpolation=cv2.INTER_LINEAR)[:H, :Wout]
    fy = cv2.resize(my, ((gwo - 1) * STEP + 1, (gh - 1) * STEP + 1), interpolation=cv2.INTER_LINEAR)[:H, :Wout]
    out = cv2.remap(gray, fx, fy, cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT, borderValue=255)
    return out, mx, my, info


def apply(img, mx, my, size, s=1.0):
    """Apply the backward tables of dewarp() (made on an image of the analysed size) to img, which is that image
    scaled by s (> 1 after super-resolution). size: (width, height) of dewarp's output at the analysed size.
    Grey or colour."""
    Wout, H = size
    gh, gw = mx.shape
    span = (round((gw - 1) * STEP * s) + 1, round((gh - 1) * STEP * s) + 1)
    w, h = round(Wout * s), round(H * s)
    fx = cv2.resize(mx * s, span, interpolation=cv2.INTER_LINEAR)[:h, :w]
    fy = cv2.resize(my * s, span, interpolation=cv2.INTER_LINEAR)[:h, :w]
    border = 255 if img.ndim == 2 else (255, 255, 255)
    return cv2.remap(img, fx, fy, cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT, borderValue=border)

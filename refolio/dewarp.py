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
from .metrics import char_height, column_index, components, text_lines


FIT_RMS = .1     # _vertical_field: a line off its quadratic by more than this (glyph heights, rms) is two rows
FLAT_FROM = .5   # _vertical_field: lines that end farther than this share of the width from the spine are straight
BULGE = .25      # _line_samples: a line of 3-4 glyphs whose quadratic turns back this far (glyph heights) is straight
AGREE = .3       # _agreeing: a line this far (glyph heights) off the lines above and below it is a wrong fit
NEARBY = 4, 8    # _nearby: how far up or down (glyph heights) a line's bend counts
FAINT = 1.3      # faint: pixels under 175 over pixels under 150 (flattened) from which a page is faintly printed
GLYPH_W = 1.15   # _whole_glyphs: the width of one glyph, pieces and all (glyph heights)
SHORT_NEAR = .25  # _vertical_field: lines that end within this share of the width of the spine may be short


def _whole_glyphs(L, ch):
    """The pieces of one glyph joined: neighbours that fit together in GLYPH_W glyph heights become one (its middle,
    its lowest bottom)."""
    L = L[np.argsort(L[:, 0], kind="stable")]
    out = []
    for x, y, w, h in L[:, :4]:
        a, b = x - w / 2, x + w / 2
        if out and max(b, out[-1][1]) - out[-1][0] <= GLYPH_W * ch:
            q = out[-1]
            q[1], q[2], q[3] = max(b, q[1]), max(y, q[2]), max(h, q[3])
        else:
            out.append([a, b, y, h])
    return np.array([[(a + b) / 2, y, b - a, h] for a, b, y, h in out]).reshape(-1, 4)


def _line_samples(L, ch, w, spine, gw, sc, samples, window=None, pieces=False):
    """Add one text line's samples (ref y, dy) to `samples` per grid column; window: (lo, hi) in small-image x, the
    only columns it may give samples to. See _vertical_field."""
    L = L[L[:, 3] >= .8 * ch]
    if pieces:
        L = _whole_glyphs(L, ch)
    if len(L) < 3:
        return
    x, y = L[:, 0], L[:, 1]
    # 6 glyphs wide and 4 tall glyphs, or near the spine (a quarter of the width) 3 wide and 3 glyphs: a name
    # of 3 or 4 glyphs at the spine was left out, and its last glyph stayed low or high where the curl is
    # (METI 2010 238_L 八板直人, a Gemini review). Lines off straight by more than .15 glyph at the spine end,
    # 2009 / 2010 / 2019: 507 / 559 / 296 -> 289 / 306 / 185 (work/droop)
    near = ((w / sc - x.max()) if spine == "right" else x.min()) <= SHORT_NEAR * w / sc
    if x.max() - x.min() < (3 if near else 6) * ch or (len(L) < 4 and not near):
        return
    p = np.polyfit(x, y, 2)
    # with 3 or 4 glyphs a quadratic passes through them all and may bulge between them: a short line at the spine of
    # a paragraph mostly of kana (only its kanji are tall) turned 0.9 glyph between its points, and the lines below
    # it, straight in the scan, came out bent up toward the spine (METI 2009 40_L 所掌事務, 2026-12-08). A curl
    # rises or falls toward the spine without turning back: such a fit, its vertex inside the line and off the chord
    # by more than BULGE glyph there, is taken as a straight line. (All lines under 5 glyphs straight: more lines
    # off at the spine end on 2009 / 2010 / 2019, the short names there need their curve.)
    if len(L) < 5 and p[0]:
        xv = -p[1] / (2 * p[0])
        if x.min() < xv < x.max():
            chord = np.interp(xv, [x.min(), x.max()], np.polyval(p, [x.min(), x.max()]))
            if abs(np.polyval(p, xv) - chord) > BULGE * ch:
                p = np.r_[0.0, np.polyfit(x, y, 1)]
    # a "line" that steps from one row to the next (text_lines joins a two-row title to the name beside it, each
    # step under .35 glyph) is not a bent line: off its curve by more than FIT_RMS glyph, it is left out; and a
    # line whose spine end is more than half the page away from the spine has no curl in it, whatever its fit
    # says: it holds the field at 0 there. Both made the outer column of names tear, the first glyph of each
    # name moved by another amount than the rest (METI 2022 54_L, 2015 126_L / 204_R, 2011 12_R; 2026-12-03)
    if np.sqrt(((y - np.polyval(p, x)) ** 2).mean()) > FIT_RMS * ch:
        return
    flat = ((w / sc - x.max()) if spine == "right" else x.min()) > FLAT_FROM * w / sc
    far = x.max() if spine == "left" else x.min()
    ref = np.polyval(p, far)
    a, b = x.min() - ch, x.max() + ch            # extrapolate one glyph beyond the line, not more
    if window is not None:
        a, b = max(a, window[0]), min(b, window[1])
    for gx in range(gw):
        xs = gx * STEP / sc
        if a <= xs <= b:
            d = 0.0 if flat else np.polyval(p, xs) - ref
            if abs(d) <= 1.5 * ch:
                samples[gx].append((ref * sc, d * sc))


def _agreeing(samples, most):
    """samples without the lines that bend otherwise than those around them: in some column off the median of the
    nearest samples (up to two above, two below, at least 3) by more than `most` pixels. The curl changes slowly down
    the page; such a line is two rows joined, or a short one of broken glyphs. It is out in all its columns: out in
    some only, it would leave a step where it ends. On faint pages only, whose lines are joined over wide gaps (METI
    2022 126_L: one line at -.8 glyph between lines at +.6 and +.45, the last glyph of 内藤康弘 torn off)."""
    out = set()
    for src in samples:
        src = sorted(src)
        for i, (ref, d) in enumerate(src):
            by = [q[1] for q in src[max(0, i - 2):i] + src[i + 1:i + 3]]
            if len(by) >= 3 and abs(d - np.median(by)) > most:
                out.add(ref)                         # a line has the same ref in every column
    return [[q for q in src if q[0] not in out] for src in samples]


def _parted(thin, m, ch):
    """The mask with the lighter strokes (thin), but what is too big in it to be a glyph as in the mask for normal print
    (m). In the binding shadow the paper's grain passes 175 too and joins the glyphs into one patch: the first glyphs of
    the rows were not measured, the field ended before them, and they came out sheared (METI 2008 126_R, 2011 64_R)."""
    _, lab, st, _ = cv2.connectedComponentsWithStats(thin.astype(np.uint8))
    big = (st[:, 3] > 1.6 * ch) | (st[:, 2] > 2 * ch)       # text_lines takes nothing bigger
    big[0] = False
    return np.where(big[lab], m, thin)


def _nearby(dy, samples, ys, ch, spine):
    """The field with the bend of far lines taken out: column after column toward the spine, a place whose nearest
    sample in the column is more than NEARBY[0] glyph heights up or down takes the value of the column before it, wholly
    from NEARBY[1] on. Few lines reach the last columns of a faint page; the bend of one at the foot of the page was
    given to all, and the last glyphs of straight rows were lifted off them (METI 2008 178_L, 88_L)."""
    gw = dy.shape[1]
    order = range(gw) if spine == "right" else range(gw - 1, -1, -1)
    out, last = dy.copy(), None
    for gx in order:
        if last is not None:
            ref = np.array([q[0] for q in samples[gx]])
            far = np.abs(ys[:, None] - ref).min(1) / ch if len(ref) else np.full(len(ys), np.inf)
            t = np.clip((far - NEARBY[0]) / (NEARBY[1] - NEARBY[0]), 0, 1)
            out[:, gx] = (1 - t) * dy[:, gx] + t * out[:, last]
        if last is not None or len(samples[gx]) >= 2:
            last = gx
    return out


def _vertical_field(lines, ch, w, spine, gw, gh, sc, pieces=False):
    """dy on a (gh, gw) grid of the input (STEP spacing, full resolution): input y = output y + dy.
    A quadratic per text line through the bottoms of its glyphs at least .8 high: with the small ones (the furigana
    under a name, small kana, commas) a line's curve followed their lower bottoms, neighbouring lines got different
    bends, and straight lines between them came out wavy (METI 2019 92_L 企画係長, 54_R; 2026-12-02). Without them,
    on 2009 / 2019 (306 / 268 pages): lines off straight by more than .2 glyph within 4 glyphs of the spine
    30% / 18% before the dewarp, 11% / 10% with every glyph, 9% / 8% with the tall ones (work/bend/measure.py)."""
    samples = [[] for _ in range(gw)]
    for L in lines:
        added = L.shape[1] > 4 and L[:, 4].any()
        if added:
            # a line that has its spine-most glyph only because it was joined to its furigana (_spine_ruby): the
            # line as it was (without it) still holds the field everywhere, and the fit with it only at its spine
            # end, from 3 glyphs before that glyph. Over the whole line it moved other rows' furigana a little
            # (METI 2010 46_L たかぎ ゆう; 2026-12-05)
            g = L[L[:, 4] == 1][0]
            cut = g[0] - 3 * ch if spine == "right" else g[0] + 3 * ch
            end, rest = ((cut, np.inf), (-np.inf, cut)) if spine == "right" else ((-np.inf, cut), (cut, np.inf))
            if (L[:, 4] == 0).sum() >= 4:                # text_lines kept it before only with 4 glyphs
                _line_samples(L[L[:, 4] == 0, :4], ch, w, spine, gw, sc, samples, rest, pieces)
            _line_samples(L[:, :4], ch, w, spine, gw, sc, samples, end, pieces)
        else:
            _line_samples(L[:, :4], ch, w, spine, gw, sc, samples, pieces=pieces)
    if pieces:
        samples = _agreeing(samples, AGREE * ch * sc)
    dy = np.zeros((gh, gw), np.float32)
    have = [i for i in range(gw) if len(samples[i]) >= 2]
    if not have:
        return dy, 0
    ys = np.arange(gh) * STEP
    for gx in range(gw):
        src = samples[gx] if len(samples[gx]) >= 2 else samples[min(have, key=lambda i: abs(i - gx))]
        src = sorted(src)
        dy[:, gx] = np.interp(ys, [s[0] for s in src], [s[1] for s in src])
    if pieces:
        dy = _nearby(dy, samples, ys, ch * sc, spine)
    # smoothed 3 cells both ways. Hardly across (1; 0.2.4 and 0.2.5) kept the curl's last step at the spine a little
    # better, but where the next column of the grid has other lines the field steps too, and glyphs in the middle of
    # a row were torn. Rows with a step over .3 glyph, 3 -> 1: METI 2009 1 -> 12, 2010 0 -> 8, 2013 0 -> 14, 2019 0 -> 3
    # (work/droop/gate/tear.py, 2026-12-24)
    return cv2.GaussianBlur(dy, (0, 0), 3), len(have)


def _horizontal_scale(m, ch, w, spine, sc, reach=.25, max_s=1.6, cc=None):
    """Stretch factor per input column (full resolution width w*sc): 1 away from the spine; > 1 where glyphs are
    narrower than the page's typical glyph (CJK glyphs are close to square)."""
    n, st, cen = cc or components(m)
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


def _shade_scale(small, m, ch, spine, sc, reach=.3, max_s=2.5, k=None, cc=None):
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
    n, st, cen = cc or components(m)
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


def faint(flat):
    """Whether a page (flattened) is printed so faintly that its strokes break up in the mask for normal print. METI, 5th
    to 95th percentile of the pages: 1.15-1.28 in 1971, 2009, 2010, 2013, 2019; 1.30-2.34 in 1995, 2022, 2023."""
    h, w = flat.shape
    a = flat[int(.1 * h):int(.9 * h), int(.15 * w):int(.85 * w)]
    return (a < 175).sum() > FAINT * max(1, (a < 150).sum())


FIT_MIN = 20     # glyphs in the shadow (u > .2) that make the shadow fit trustworthy enough to go below k_min


def dewarp(gray, spine, scale=2, stretch=True, method="glyphs", k=None, k_min=0.0, vertical=True, render=True):
    """gray: one page. spine: "left" (right-hand page) or "right". vertical=False: glyphs widened only, lines not
    moved (info still reports the bend it measured, dy_measured). Returns (out, map_x, map_y, info);
    map_x/map_y are the backward tables on the STEP grid of the output (geometry.Record.warp).
    render=False: out is None (the tables only: apply(gray, map_x, map_y, (info["width_out"], H)) gives it)."""
    H, W = gray.shape
    small = cv2.resize(gray, (W // scale, H // scale), interpolation=cv2.INTER_AREA)
    flat = flatten(small)
    m = flat < 150
    cc = components(m)                                  # one labelling of m for every measure below
    ch = char_height(m, cc)
    info = dict(char_px=ch * scale, lines=0, stretch_max=1.0, dy_max=0.0, faint=False)
    if not ch:
        return gray.copy(), None, None, info
    near = SHORT_NEAR * small.shape[1]
    light = info["faint"] = faint(flat)
    if light:
        # thin strokes fall apart at 150: the lines are looked for with the lighter ones, and across wider gaps (the
        # glyphs of a name set wide lose their outer pieces). On normal print the same joins neighbours and is worse
        # No line across a column's rule: over the wide gap a name joined the title in the next column, a
        # little higher or lower, and both got a bend (METI 2023 8_L, 2022 138_L)
        thin = flat < 175
        columns = column_index(thin, ch)
        lines = text_lines(_parted(thin, m, ch), ch, spine=spine, near=near, gap=3.6, columns=columns)
    else:
        lines = text_lines(m, ch, spine=spine, near=near, cc=cc)
    gw, gh = -(-W // STEP) + 1, -(-H // STEP) + 1
    dy, nl = _vertical_field(lines, ch, W, spine, gw, gh, scale, pieces=light)
    info["lines"] = nl
    info["dy_measured"] = float(np.abs(dy).max())
    if not vertical:
        dy[:] = 0
    if not stretch:
        s = np.ones(W, np.float32)
    elif method == "shade":
        s, info["k"], _ = _shade_scale(small, m, ch, spine, scale, k=k, cc=cc)
    elif method == "both":
        # the larger of the two per column: the shadow reaches the last glyphs at the spine, the glyphs catch a page
        # whose shadow fit fails; k_min: the least amount on the shadow, only where too few glyphs in the shadow were
        # measured to fit it (FIT_MIN). Where enough were and they are not squeezed, the deep shadow is lighting, not
        # a turned page: forcing k_min stretched them up to 1.7x and smeared them (2009 last spread, 0.1.1b1 trial
        # 2026-11-30: fit 0.07 on 20+ glyphs, k_min 0.5)
        s1 = _horizontal_scale(m, ch, small.shape[1], spine, scale, cc=cc)
        s2, kf, nfit = _shade_scale(small, m, ch, spine, scale, k=k, cc=cc)
        info["k_fit"], info["k_glyphs"] = kf, nfit
        if k is None and kf < k_min and nfit < FIT_MIN:
            s2, kf, _ = _shade_scale(small, m, ch, spine, scale, k=k_min, cc=cc)
        info["k"] = kf
        n = min(len(s1), len(s2))
        s = np.maximum(s1[:n], s2[:n])
    else:
        s = _horizontal_scale(m, ch, small.shape[1], spine, scale, cc=cc)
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
    if not render:
        return None, mx, my, info
    fx = cv2.resize(mx, ((gwo - 1) * STEP + 1, (gh - 1) * STEP + 1), interpolation=cv2.INTER_LINEAR)[:H, :Wout]
    fy = cv2.resize(my, ((gwo - 1) * STEP + 1, (gh - 1) * STEP + 1), interpolation=cv2.INTER_LINEAR)[:H, :Wout]
    out = cv2.remap(gray, fx, fy, cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT, borderValue=255)
    return out, mx, my, info


def level(my):
    """The map_y of dewarp(..., vertical=False) from that of the same page measured with vertical=True: the field
    zeroed, each row at its own y (the horizontal stretch, map_x, is the same either way)."""
    gh, gw = my.shape
    return np.repeat((np.arange(gh) * STEP).astype(np.float32)[:, None], gw, axis=1)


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

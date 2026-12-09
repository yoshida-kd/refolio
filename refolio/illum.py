"""Illumination: estimate the paper background and divide it out (binding shadow, uneven scanner light).

No generative model: every output pixel is the input pixel times a smooth gain, so glyph shapes cannot change.
"""
import cv2
import numpy as np


# per-pixel steps run over strips of this many rows, so that a chain of them stays in the CPU's cache: on whole pages
# (a 600 dpi half spread is 17 M pixels, 70 MB a float array) every numpy step went to memory and back, and with one
# process per core the memory, not the cores, set the pace (12-08, METI 2009 layout: 8.2 s a page alone, 21.9 s
# beside 12 processes streaming memory; _tone's own time 0.17 -> 2.2 s). The arithmetic is the same, pixel for pixel.
STRIP = 64


def _strips(n):
    for y in range(0, n, STRIP):
        yield slice(y, min(n, y + STRIP))


def background(gray, char_px=None, vertical=False):
    """Paper brightness at every pixel. A grey closing (local max) removes the ink, a blur removes the paper grain.
    char_px: typical glyph size in pixels; the kernel must be wider than a stroke cluster (default: 1/60 of the height).
    vertical: take the max along the column (3 glyphs tall, so it reaches the gap between lines) and only a short way
    across (a quarter glyph, enough to bridge a column rule). A square max reaches across the steep side of a binding
    shadow and reads the shadow too bright (test book 2009 172_R: estimate 148 where the paper is 121), so the shadow stays."""
    h = gray.shape[0]
    k = int(char_px * 1.5) if char_px else max(15, h // 60)
    k += 1 - k % 2
    if vertical:
        kv, kh = 2 * k + 1, max(3, k // 6) | 1
        bg = cv2.morphologyEx(gray, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (1, kv)))
        bg = cv2.morphologyEx(bg, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (kh, 1)))
        return cv2.GaussianBlur(bg, (0, 0), sigmaX=kh / 2, sigmaY=k / 2)
    bg = cv2.morphologyEx(gray, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (k, k)))
    return cv2.GaussianBlur(bg, (0, 0), k / 2)


# view/clean estimate the paper on the page scaled to about this many rows (a half of a spread at 300 dpi): at 600 dpi
# the closing picked the bright grains of the paper and read the fold's paper too bright, so it stayed as grey grain;
# at 400 dpi and below the same page read it right. One scale for every resolution keeps the result the same
# (2009 last spread, 0.1.1b1 trial 2026-11-30: grey grain at 600 dpi, the first glyphs at the spine wiped at 400/300)
PAPER_ROWS = 2500


def paper_bg(gray, char_px=None):
    """The paper brightness for view/clean: background(vertical=True) on the page scaled to PAPER_ROWS rows."""
    h, w = gray.shape[:2]
    s = h / PAPER_ROWS
    if s <= 1.2:
        return background(gray, char_px, vertical=True)
    small = cv2.resize(gray, (round(w / s), round(h / s)), interpolation=cv2.INTER_AREA)
    b = background(small, char_px / s if char_px else None, vertical=True)
    return cv2.resize(b, (w, h), interpolation=cv2.INTER_LINEAR)


def flatten(gray, char_px=None, white=245, floor=40, vertical=False):
    """gray / background * white. floor: the darkest background we trust (deeper gutter is left as is: there is
    no paper signal left to recover, and boosting it would only amplify noise)."""
    bg = background(gray, char_px, vertical).astype(np.float32)
    gain = white / np.maximum(bg, floor)
    return np.clip(gray.astype(np.float32) * gain, 0, 255).astype(np.uint8)


def ink(gray, char_px=None, thr=150, flat=None):
    """Boolean ink mask on the flattened image (shadow does not count as ink)."""
    f = flatten(gray, char_px) if flat is None else flat
    return f < thr


def shadow_profile(gray, char_px=None):
    """Mean paper brightness per column (middle 80% of the rows). Low values = binding shadow."""
    h = gray.shape[0]
    bg = background(gray, char_px)
    return bg[int(.1 * h):int(.9 * h)].mean(axis=0)


def ink_level(gray, bg):
    """The grey of the ink where the paper is bright (2nd percentile of the ink pixels there), or 0 when the page
    has too little ink to tell. In the binding shadow the paper darkens but the ink hardly does (test book 2009 scan 6:
    paper 255 -> 137 toward the spine, ink 45-50 all the way; dark level and flare), so the scan is
    ink + (paper - ink) x reflectance, not paper x reflectance."""
    top = .85 * np.percentile(bg, 95)
    m = np.empty(gray.shape, bool)
    for s in _strips(len(gray)):
        m[s] = (bg[s] > top) & (gray[s].astype(np.float32) * 245 / np.maximum(bg[s], 40) < 150)
    if m.sum() < 500:
        return 0.0
    return float(min(np.percentile(gray[m], 2), 100))


def normalise(gray, bg, lo=40, hi=90):
    """Paper to 245 with the ink kept where it is in the bright part of the page (ink_level): per pixel
    L + (g - L) (245 - L) / (paper - L). A smooth gain and offset per place, monotonic: glyph outlines do not move.
    Dividing by the paper alone lifts the ink in the shadow to grey (test book 2009 11, the last glyph of each name at
    the spine came out faint). Where paper - ink is small (the fold itself, below `lo`) there is no glyph signal
    left and the stretch only blows the grain up into black specks (test book 2009 scan 6, 11-28): there the plain
    division is kept, blended in between lo and hi."""
    bg = bg.astype(np.float32, copy=False)
    L = ink_level(gray, bg)
    out = np.empty(gray.shape, np.float32)
    for s in _strips(len(gray)):
        g, b = gray[s].astype(np.float32), bg[s]
        d = b - L
        off = L + (g - L) * (245 - L) / np.maximum(d, lo)
        div = g * 245 / np.maximum(b, 40)
        w = np.clip((d - lo) / (hi - lo), 0, 1)
        out[s] = np.clip(w * off + (1 - w) * div, 0, 255)
    return out


# the tone in the deep binding shadow (gain from g0 to g1: blended in): black and white points (sb, sw) far apart, so
# the glyphs there keep their grey instead of being cut into black and white. The scan is out of focus and grainy
# there (the page lifts off the glass): the steep curve broke the last glyphs at the spine into fragments and made
# the first ones a black smear (test book 2009 19-20, 2026-11-29: 進 栄 穂 / 総括班); with this they stay whole, at
# the cost of a mottled grey paper there. The user found it "not bad" on that page (2026-11-29).
# sb 25 -> 60 (2026-12-03): at 25 the glyphs sunk in the shadow came out light grey and blurred (METI 2010 200-246_L,
# found by a Gemini review). Blind A/B/C on 9 pages (25 / 60 / 95, work/sunk): glyphs read without doubt 54 / 63 / 65
# of 67; 95 darkened the grain and the halo around the glyphs most, 60 is the balance
SOFT = (1.3, 2.0, 60, 215)
NLM_WIN = (5, 7)           # clean / view_color: NLM template / search window (12-07: was 7/15, 3.5x slower; after view the
                           # pages differ by >10 on 0.07% of pixels, Gemini blind: no visible difference on 8 worst crops).
                           # clean(paper=True)'s strong pass (h=35) keeps 7/15: smaller windows, half resolution, Gaussian
                           # or median in its place left paper specks the old one wiped (METI 2009, Gemini blind 3:0)
FAST_SIGMA = 2.5           # clean(fast=True): the Gaussian in place of the strong NLM pass
DEEP_SIGMA = 1.0          # clean: the Gaussian smoothing in the deep shadow, in px of a 600 dpi page (see clean)
NEAR_MARGIN = 15
# low resolution (pages under NEAR_ROWS rows, about 250 dpi and below): a glyph in the deep shadow is blurred into the
# paper and can stay lighter than the lowered white point + NEAR_MARGIN, and the steep curve wiped it (METI 2009 last
# spread at 200 dpi: the first letters of "Director", "and", "Policy" at the spine; 2009 at 200 dpi, 306 pages: the
# last glyphs of the names at the spine). There, marks NEAR_CONTRAST darker than the paper around them and of glyph
# size (1/300 to 1/40 of the height) count as glyphs too. Not above: at 300 and 600 dpi those glyphs were kept
# already and the rule only found more grain in the fold (2009 at 600 dpi: grey mottle at the spine edge)
NEAR_CONTRAST, NEAR_ROWS = 60, 2000


def view(gray, char_px=None, black=70, white=205, deep=80, gamma=.9, offset=True, soft=SOFT):
    """An image for people to check (2026-11-22: legibility for people matters as much as OCR accuracy). flatten(vertical) and then a tone curve that sends paper to white and ink to black. In the shadow
    the gain is large and the paper grain is amplified into grey specks, so there the white point is lowered (by up
    to `deep` at gain >= 2; 80 since normalise keeps the ink black there: 40 left the paper texture as dark specks
    in the fold and the top corner, 110 began to fade the last glyphs at the spine, test book 2009 11-28). Every step is per pixel and monotonic at each place: coordinates and glyph outlines do
    not move, only faint marks lighter than the local white point disappear. soft: see SOFT (None: off)."""
    bg = paper_bg(gray, char_px).astype(np.float32)
    gain = np.empty_like(bg)
    for s in _strips(len(bg)):
        gain[s] = 245 / np.maximum(bg[s], 40)
    if offset:
        f = normalise(gray, bg)
    else:
        f = np.empty_like(bg)
        for s in _strips(len(bg)):
            f[s] = np.clip(gray[s].astype(np.float32) * gain[s], 0, 255)
    return _tone(f, gain, black, white, deep, gamma, soft)


def _nlm(n, h, template, search):
    """cv2.fastNlMeansDenoising, on the GPU when make runs with --gpu (gpu.nlm: the same algorithm, 1 level at most
    apart)."""
    from . import gpu
    if gpu.enabled():
        return gpu.nlm(n, h, template, search)
    return cv2.fastNlMeansDenoising(n, None, h=h, templateWindowSize=template, searchWindowSize=search)


def clean(gray, h=12, char_px=None, paper=False, fast=False):
    """Smooth the paper grain without fading glyphs near the spine. The ink-to-paper contrast is low in the binding
    shadow, so a denoiser with one strength for the whole page wipes thin strokes there (test book 2009 172_R: h=12 faded
    the left of 長 and 課). Divide by the paper brightness first (contrast becomes the same everywhere), smooth, then
    multiply back: the result still has its shadow (illum.view and the brightness map work on it as before).
    paper=True also wipes the grain away from the glyphs (glyph_area): glyph pixels stay exactly those of paper=False,
    the rest of the paper is smoothed strongly (11-25: the user asked to remove the grain without changing glyphs)."""
    bg = np.maximum(paper_bg(gray, char_px).astype(np.float32), 40)
    H = len(gray)
    n = np.empty(gray.shape, np.uint8)
    t = np.empty(gray.shape, np.float32)
    for r in _strips(H):
        n[r] = np.clip(gray[r].astype(np.float32) / bg[r] * 245, 0, 255)
        t[r] = np.clip((245 / bg[r] - SOFT[0]) / (SOFT[1] - SOFT[0]), 0, 1)
    # fast: no NLM (speed first, 12-07: 6.5 -> 0.5 s on a 600 dpi page; glyphs unchanged, a little more grain left
    # beside faint glyphs: Gemini blind on METI 2009 preferred NLM 8:1, the user found it acceptable as an option)
    d = n if fast else _nlm(n, h, *NLM_WIN)
    # in the deep binding shadow the division raised the scan's noise with the paper (gain 2-3) and h left it as a
    # grain over the glyphs sunk there; those glyphs are out of focus (the page lifts off the glass) and NLM, at any
    # strength, painted them into blotches (METI 2010 200_L 浩 人, 174_L 実 晃: readable in the scan, not after;
    # h 18 / 24 broke the strokes of 文 on 168_L). A plain Gaussian keeps a blurred glyph's shape and still smooths
    # the grain: blended in with the gain as SOFT's tone is
    rows, cols = np.flatnonzero(t.any(axis=1)), np.flatnonzero(t.any(axis=0))
    if DEEP_SIGMA and len(rows):
        y0, y1 = max(0, rows[0] - 20), rows[-1] + 21
        x0, x1 = max(0, cols[0] - 20), cols[-1] + 21
        sigma = DEEP_SIGMA * gray.shape[0] / 4941             # the same look at any resolution
        dd = cv2.GaussianBlur(np.ascontiguousarray(n[y0:y1, x0:x1]), (0, 0), sigma)
        d = d.copy()
        for r in _strips(min(y1, H) - y0):
            tt = t[y0:y1, x0:x1][r]
            d[y0:y1, x0:x1][r] = np.round(d[y0:y1, x0:x1][r] * (1 - tt) + dd[r].astype(np.float32) * tt)
    if paper:
        sm = (cv2.GaussianBlur(n, (0, 0), FAST_SIGMA) if fast else
              _nlm(n, 35, 7, 15))
        keep = glyph_area(sm, d)
        soft = cv2.GaussianBlur(sm, (0, 0), 3)
        for r in _strips(H):
            d[r] = np.where(keep[r], d[r], np.maximum(sm[r], soft[r]))   # d is a copy of its own here (n untouched)
    out = np.empty(gray.shape, np.uint8)
    for r in _strips(H):
        out[r] = np.clip(d[r].astype(np.float32) * bg[r] / 245, 0, 255)
    return out


def glyph_area(strong, mild, grow=6):
    """Glyphs and a margin around them on a paper-normalized page (paper = 245). `strong` is smoothed hard (h=35): the
    grain is gone but strokes stay, so its thin dark lines (black-hat) and dark parts find the glyphs. Small dots and
    short strokes (the dot of 氵, the second stroke of a small い) fade under it, so the darker parts of `mild` (the
    usual h=12) are added too (test book 2009 200_L, 11-25: without them those dots were wiped)."""
    bh = cv2.morphologyEx(strong, cv2.MORPH_BLACKHAT, cv2.getStructuringElement(cv2.MORPH_RECT, (41, 41)))

    def cc(m, min_area):
        k, lab, st, _ = cv2.connectedComponentsWithStats(m.astype(np.uint8), connectivity=8)
        ok = st[:, cv2.CC_STAT_AREA] >= min_area
        ok[0] = False
        return ok[lab]
    m = cc((bh > 22) | (strong < 170), 10) | cc(mild < 120, 12)
    return cv2.dilate(m.astype(np.uint8), np.ones((2 * grow + 1, 2 * grow + 1), np.uint8)) > 0


def _tone(f, gain, black=70, white=205, deep=80, gamma=.9, soft=SOFT):
    """The tone curve of view: paper to white, ink to black, the white point lowered in the shadow (deep) and the
    curve made gentle in the deep shadow (soft)."""
    H = len(f)
    hi = np.empty(gain.shape, np.float32)
    hard = np.empty(f.shape, np.uint8)
    t = np.empty(gain.shape, np.float32)
    g0, g1, sb, sw = soft or (1, 2, 0, 0)
    for r in _strips(H):
        hi[r] = white - deep * np.clip(gain[r] - 1, 0, 1)
        hard[r] = _curve(f[r], np.full_like(hi[r], black), hi[r], gamma)
        t[r] = np.clip((gain[r] - g0) / (g1 - g0), 0, 1)     # 0 on bright paper, 1 in the deep shadow
    if not soft or not t.any():
        return hard

    def gentle(r):
        return _curve(f[r], (1 - t[r]) * black + t[r] * sb, (1 - t[r]) * hi[r] + t[r] * sw, gamma)
    # only around glyphs: on bare paper in the fold the gentle curve shows the paper texture as grey mottle
    # (test book 2009 26). Near glyphs = within a few strokes of marks darker than the white point by NEAR_MARGIN on
    # the lightly smoothed page, or left dark by the steep curve. Glyphs in the deep shadow that the steep curve
    # pushes past its lowered white point are found too (they were wiped at 400 dpi and below: 2009 last spread,
    # 2026-11-30); the fold itself and rules (long and thin) are not glyphs. Sizes follow the page (20 px at 600 dpi)
    g = hard if hard.ndim == 2 else hard.min(axis=2)
    h = g.shape[0]
    ff = f if f.ndim == 2 else f.min(axis=2)
    fb = cv2.GaussianBlur(ff.astype(np.float32, copy=False), (0, 0), max(.8, h / 2500))
    dark = np.empty(g.shape, np.uint8)
    for r in _strips(H):
        dark[r] = (fb[r] < hi[r] + NEAR_MARGIN) & (t[r] > 0) | (g[r] < 128)
    n, lab, st, _ = cv2.connectedComponentsWithStats(dark, connectivity=8)
    keep = st[:, cv2.CC_STAT_AREA] >= max(4, round(20 * (h / 4941) ** 2))
    tall = st[:, cv2.CC_STAT_HEIGHT] > h / 12
    keep &= ~(tall & (st[:, cv2.CC_STAT_WIDTH] < st[:, cv2.CC_STAT_HEIGHT] / 6))
    keep[0] = False
    found = keep[lab]
    if h < NEAR_ROWS:
        k0 = max(5, h // 120) | 1
        paper = cv2.GaussianBlur(cv2.dilate(fb, np.ones((k0, k0), np.uint8)), (0, 0), k0 / 2)
        faint = (fb < paper - NEAR_CONTRAST) & (t > 0)
        n2, lab2, st2, _ = cv2.connectedComponentsWithStats(faint.astype(np.uint8), connectivity=8)
        bw, bh2, area = st2[:, cv2.CC_STAT_WIDTH], st2[:, cv2.CC_STAT_HEIGHT], st2[:, cv2.CC_STAT_AREA]
        ok = (area >= max(4, round(20 * (h / 4941) ** 2))) & (np.maximum(bw, bh2) <= h / 40) \
            & (np.maximum(bw, bh2) >= h / 300)
        ok[0] = False
        found |= ok[lab2]
    k = max(9, h // 150) | 1
    near = cv2.dilate(found.astype(np.uint8), np.ones((k, k), np.uint8)).astype(np.float32)
    wb = cv2.GaussianBlur(near, (0, 0), k / 4)
    out = np.empty(hard.shape, np.uint8)
    for r in _strips(H):
        w = wb[r] * (t[r] > 0)
        if hard.ndim == 3:
            w = w[..., None]
        out[r] = w * gentle(r) + (1 - w) * hard[r]
    return out


def _curve(f, lo, hi, gamma):
    if f.ndim == 3:
        lo = lo[..., None] if np.ndim(lo) == 2 else lo
        hi = hi[..., None] if np.ndim(hi) == 2 else hi
    return (255 * np.clip((f - lo) / (hi - lo), 0, 1) ** gamma).astype(np.uint8)


def view_color(bgr, char_px=None, h=12, fast=False):
    """view() for a colour page, keeping colour marks (highlighter, colour figures). The gain comes from the grey
    paper brightness and the same tone curve is applied to each channel, so the paper turns white while a yellow
    highlight keeps its low blue channel (a grey output had wiped highlights: 2026-11-22, a scanned textbook).
    Grain is smoothed on the shadow-normalized page as in clean()."""
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    bg = np.maximum(paper_bg(gray, char_px).astype(np.float32), 40)
    n = np.empty(bgr.shape, np.uint8)
    gain = np.empty_like(bg)
    for r in _strips(len(bg)):
        n[r] = np.clip(bgr[r].astype(np.float32) / bg[r][..., None] * 245, 0, 255)
        gain[r] = 245 / bg[r]
    if not fast:                                            # fast: see clean (not yet looked at on colour pages)
        from . import gpu
        n = gpu.nlm_colour(n, h, h, *NLM_WIN) if gpu.enabled() else cv2.fastNlMeansDenoisingColored(n, None, h, h,
                                                                                                     *NLM_WIN)
    return _tone(n.astype(np.float32), gain)


def is_grey(bgr):
    """True when the three channels of a BGR image are equal (a grey scan read in colour): the grey image then holds
    all of it, BGR2GRAY gives each pixel its value back, and per-channel steps on it give the same pixels as on the
    three channels. Compared strip by strip, so a colour page stops at its first strip with colour."""
    if bgr.ndim == 2:
        return True
    for s in _strips(len(bgr)):
        b = bgr[s]
        if not (np.array_equal(b[..., 0], b[..., 1]) and np.array_equal(b[..., 1], b[..., 2])):
            return False
    return True


def has_colour(bgr, sat=60, share=.002):
    """True when a page carries colour beyond a uniform paper tint: more than `share` of the pixels are both
    saturated and not dark (highlighter, colour figures). Shadow and old-paper yellowing stay below."""
    hsv = cv2.cvtColor(cv2.resize(bgr, None, fx=.25, fy=.25, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2HSV)
    return float(((hsv[..., 1] > sat) & (hsv[..., 2] > 80)).mean()) > share


def page_box(gray, spine, frac=.8, ink_dark=50, pad=.012, zone=.25, margin=.03, ground=.35):
    """The paper's extent (x0, y0, x1, y1): trims the band outside the page (black scanner ground, the book's fore-edge
    stripes) on the outer side and at top and bottom. The spine side is never trimmed. Tuned on ~200 dpi pages; larger
    pages are measured at a quarter size.
    A band is trimmed only when it starts at the image border (after at most 3% of white scanner margin) and is
    darker than `frac` of the paper; it ends at the first 3 bright columns/rows. Never trims past ink: thin dark
    strokes (black-hat over a window a little larger than a glyph) stop it, so text in the binding shadow stays.
    margin: the white scanner margin allowed before the band (share of the side; a page lying askew starts its
    band further in: METI 2009 30_L, 3.2%). ground: rows / columns darker than this share of the paper are scanner
    ground, and their ink does not stop the trim."""
    H, W = gray.shape
    s = 4 if W > 2000 else 1
    g = cv2.resize(gray, (W // s, H // s), interpolation=cv2.INTER_AREA) if s > 1 else gray
    h, w = g.shape
    k = max(9, w // 60) | 1
    ink = cv2.morphologyEx(g, cv2.MORPH_BLACKHAT, cv2.getStructuringElement(cv2.MORPH_RECT, (k, k))) > ink_dark
    core_r, core_c = slice(int(.1 * h), int(.9 * h)), slice(int(.1 * w), int(.9 * w))
    col, row = np.percentile(g[core_r], 75, axis=0), np.percentile(g[:, core_c], 75, axis=1)
    paper = np.median(col[int(.3 * w):int(.7 * w)])

    def edge(prof, inkprof, from_start):
        n = len(prof)
        z = int(zone * n)
        seg = prof[:z] if from_start else prof[n - z:][::-1]          # outside -> inside
        # ink on rows/columns as dark as the scanner ground is the band's own edge next to the paper (black-hat
        # sees it within a window of the bright paper), not print: it stopped the trim at the band's top and left
        # its lower half on the page, which the cleanup turned into a row of grain (METI 2009 50_L; 2026-12-05)
        inks = np.nonzero(((inkprof[:z] if from_start else inkprof[n - z:][::-1]) >= 8) & (seg > ground * paper))[0]
        bright = seg >= frac * paper
        i = 0
        while i < min(len(seg), int(margin * n)) and bright[i]:
            i += 1
        e = 0
        if i < int(margin * n) and i < len(seg):
            e = i
            while e < len(seg) and not bright[e:e + 3].all():
                e += 1
        if len(inks):
            e = min(e, inks.min())
        return e if from_start else n - e

    inkc, inkr = ink[core_r].sum(axis=0), ink[:, core_c].sum(axis=1)
    p = int(pad * w)
    x0 = 0 if spine == "left" else max(0, edge(col, inkc, True) - p)
    x1 = w if spine == "right" else min(w, edge(col, inkc, False) + p)
    y0, y1 = max(0, edge(row, inkr, True) - p), min(h, edge(row, inkr, False) + p)
    return int(x0 * s), int(y0 * s), min(W, int(x1 * s)), min(H, int(y1 * s))

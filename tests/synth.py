"""Synthetic spreads: two pages of glyph-like blocks, a binding shadow, optional text running into the shadow and
optional line curl near the spine. Ground truth is known exactly."""
import cv2
import numpy as np


def glyph(rng, s):
    g = np.full((s, s), 255, np.uint8)
    for _ in range(rng.integers(3, 6)):
        if rng.random() < .5:
            y = rng.integers(s // 6, s - s // 6); cv2.line(g, (s // 8, y), (s - s // 8, y), 0, max(2, s // 12))
        else:
            x = rng.integers(s // 6, s - s // 6); cv2.line(g, (x, s // 8), (x, s - s // 8), 0, max(2, s // 12))
    return g


def spread(W=2400, H=1600, gap=(1160, 1240), ch=36, shadow=.55, curl=0.0, seed=0):
    """gap: the true blank band between the pages (x0, x1). Text of the left page ends at gap[0], text of the right
    page starts at gap[1]. The shadow's darkest column is at gap[1] + 20 (on the right page's first glyphs),
    the case that defeats "split at the darkest column". curl: vertical bend near the spine, in glyph heights."""
    rng = np.random.default_rng(seed)
    img = np.full((H, W), 255, np.uint8)
    for y in range(120, H - 120, int(ch * 1.6)):
        for x0, x1 in ((80, gap[0]), (gap[1], W - 80)):
            x = x0
            while x + ch <= x1:
                if rng.random() < .85:
                    near = 1 - min(1, min(abs(x - gap[0]), abs(x - gap[1])) / (W * .2))
                    dy = int(curl * ch * near ** 2)
                    img[y + dy:y + dy + ch, x:x + ch] = np.minimum(img[y + dy:y + dy + ch, x:x + ch], glyph(rng, ch))
                x += int(ch * 1.1)
            # make sure the edge glyphs exist
            img[y:y + ch, gap[1]:gap[1] + ch] = np.minimum(img[y:y + ch, gap[1]:gap[1] + ch], glyph(rng, ch))
    fold = gap[1] + 20
    xs = np.arange(W)
    light = 1 - shadow * np.exp(-((xs - fold) / 70.0) ** 2)
    return (img.astype(np.float32) * light[None, :]).astype(np.uint8), fold

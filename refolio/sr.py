"""Optional super-resolution (Real-ESRGAN) and the guard that decides whether
its output may be used.

A generative upscaler can redraw a glyph (髙 -> 高, 﨑 -> 崎): for name lists that is a wrong answer, not a cosmetic
change. So the upscaled page is accepted only if every glyph of the original survives: glyph_guard compares the
ink of each original glyph with the ink at the same place after downscaling the result back.

Engine: the `realesrgan-ncnn-vulkan` binary (portable, no Python ML stack, runs on the user's GPU through Vulkan):
$REFOLIO_ESRGAN, else <paths.tools()>/realesrgan/, else PATH. realesrgan-x4plus works at x4 only (11-25: x2 on 600 dpi shifted the tile seams and broke glyphs).
"""
import os
import re
import shutil
import subprocess
import tempfile

import cv2
import numpy as np

from . import config, paths
from .i18n import t
from .illum import background, flatten
from .metrics import char_height

EXE = "realesrgan-ncnn-vulkan" + (".exe" if os.name == "nt" else "")

# The release `refolio setup --sr` installs (BSD-3-Clause; Real-ESRGAN v0.2.5.0, 2022-04-24). GitHub publishes no
# checksums, so these were measured on 2026-11-27; the Linux one matches ~/.local/realesrgan used since 11-22.
RELEASE = "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesrgan-ncnn-vulkan-20220424-{os}.zip"
SHA256 = {
    "ubuntu": "e5aa6eb131234b87c0c51f82b89390f5e3e642b7b70f2b9bbe95b6a285a40c96",
    "macos": "e0ad05580abfeb25f8d8fb55aaf7bedf552c375b5b4d9bd3c8d59764d2cc333a",
    "windows": "abc02804e17982a3be33675e4d471e91ea374e65b70167abc09e31acb412802d",
}
KEEP = (EXE, "vcomp140.dll", "models/realesrgan-x4plus.bin", "models/realesrgan-x4plus.param")


def release_os(platform=None):
    import sys
    p = platform or sys.platform
    return "windows" if p.startswith("win") else "macos" if p == "darwin" else "ubuntu"


def setup(log=print):
    """Download the engine for this OS, check its SHA-256, keep the binary and the x4plus model."""
    import hashlib
    import io
    import urllib.request
    import zipfile
    os_name = release_os()
    url = RELEASE.format(os=os_name)
    log(t("Downloading the super-resolution engine: {url}", url=url))
    with urllib.request.urlopen(url, timeout=120) as r:
        data = r.read()
    got = hashlib.sha256(data).hexdigest()
    if got != SHA256[os_name]:
        raise RuntimeError(t("the download does not match its checksum ({got}); nothing was installed", got=got))
    dest = os.path.join(paths.tools(), "realesrgan")
    tmp = dest + ".new"
    shutil.rmtree(tmp, ignore_errors=True)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for name in z.namelist():
            if name in KEEP:
                target = os.path.join(tmp, *name.split("/"))
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with z.open(name) as src, open(target, "wb") as out:
                    shutil.copyfileobj(src, out)
    exe = os.path.join(tmp, EXE)
    if not os.path.isfile(exe):
        raise RuntimeError(t("the download does not hold {name}", name=EXE))
    os.chmod(exe, 0o755)
    shutil.rmtree(dest, ignore_errors=True)
    os.replace(tmp, dest)
    return os.path.join(dest, EXE)


def engine():
    for p in (config.get("REFOLIO_ESRGAN"), os.path.join(paths.tools(), "realesrgan", EXE), shutil.which(EXE)):
        if p and os.path.isfile(p):
            return p
    return None


_GPU = re.compile(r"^\[(\d+) (.+?)\]\s+queueC=", re.M)


def parse_gpus(stderr):
    """The Vulkan devices realesrgan-ncnn-vulkan lists on stderr when it starts: [(index, name)]."""
    return [(int(m[1]), m[2].strip()) for m in _GPU.finditer(stderr)]


def probe():
    """Run the engine once on a tiny image (it touches the GPU). Returns dict(ok, gpus, error)."""
    exe = engine()
    if not exe:
        return dict(ok=False, gpus=[], error="no engine")
    with tempfile.TemporaryDirectory() as d:
        a, b = os.path.join(d, "in.png"), os.path.join(d, "out.png")
        cv2.imwrite(a, np.full((16, 16), 255, np.uint8))
        cmd = [exe, "-i", a, "-o", b, "-s", "4", "-n", "realesrgan-x4plus"]
        models = os.path.join(os.path.dirname(exe), "models")
        if os.path.isdir(models):
            cmd += ["-m", models]
            # a model the engine does not have gave a black image, not an error (2026-12-05)
            if not any(f.startswith(model) and f.endswith(".param") for f in os.listdir(models)):
                raise RuntimeError(t("the Real-ESRGAN model {model} is not in {dir}", model=model, dir=models))
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        except (OSError, subprocess.TimeoutExpired) as e:
            return dict(ok=False, gpus=[], error=str(e))
        gpus = parse_gpus(r.stderr)
        ok = r.returncode == 0 and os.path.exists(b)
        return dict(ok=ok, gpus=[dict(index=i, name=n) for i, n in gpus],
                    error=None if ok else (r.stderr.strip().splitlines() or ["exit %d" % r.returncode])[-1])


def upscale(gray, scale=4, model="realesrgan-x4plus"):
    exe = engine()
    if not exe:
        raise RuntimeError(t("Real-ESRGAN is not installed: put realesrgan-ncnn-vulkan in {dir}, or set REFOLIO_ESRGAN",
                             dir=os.path.join(paths.tools(), "realesrgan")))
    with tempfile.TemporaryDirectory() as d:
        a, b = os.path.join(d, "in.png"), os.path.join(d, "out.png")
        cv2.imwrite(a, gray)
        cmd = [exe, "-i", a, "-o", b, "-s", str(scale), "-n", model]
        models = os.path.join(os.path.dirname(exe), "models")
        if os.path.isdir(models):
            cmd += ["-m", models]
            # a model the engine does not have gave a black image, not an error (2026-12-05)
            if not any(f.startswith(model) and f.endswith(".param") for f in os.listdir(models)):
                raise RuntimeError(t("the Real-ESRGAN model {model} is not in {dir}", model=model, dir=models))
        subprocess.run(cmd, check=True, capture_output=True)
        out = cv2.imread(b, cv2.IMREAD_GRAYSCALE)
    return out


def upscale_shaded(gray, scale=4, model="realesrgan-x4plus", lo=150, hi=180):
    """upscale for a page with a binding shadow: the model sees the page flattened (illum.background's gain, so grain
    in the shadow is not taken for detail), its result is put back under the same gain, and where the scan's paper is
    darker than `hi` it gives way to a plain cubic resize, all of it below `lo`. METI 2009, 30 pages with the darkest
    spine (2026-12-05): flattened x4 read easiest to the user and to Gemini (3.80 vs 3.50), but all 21 lines Gemini
    misread on it (小 as 長, 高 as 大) sat on paper darker than 170, right at the spine; there the scan is kept."""
    bg = background(gray).astype(np.float32)
    gain = 245 / np.maximum(bg, 40)
    u = upscale(np.clip(gray * gain, 0, 255).astype(np.uint8), scale, model).astype(np.float32)
    size = (u.shape[1], u.shape[0])
    bg = cv2.resize(bg, size, interpolation=cv2.INTER_LINEAR)
    u /= 245 / np.maximum(bg, 40)
    w = np.clip((bg - lo) / (hi - lo), 0, 1)
    base = cv2.resize(gray, size, interpolation=cv2.INTER_CUBIC).astype(np.float32)
    return np.clip(base * (1 - w) + u * w, 0, 255).round().astype(np.uint8)


def glyph_guard(orig, processed, min_score=.85, tol=1, scale=2, dark=100):
    """Per-glyph agreement of ink between orig and processed (same geometry; processed is resized to orig).
    Score of a glyph = min(precision, recall) with a tolerance of `tol` pixels (at 1/scale), so a sub-pixel shift
    of a thin stroke does not count, but an added or missing stroke does. Returns (worst score, n glyphs,
    [(x, y, w, h, score)] below min_score at full resolution). A glyph must hold dark ink (10th percentile of the
    flattened original <= `dark`): clusters of paper grain pass the size test but are faint (2026-11-22: all 30 flags of a
    denoise and 641 of 650 flags of denoise+view were grain, the glyphs themselves looked the same). Use it for processes that keep coordinates
    (super-resolution, illumination); a dewarp moves pixels on purpose."""
    H, W = orig.shape
    p = cv2.resize(processed, (W, H), interpolation=cv2.INTER_AREA) if processed.shape != orig.shape else processed
    so = cv2.resize(orig, (W // scale, H // scale), interpolation=cv2.INTER_AREA)
    sp = cv2.resize(p, (W // scale, H // scale), interpolation=cv2.INTER_AREA)
    so_flat = flatten(so)
    a, b = (so_flat < 150).astype(np.uint8), (flatten(sp) < 150).astype(np.uint8)
    ker = np.ones((2 * tol + 1, 2 * tol + 1), np.uint8)
    da, db = cv2.dilate(a, ker), cv2.dilate(b, ker)
    ch = char_height(a > 0) or 8
    k = max(3, int(ch * .3))
    g = cv2.morphologyEx(a, cv2.MORPH_CLOSE, np.ones((k, k), np.uint8))
    n, _, st, _ = cv2.connectedComponentsWithStats(g, connectivity=8)
    bad, worst, cnt = [], 1.0, 0
    for i in range(1, n):
        x, y, w, h, _ = st[i]
        if not (.5 * ch <= h <= 2 * ch and .3 * ch <= w <= 2.5 * ch):
            continue                                        # slivers (rules, the scan edge) are not glyphs
        if x <= 1 or y <= 1 or x + w >= a.shape[1] - 1 or y + h >= a.shape[0] - 1:
            continue                                        # grain along the scan edge (1967: SR cleans it away)
        fo = so_flat[y:y + h, x:x + w][a[y:y + h, x:x + w] > 0]
        if fo.size == 0 or np.percentile(fo, 10) > dark:
            continue                                        # no dark ink: a cluster of paper grain, not a glyph (11-22)
        cnt += 1
        A, B = a[y:y + h, x:x + w], b[y:y + h, x:x + w]
        rec = (A & db[y:y + h, x:x + w]).sum() / max(1, A.sum())
        pre = (B & da[y:y + h, x:x + w]).sum() / max(1, B.sum()) if B.sum() else 0.0
        sc = float(min(rec, pre))
        worst = min(worst, sc)
        if sc < min_score:
            bad.append((int(x * scale), int(y * scale), int(w * scale), int(h * scale), round(sc, 3)))
    return float(worst), cnt, bad

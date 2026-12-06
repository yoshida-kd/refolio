"""Text recognition with NDLOCR-Lite (National Diet Library, CC BY 4.0), for the PDF's invisible text layer.

NDLOCR-Lite pins its own versions (numpy, OpenCV, pypdfium2, a GUI toolkit), so it lives in its own environment
(<paths.tools()>/ndlocr, made by `refolio setup --ocr` with uv) and runs as a command: one run per book over a
folder of page images, `--json-only`. Its models (about 151 MB) are downloaded by NDLOCR-Lite itself on first use,
into its own cache, and checked there (SHA-256); `setup` does a first run on a blank image so that happens then.

The engine is found at $REFOLIO_NDLOCR, else in <paths.tools()>/ndlocr, else `ndlocr-lite` on PATH.
"""
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

from . import config, paths
from .i18n import t

VERSION = "2.0.0"
EXE = "ndlocr-lite" + (".exe" if os.name == "nt" else "")


def env_dir():
    return os.path.join(paths.tools(), "ndlocr")


def _bin(env):
    return os.path.join(env, "Scripts" if os.name == "nt" else "bin")


def engine():
    for p in (config.get("REFOLIO_NDLOCR"), os.path.join(_bin(env_dir()), EXE), shutil.which(EXE)):
        if p and os.path.isfile(p):
            return p
    return None


def has_gpu_runtime(exe=None):
    """True when the engine's environment has onnxruntime-gpu (then --device cuda is tried first)."""
    exe = exe or engine()
    if not exe:
        return False
    env = os.path.dirname(os.path.dirname(exe))
    return bool(glob.glob(os.path.join(env, "lib*", "python*", "site-packages", "onnxruntime_gpu-*"))
                or glob.glob(os.path.join(env, "Lib", "site-packages", "onnxruntime_gpu-*")))


def uv():
    p = config.get("REFOLIO_UV") or shutil.which("uv")
    if not p:
        raise RuntimeError(t("uv is needed to install the text recognition (set REFOLIO_UV, or put uv on PATH)"))
    return p


def setup(gpu=False, log=print):
    """Make the engine's environment with uv (Python 3.12 that uv manages) and download the models."""
    env = env_dir()
    u = uv()
    os.makedirs(os.path.dirname(env), exist_ok=True)
    quiet = dict(env=dict(os.environ, UV_NO_PROGRESS="1"))
    subprocess.run([u, "venv", env, "--python", "3.12", "--python-preference", "only-managed", "--allow-existing"],
                   check=True, **quiet)
    py = os.path.join(_bin(env), "python.exe" if os.name == "nt" else "python")
    subprocess.run([u, "pip", "install", "--python", py, f"ndlocr-lite=={VERSION}"], check=True, **quiet)
    if gpu:
        # onnxruntime-gpu provides the same module; the CPU package is removed so that it is the one imported
        subprocess.run([u, "pip", "uninstall", "--python", py, "onnxruntime"], check=False, **quiet)
        # with the CUDA and cuDNN libraries as pip packages (nvidia-*): the driver alone has neither, and without
        # cuDNN every convolution fails (2026-11-28: "dlopen failed for libcudnn.so"). _gpu_env puts them on the path.
        # both packages write the one onnxruntime/ folder, so removing the CPU one also removes files of an
        # onnxruntime-gpu already there (a second setup: ndlocr-lite brings the CPU package back): reinstall it
        subprocess.run([u, "pip", "install", "--python", py, "--reinstall-package", "onnxruntime-gpu",
                        "onnxruntime-gpu[cuda,cudnn]"], check=True, **quiet)
    exe = os.path.join(_bin(env), EXE)
    log(t("Downloading the text recognition models (first run)"))
    warm_up(exe)
    return exe


def warm_up(exe):
    import cv2
    import numpy as np
    with tempfile.TemporaryDirectory() as d:
        img = os.path.join(d, "imgs")
        os.makedirs(img)
        cv2.imwrite(os.path.join(img, "blank.png"), np.full((64, 64), 255, np.uint8))
        subprocess.run([exe, "--sourcedir", img, "--output", os.path.join(d, "out"), "--json-only"],
                       check=True, capture_output=True)


def parse(path):
    """One NDLOCR-Lite JSON -> [dict(box=(x0, y0, x1, y1), text, vertical, confidence)] in reading order."""
    d = json.load(open(path, encoding="utf-8"))
    lines = []
    for page in d.get("contents", []):
        for x in page:
            pts = x.get("boundingBox") or []
            if not pts or not x.get("text"):
                continue
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            box = (min(xs), min(ys), max(xs), max(ys))
            # NDLOCR-Lite sometimes gives one line twice, same text and box (2023 SV600 p. 150 支援係長; a quarter of
            # the pages of 2009 and 2013): written twice, search found it twice and a copy held it twice (pdf.js)
            if any(o["text"] == x["text"] and _overlap(o["box"], box) >= SAME_LINE for o in lines):
                continue
            lines.append(dict(box=box, text=x["text"],
                              vertical=str(x.get("isVertical", "false")).lower() == "true",
                              confidence=float(x.get("confidence", 0))))
    return lines


SAME_LINE = .8   # parse: a line of the same text overlapping an earlier one this much (intersection over union) is it


def _overlap(a, b):
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    i = w * h
    return i / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - i)


def _gpu_env(exe):
    """The environment for a CUDA run: the nvidia-* libraries installed with onnxruntime-gpu[cuda,cudnn] on the
    library path (onnxruntime finds them there; ndlocr-lite does not call onnxruntime.preload_dlls)."""
    env = dict(os.environ)
    root = os.path.dirname(os.path.dirname(exe))
    libs = sorted(glob.glob(os.path.join(root, "lib*", "python*", "site-packages", "nvidia", "*", "lib"))
                  + glob.glob(os.path.join(root, "Lib", "site-packages", "nvidia", "*", "bin")))
    if libs:
        var = "PATH" if os.name == "nt" else "LD_LIBRARY_PATH"
        env[var] = os.pathsep.join(libs + ([env[var]] if env.get(var) else []))
    return env


def _run(exe, img_dir, out_dir, device, n, progress):
    cmd = [exe, "--sourcedir", img_dir, "--output", out_dir, "--json-only", "--device", device]
    err = tempfile.TemporaryFile()
    p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=err, env=_gpu_env(exe) if device == "cuda" else None)
    seen = -1
    while p.poll() is None:
        k = len(glob.glob(os.path.join(out_dir, "*.json")))
        if progress and k != seen:
            progress(k, n)
            seen = k
        time.sleep(.5)
    if p.returncode != 0:
        err.seek(0)
        tail = err.read().decode("utf-8", "replace").strip().splitlines()
        raise RuntimeError(t("text recognition failed: {error}", error=tail[-1] if tail else p.returncode))
    if progress and seen != n:                               # the loop may have reported the last one already
        progress(n, n)


def recognize_dir(img_dir, progress=None, device="auto"):
    """Every image in img_dir -> {file stem: lines}. device: auto (cuda when onnxruntime-gpu is installed, falling
    back to cpu if that run fails), cpu or cuda."""
    exe = engine()
    if not exe:
        raise RuntimeError(t("text recognition is not installed (run `refolio setup --ocr`)"))
    n = len([f for f in os.listdir(img_dir) if not f.startswith(".")])
    with tempfile.TemporaryDirectory() as out:
        tries = ["cuda", "cpu"] if device == "auto" and has_gpu_runtime(exe) else [device if device != "auto" else "cpu"]
        for i, dev in enumerate(tries):
            try:
                _run(exe, img_dir, out, dev, n, progress)
                break
            except RuntimeError:
                if i == len(tries) - 1:
                    raise
                for f in glob.glob(os.path.join(out, "*")):
                    os.remove(f)
                print(t("the GPU run failed; reading on the CPU"), file=sys.stderr)
        return {os.path.splitext(os.path.basename(f))[0]: parse(f) for f in glob.glob(os.path.join(out, "*.json"))}

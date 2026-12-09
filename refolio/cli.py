"""refolio — turn scans of bound books into clean PDFs, without changing a glyph.

    refolio make <in.pdf> <out.pdf> [--ocr auto|on|off] [--sr auto|on|off]   a whole scanned book, easier to read, with a text layer
    refolio setup [--ocr [--gpu]] [--sr]                 install the text recognition (NDLOCR-Lite, with uv) / Real-ESRGAN
    refolio doctor [--gpu]                               what is installed (GPU, text recognition, super-resolution)
    refolio docs                                         the reference for AI agents (commands and the --json lines)
    refolio inbox <in_dir> <out_dir> --staging DIR       make every PDF dropped in in_dir (for a timer)
    refolio text <in.pdf> [--out out.md] [--engine auto|layer|ndlocr|ai] [--pages 1-5] [--clean]
                                                         the text of a PDF as Markdown (text layer, NDLOCR-Lite or a local AI)

  tools for one image or one step:
    refolio split  <spread.jpg>...                       where to split each spread
    refolio spreads <book.pdf> [--csv out.csv]           split of every spread + book-level outliers
    refolio pages  <page.jpg>... [--csv out.csv]         defect measures of split pages (edge cut, shadow, curl)
    refolio process <book.pdf> --out DIR [--first N] [--last N] [--flatten] [--dewarp] [--no-deskew]
    refolio guard  <original> <processed>                glyph-by-glyph check (for super-resolution or dewarp)
    refolio upscale <page> --out <file> [--scale 4]      Real-ESRGAN, kept only if the glyph guard passes
    refolio view <page>... --out DIR                     an image for people to check (no shadow, white paper; same coordinates)

--json (any command): JSON Lines on stdout. Zero or more {"event": "progress", ...} lines, then exactly one
{"event": "result", ...} or {"event": "error", "message": ...} line. The VS Code extension and AI agents read this;
its shape is fixed by tests/test_cli_json.py.
"""
import argparse
import csv
import json
import os
import sys
import time

from . import __version__
from .i18n import t


class _Out:
    """Where a command reports. Human mode: text on stderr, tables on stdout. JSON mode: JSON Lines on stdout."""

    def __init__(self, as_json):
        self.json = as_json

    def _line(self, d):
        sys.stdout.write(json.dumps(d, ensure_ascii=False) + "\n")
        sys.stdout.flush()

    def progress(self, done, total, **kw):
        if self.json:
            self._line(dict(event="progress", done=done, total=total, **kw))
        else:
            print(f"{done}/{total}", file=sys.stderr, flush=True)

    def say(self, text):
        if not self.json:
            print(text, file=sys.stderr, flush=True)

    def result(self, data=None, rows=None, csv_path=None, text=None):
        """data: the JSON result. rows: a table (CSV in human mode, "rows" in JSON). text: the human summary."""
        if self.json:
            d = dict(event="result")
            d.update(data or {})
            if rows is not None:
                d["rows"] = rows
            self._line(d)
            return
        if rows is not None:
            _write(rows, csv_path)
        if text:
            print(text, file=sys.stderr)

    def error(self, message):
        if self.json:
            self._line(dict(event="error", message=str(message)))
        else:
            print(t("error: {message}", message=message), file=sys.stderr)


def _side(path, given):
    if given:
        return given
    stem = os.path.splitext(os.path.basename(path))[0]
    return "left" if stem.endswith("_R") else "right"       # a right-hand page has its spine on the left


def _parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", default=argparse.SUPPRESS,
                        help="JSON Lines on stdout (for the extension and AI agents)")
    ap = argparse.ArgumentParser(prog="refolio", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                 parents=[common])
    ap.add_argument("--version", action="version", version=f"refolio {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def cmd(name):
        return sub.add_parser(name, parents=[common])
    a = cmd("make"); a.add_argument("src"); a.add_argument("dst")
    a.add_argument("--quality", type=int, default=80, help="JPEG quality of the pages (default 80)")
    a.add_argument("--compact", nargs="?", const="on", default="on", choices=["on", "off"],
                   help="smaller PDF: grey pages in 4 tones instead of JPEG (about a third of the size). on (default), off")
    a.add_argument("--fast", nargs="?", const="on", default="off", choices=["on", "off"],
                   help="speed first: smooth the grain with a light blur instead of the slower denoising (NLM). Almost "
                        "twice as fast; a little more grain stays on the paper, glyphs are the same. off (default), on")
    a.add_argument("--gpu", choices=["auto", "on", "off"], default="auto",
                   help="smooth the grain on the GPU (Vulkan, Metal or DX12; `pip install refolio[gpu]`): the same "
                        "look, several times faster. auto: when there is a GPU")
    a.add_argument("--workers", type=int, help="processes (default: one per CPU, as many as the free memory holds, 1.5 GB each)")
    a.add_argument("--ocr", choices=["auto", "on", "off"], default="auto",
                   help="invisible text layer (NDLOCR-Lite). auto: when it is installed")
    a.add_argument("--ocr-device", choices=["auto", "cpu", "cuda"], default="auto")
    a.add_argument("--sr", choices=["auto", "on", "off"], nargs="?", const="on", default="auto",
                   help="super-resolution (Real-ESRGAN, on the GPU) of grey pages scanned below --sr-below dpi, "
                        "kept only where the glyph guard passes. auto: when it is installed (`--sr` alone: on)")
    a.add_argument("--sr-below", type=int, default=300, help="default 300 dpi")
    a.add_argument("--sr-target", type=int, default=400, help="resolution of a super-resolved page (default 400 dpi)")
    a.add_argument("--layout", choices=["on", "off"], default="on",
                   help="on: split spreads into pages, straighten, trim and put every page on one paper size. "
                        "off: keep each scan as one page as it is (only the brightness changes)")
    a.add_argument("--split", choices=["auto", "on", "off"], default="auto",
                   help="auto: a scan wider than tall is a spread of two pages")
    a.add_argument("--size", choices=["auto", "a6", "b6", "a5", "b5", "a4", "b4", "a3", "letter"], default="auto",
                   help="paper size of the output. auto: the smallest standard size the pages fit in at 1:1")
    a.add_argument("--dpi", type=int, default=400, help="highest output resolution (default 400)")
    a.add_argument("--dewarp", choices=["auto", "on", "off"], default="auto",
                   help="flatten page curl near the spine (pages of a spread). auto: where the curl is visible")
    a.add_argument("--overhead", choices=["auto", "on", "off"], default="auto",
                   help="spreads scanned from above on a black ground (ScanSnap SV600): each page straightened between "
                        "its curved edges, hands holding the pages made white. auto: spreads with a black ground")
    a.add_argument("--binding", choices=["left", "right"], default="left",
                   help="left: the left page of a spread comes first (horizontal text); right: vertical text")
    a = cmd("setup"); a.add_argument("--ocr", action="store_true", help="install the text recognition (NDLOCR-Lite)")
    a.add_argument("--gpu", action="store_true", help="with --ocr: onnxruntime-gpu (NVIDIA CUDA)")
    a.add_argument("--sr", action="store_true", help="install the super-resolution engine (Real-ESRGAN, Vulkan)")
    a = cmd("doctor"); a.add_argument("--gpu", action="store_true", help="also run the super-resolution engine once (uses the GPU)")
    a = cmd("docs"); a.add_argument("--lang", choices=["en", "ja"])
    a = cmd("inbox"); a.add_argument("in_dir"); a.add_argument("out_dir"); a.add_argument("--staging", required=True)
    a = cmd("text"); a.add_argument("src")
    a.add_argument("--out", help="Markdown file to write (default: stdout; with --json, the result's text)")
    a.add_argument("--engine", choices=["auto", "layer", "ndlocr", "ai"], default="auto",
                   help="auto: per page, the PDF's text layer if it has one, else NDLOCR-Lite, else the local AI")
    a.add_argument("--pages", help="for example 1-5,8 (default: every page)")
    a.add_argument("--clean", action="store_true", help="straighten and lift the binding shadow before reading")
    a.add_argument("--ocr-device", choices=["auto", "cpu", "cuda"], default="auto",
                   help="NDLOCR-Lite on the GPU (cuda) or the CPU. auto: cuda when onnxruntime-gpu is installed")
    a.add_argument("--ai-url", help="OpenAI-compatible URL of an AI on this machine (instead of AI_URL)")
    a.add_argument("--ai-model", help="the model (instead of AI_MODEL)")
    a.add_argument("--ai-allow", help="hosts besides localhost that count as this machine, comma-separated "
                                      "(instead of AI_ALLOW)")
    a = cmd("split"); a.add_argument("images", nargs="+")
    a = cmd("spreads"); a.add_argument("pdf"); a.add_argument("--csv")
    a = cmd("pages"); a.add_argument("images", nargs="+"); a.add_argument("--csv")
    a.add_argument("--spine", choices=["left", "right"], help="default: left if the name ends in _R, else right")
    a = cmd("process"); a.add_argument("pdf"); a.add_argument("--out", required=True)
    a.add_argument("--first", type=int, default=1); a.add_argument("--last", type=int)
    a.add_argument("--flatten", action="store_true"); a.add_argument("--dewarp", action="store_true")
    a.add_argument("--no-deskew", action="store_true")
    a = cmd("guard"); a.add_argument("original"); a.add_argument("processed")
    a = cmd("upscale"); a.add_argument("page"); a.add_argument("--out", required=True)
    a.add_argument("--scale", type=int, default=4, help="default 4 (realesrgan-x4plus works at x4 only)")
    a = cmd("view"); a.add_argument("images", nargs="+"); a.add_argument("--out", required=True)
    a = cmd("layout"); a.add_argument("images", nargs="+", help="page images (or folders of them); _L/_R = left/right page")
    a.add_argument("--out", required=True, help="folder for the pages (same names, .jpg)")
    a.add_argument("--map", help="CSV of the affine map per page (default: <out>/map.csv)")
    a.add_argument("--size", choices=["auto", "a6", "b6", "a5", "b5", "a4", "b4", "a3", "letter"], default="auto")
    a.add_argument("--dpi", type=int, default=400, help="output resolution (default 400)")
    a.add_argument("--src-dpi", type=float, help="the images' resolution when the files do not say")
    a.add_argument("--deskew", choices=["on", "off"], default="on")
    a.add_argument("--binding", choices=["left", "right"], default="left")
    a.add_argument("--quality", type=int, default=90)
    a.add_argument("--workers", type=int)
    a.add_argument("--plain", help="folder for the same pages as scanned (no cleanup), on the same place")
    a.add_argument("--compact", nargs="?", const="on", default="off", choices=["on", "off"],
                   help="grey pages as 4-tone PNGs (2 bits; same names, .png), about a quarter of the JPEG's size; "
                        "pages with photos and the --plain pages stay JPEG (default off)")
    a.add_argument("--dewarp", choices=["auto", "on", "off"], default="off",
                   help="widen the glyphs squeezed by the page curl at the spine (auto: where visible); such pages get "
                        "a grid map (grid/<name>.json beside the map)")
    a.add_argument("--gpu", choices=["auto", "on", "off"], default="auto",
                   help="smooth the grain on the GPU, as make --gpu. auto: when there is a GPU")
    return ap


def _utf8_streams():
    """stdout / stderr in UTF-8: on Windows a pipe (the extension reads the CLI through one) is in the ANSI code page,
    and a Japanese message or file name stopped the CLI with UnicodeEncodeError (Octavo, 2026-12)."""
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure") and (s.encoding or "").lower().replace("-", "") != "utf8":
            s.reconfigure(encoding="utf-8")


def main(argv=None):
    _utf8_streams()
    args = _parser().parse_args(argv)
    args.json = getattr(args, "json", False)
    out = _Out(args.json)
    try:
        return _run(args, out) or 0
    except KeyboardInterrupt:
        raise
    except Exception as e:                                   # noqa: BLE001 - reported as one error line
        if os.environ.get("REFOLIO_DEBUG"):
            raise
        out.error(e if isinstance(e, (RuntimeError, OSError)) else f"{type(e).__name__}: {e}")
        return 1


def _imread(path, flag):
    import cv2
    im = cv2.imread(path, flag)
    if im is None:
        raise FileNotFoundError(t("cannot read the image {path}", path=path))
    return im


def _run(args, out):
    import cv2

    if args.cmd == "make":
        from .book import process_pdf
        if not os.path.isfile(args.src):
            raise FileNotFoundError(t("no such file: {path}", path=args.src))
        from . import ocr
        use_ocr = args.ocr == "on" or (args.ocr == "auto" and ocr.engine() is not None)
        if args.ocr == "on" and not ocr.engine():
            raise RuntimeError(t("text recognition is not installed (run `refolio setup --ocr`)"))
        from . import sr
        use_sr = args.sr == "on" or (args.sr == "auto" and sr.engine() is not None)
        if args.sr == "on" and not sr.engine():
            raise RuntimeError(t("the super-resolution engine is not installed (run `refolio setup --sr`)"))
        from . import gpu
        gpu_name = gpu.available() if args.gpu != "off" else None
        if args.gpu == "on" and not gpu_name:
            raise RuntimeError(t("no GPU to use (install it with `pip install refolio[gpu]`; a GPU driver with "
                                 "Vulkan, Metal or DX12 is needed)"))
        t0 = time.time()
        stats = {}
        n = process_pdf(args.src, args.dst, workers=args.workers, quality=args.quality, ocr=use_ocr,
                        ocr_device=args.ocr_device, sr=use_sr, sr_below=args.sr_below, sr_target=args.sr_target,
                        stats=stats, progress=lambda d, total, stage: out.progress(d, total, stage=stage),
                        layout=args.layout == "on", split=args.split, size=args.size, dpi=args.dpi, binding=args.binding,
                        dewarp=args.dewarp, compact=args.compact == "on", overhead=args.overhead,
                        fast=args.fast == "on", gpu=bool(gpu_name))
        srs = stats.get("sr")
        lay = stats.get("layout")
        text = t("Wrote {path} ({n|# page|# pages})", path=args.dst, n=n)
        if lay:
            text += "\n" + t("{s|# spread|# spreads} split; paper {size} ({w} x {h} mm), {dpi} dpi",
                              s=lay["spreads"], size=lay["size"].upper(), w=lay["mm"][0], h=lay["mm"][1], dpi=lay["dpi"])
            if lay["dewarped"]:
                text += "\n" + t("page curl flattened on {n|# page|# pages}", n=lay["dewarped"])
            if lay["overhead"]:
                text += "\n" + t("{n|# spread|# spreads} scanned from above: pages straightened between their edges",
                                  n=lay["overhead"])
            if lay["hand_check"]:
                text += "\n" + t("check pages {pages}: a hand lies on the print (left as scanned)",
                                  pages=", ".join(map(str, lay["hand_check"])))
            if lay["split_check"]:
                text += "\n" + t("check the split of scans {pages}: out of line with their neighbours",
                                  pages=", ".join(map(str, lay["split_check"])))
        if gpu_name and args.fast != "on":
            text += "\n" + t("grain smoothed on the GPU ({name})", name=gpu_name)
        if srs:
            text += "\n" + t("super-resolution: {a} pages used, {r} rejected by the glyph guard, {s} left as scanned",
                              a=srs["accepted"], r=srs["rejected"], s=srs["skipped"])
            if srs["error"]:
                text += "\n" + t("super-resolution stopped: {error}", error=srs["error"])
        out.result(dict(src=args.src, dst=args.dst, pages=n, seconds=round(time.time() - t0, 1), ocr=use_ocr,
                        sr=srs or None, layout=lay, gpu=gpu_name), text=text)

    elif args.cmd == "setup":
        done = {}
        if args.ocr:
            from . import ocr
            done["ocr"] = ocr.setup(gpu=args.gpu, log=out.say)
        if args.sr:
            from . import sr
            done["sr"] = sr.setup(log=out.say)
        if not done:
            raise RuntimeError(t("nothing to set up: give --ocr and/or --sr"))
        out.result(done, text=t("Set up: {what}", what=", ".join(done)))

    elif args.cmd == "doctor":
        from .doctor import human, report
        r = report(gpu=args.gpu)
        if args.json:
            out.result(r)
        else:
            print(human(r))

    elif args.cmd == "docs":
        from .docs import reference
        text = reference(args.lang)
        if args.json:
            out.result(dict(text=text))
        else:
            print(text)

    elif args.cmd == "text":
        from .pdftext import AI, to_text
        if not os.path.isfile(args.src):
            raise FileNotFoundError(t("no such file: {path}", path=args.src))
        ai = None
        if args.engine in ("auto", "ai"):
            ai = AI.from_settings(args.ai_url, args.ai_model, args.ai_allow)
        md, used = to_text(args.src, args.pages, args.engine, args.clean, ai, device=args.ocr_device,
                           progress=lambda d, n, stage: out.progress(d, n, stage=stage))
        if args.out:
            with open(args.out, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(md)
        engines = {str(p): e for p, e in used.items()}
        r = dict(src=args.src, pages=len(used), engines=engines, out=args.out)
        if not args.out:
            if not args.json:
                sys.stdout.write(md)
            r["text"] = md
        counts = {e: list(used.values()).count(e) for e in ("layer", "ndlocr", "ai") if e in used.values()}
        summary = ", ".join(f"{e} {n}" for e, n in counts.items())
        out.result(r, text=(t("Wrote {path} ({n|# page|# pages}: {engines})", path=args.out, n=len(used),
                                engines=summary) if args.out else None))

    elif args.cmd == "inbox":
        from .book import inbox
        log = []
        inbox(args.in_dir, args.out_dir, args.staging,
              log=(log.append if args.json else lambda m: print(time.strftime("[%F %T]"), m, flush=True)))
        out.result(dict(log=log))

    elif args.cmd == "split":
        from .gutter import find_split
        rows = [dict(image=f, **find_split(_imread(f, cv2.IMREAD_GRAYSCALE)).to_dict()) for f in args.images]
        if args.json:
            out.result(rows=rows)
        else:
            for r in rows:
                print(json.dumps(r, ensure_ascii=False))

    elif args.cmd == "spreads":
        from .gutter import consistent, find_split
        from .pipeline import pdf_image, pdf_pages
        rows, n = [], pdf_pages(args.pdf)
        for p in range(1, n + 1):
            g = pdf_image(args.pdf, p)
            s = find_split(g)
            rows.append(dict(page=p, width=g.shape[1], **s.to_dict()))
            out.progress(p, n)
        for i in consistent([r["x"] for r in rows], [r["width"] for r in rows]):
            rows[i]["outlier"] = 1
        out.result(rows=rows, csv_path=args.csv)

    elif args.cmd == "pages":
        from . import metrics
        rows = []
        for f in args.images:
            g = _imread(f, cv2.IMREAD_GRAYSCALE)
            side = _side(f, args.spine)
            d, w = metrics.shadow(g, side)
            rows.append(dict(image=os.path.basename(f), spine=side, edge_cut=round(metrics.edge_cut(g, side), 4),
                             shadow_depth=round(d, 3), shadow_width=round(w, 3), curvature=round(metrics.curvature(g), 4)))
        out.result(rows=rows, csv_path=args.csv)

    elif args.cmd == "process":
        from .pipeline import pdf_image, pdf_pages, process_spread
        os.makedirs(args.out, exist_ok=True)
        last = args.last or pdf_pages(args.pdf)
        written = []
        for p in range(args.first, last + 1):
            g = pdf_image(args.pdf, p)
            for side, img, rec in process_spread(g, f"{os.path.basename(args.pdf)}#{p}", deskew=not args.no_deskew,
                                                 do_flatten=args.flatten, do_dewarp=args.dewarp):
                stem = os.path.join(args.out, f"p{p:04d}_{side}")
                cv2.imwrite(stem + ".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 92])
                rec.save(stem + ".json")
                written.append(stem + ".jpg")
            out.progress(p - args.first + 1, last - args.first + 1)
        out.result(dict(out=args.out, images=written))

    elif args.cmd == "guard":
        from .sr import glyph_guard
        o, q = (_imread(f, cv2.IMREAD_GRAYSCALE) for f in (args.original, args.processed))
        worst, n, bad = glyph_guard(o, q)
        r = dict(glyphs=n, worst_iou=round(worst, 3), failed=bad[:50], n_failed=len(bad))
        if args.json:
            out.result(r)
        else:
            print(json.dumps(r))
        return 1 if bad else 0

    elif args.cmd == "upscale":
        from .sr import glyph_guard, upscale
        g = _imread(args.page, cv2.IMREAD_GRAYSCALE)
        u = upscale(g, args.scale)
        worst, n, bad = glyph_guard(g, u)
        r = dict(glyphs=n, worst_iou=round(worst, 3), failed=bad[:50], n_failed=len(bad), accepted=not bad)
        if bad:
            root, ext = os.path.splitext(args.out)
            rejected = root + ".rejected" + ext
            cv2.imwrite(rejected, u)                             # to look at which glyphs changed
            out.result(dict(r, out=None, rejected=rejected),
                       text=t("Not used: the shape changed in {bad} of {n} glyphs (worst agreement {worst}): {where}",
                              bad=len(bad), n=n, worst=f"{worst:.3f}", where=bad[:20]))
            return 1
        cv2.imwrite(args.out, u)
        out.result(dict(r, out=args.out),
                   text=t("Wrote {path} ({n} glyphs, worst agreement {worst})", path=args.out, n=n, worst=f"{worst:.3f}"))

    elif args.cmd == "layout":
        from .book import layout_images
        paths = []
        for f in args.images:
            if os.path.isdir(f):
                paths += sorted(os.path.join(f, n) for n in os.listdir(f)
                                if n.lower().endswith((".jpg", ".jpeg", ".png", ".tif", ".tiff")))
            else:
                paths.append(f)
        path = args.map or os.path.join(args.out, "map.csv")
        from . import gpu
        gpu_name = gpu.available() if args.gpu != "off" else None
        if args.gpu == "on" and not gpu_name:
            raise RuntimeError(t("no GPU to use (install it with `pip install refolio[gpu]`; a GPU driver with "
                                 "Vulkan, Metal or DX12 is needed)"))
        rows, info = layout_images(paths, args.out, args.size, args.dpi, args.src_dpi, args.deskew == "on",
                                   args.binding, args.quality, args.workers,
                                   lambda d, n, st: out.progress(d, n, stage=st), args.plain, args.dewarp,
                                   os.path.join(os.path.dirname(os.path.abspath(path)), "grid"), bool(gpu_name),
                                   args.compact == "on")
        _write(rows, path)
        out.result(dict(out=args.out, map=path, pages=len(rows), gpu=gpu_name, **info))

    elif args.cmd == "view":
        from . import illum
        os.makedirs(args.out, exist_ok=True)
        written = []
        for i, f in enumerate(args.images):
            dst = os.path.join(args.out, os.path.basename(f))
            cv2.imwrite(dst, illum.view(_imread(f, cv2.IMREAD_GRAYSCALE)), [cv2.IMWRITE_JPEG_QUALITY, 92])
            written.append(dst)
            out.progress(i + 1, len(args.images))
        out.result(dict(out=args.out, images=written))
    return 0


def _write(rows, path):
    if not rows:
        return
    keys = list(dict.fromkeys(k for r in rows for k in r))
    fh = open(path, "w", newline="", encoding="utf-8") if path else sys.stdout
    w = csv.DictWriter(fh, keys)
    w.writeheader()
    w.writerows(rows)
    if path:
        fh.close()


if __name__ == "__main__":
    sys.exit(main())

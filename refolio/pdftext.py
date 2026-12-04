"""`refolio text`: a PDF -> Markdown, one "=== page N ===" section per page (N = the page number in the PDF).

Engines, chosen per page with --engine auto:
  layer   the PDF's own text (a born-digital page, or a scan that already has a text layer)
  ndlocr  NDLOCR-Lite on the page as scanned (`refolio setup --ocr`); runs on this machine
  ai      a vision model behind an OpenAI-compatible /chat/completions on this machine (AI_URL, AI_MODEL)
auto: layer when the page has at least LAYER_MIN characters of text, else ndlocr when installed, else ai when set.

Nothing is drawn and the PDF is not changed: this only reads. layer and ndlocr send nothing anywhere. ai sends the
page (a 150 dpi PNG) only to localhost, a loopback address, or a host in the allow list (--ai-allow, else
AI_ALLOW); any other host is refused before anything is sent. No key is sent.

The instruction to the model is Octavo's templates/ai/ocr.md, so both tools ask the same.
"""
import base64
import ipaddress
import json
import os
import tempfile
import urllib.error
import urllib.parse
import urllib.request

import cv2

from . import __version__, config, pdfio
from .i18n import t

PAGE = "=== page {n} ==="
LAYER_MIN = 20                                               # non-space characters
AI_DPI = 150
AI_TIMEOUT = 300
PROMPT = """Transcribe all the text in this image as Markdown.

- Keep the reading order. Keep headings as headings, lists as lists, and tables as Markdown tables.
- Copy the text exactly as printed, in its own language and script. Do not translate, correct or
  summarize it.
- Mark a word you cannot read as [illegible].
- Leave out page headers, footers and page numbers.
- Output only the transcription, with no comments before or after it."""


def parse_pages(spec, n):
    """"1-5,8" -> [1, 2, 3, 4, 5, 8] (1-based, in order, within 1..n). None -> every page."""
    if not spec:
        return list(range(1, n + 1))
    out = []
    for part in spec.split(","):
        a, _, b = part.strip().partition("-")
        try:
            lo, hi = int(a), int(b) if b else int(a)
        except ValueError:
            raise RuntimeError(t("--pages: cannot read {spec} (for example 1-5,8)", spec=spec)) from None
        if lo < 1 or hi > n or lo > hi:
            raise RuntimeError(t("--pages {spec}: the PDF has {n|# page|# pages}", spec=spec, n=n))
        out += [p for p in range(lo, hi + 1) if p not in out]
    return out


def layer_text(doc, page):
    tp = doc[page - 1].get_textpage()
    try:
        return tp.get_text_range().replace("\r\n", "\n").replace("\r", "\n").strip()
    finally:
        tp.close()


def _chars(s):
    return sum(not c.isspace() for c in s)


# ---------------------------------------------------------------- the AI on this machine

class AI:
    def __init__(self, url, model, timeout, allow):
        self.url, self.model, self.timeout, self.allow = url.rstrip("/"), model, timeout, allow

    @classmethod
    def from_settings(cls, url=None, model=None, allow=None):
        """--ai-url / --ai-model when given (then the settings' AI_URL / AI_MODEL are not read), else the settings.
        Allow list: --ai-allow when given, else AI_ALLOW (not added together). None when no URL is set."""
        if url:
            model = model or ""
        else:
            url, model = config.get("AI_URL"), model or config.get("AI_MODEL")
        if not url:
            return None
        if not model:
            raise RuntimeError(t("no AI model is set: give --ai-model, or set AI_MODEL in {path}", path=config.path()))
        hosts = allow if allow is not None else config.get("AI_ALLOW", "")
        try:
            timeout = int(config.get("AI_TIMEOUT") or AI_TIMEOUT)
        except ValueError:
            timeout = AI_TIMEOUT
        return cls(url, model, timeout, tuple(h.strip().lower() for h in hosts.split(",") if h.strip()))

    def local(self):
        host = (urllib.parse.urlsplit(self.url).hostname or "").lower()
        if host == "localhost" or host in self.allow:
            return True
        try:
            return ipaddress.ip_address(host).is_loopback
        except ValueError:
            return False

    def check(self):
        if not self.local():
            raise RuntimeError(t("{url} is not on this machine: Refolio sends pages only to localhost or a host in "
                                 "--ai-allow / AI_ALLOW", url=self.url))

    def read(self, png):
        self.check()                                         # again right before sending, whoever calls this
        body = dict(model=self.model, stream=False, messages=[
            dict(role="system", content=PROMPT),
            dict(role="user", content=[dict(type="image_url", image_url=dict(
                url="data:image/png;base64," + base64.b64encode(png).decode("ascii")))])])
        req = urllib.request.Request(self.url + "/chat/completions", data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json",
                                              "User-Agent": f"refolio/{__version__}"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                got = json.loads(r.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:300].strip()
            raise RuntimeError(t("the AI at {url} answered {code}: {detail}", url=self.url, code=e.code,
                                 detail=detail or e.reason)) from e
        except (urllib.error.URLError, OSError) as e:
            raise RuntimeError(t("could not reach the AI at {url} ({reason})", url=self.url,
                                 reason=getattr(e, "reason", e))) from e
        except ValueError as e:
            raise RuntimeError(t("the AI at {url} did not answer in JSON", url=self.url)) from e
        try:
            return str(got["choices"][0]["message"]["content"]).strip()
        except (KeyError, IndexError, TypeError) as e:
            raise RuntimeError(t("the AI at {url} answered without a message", url=self.url)) from e


# ---------------------------------------------------------------- pages as images

def _clean(gray):
    """--clean: straighten the lines and lift the binding shadow (geometry + a smooth gain; no glyph is redrawn)."""
    from .geometry import estimate_skew, rotate
    from .illum import flatten
    a = estimate_skew(gray)
    if abs(a) > .05:
        gray, _ = rotate(gray, a)
    return flatten(gray)


_TURN = {90: cv2.ROTATE_90_CLOCKWISE, 180: cv2.ROTATE_180, 270: cv2.ROTATE_90_COUNTERCLOCKWISE}


class _Pages:
    """The pages of one PDF as images, upright (a stored scan is turned by the page's /Rotate; a rendered page
    already is)."""

    def __init__(self, src, clean):
        self.src, self.clean = src, clean
        self.info = pdfio.page_info(src)
        self.stored = [n == 1 for n, _bpp, _size in pdfio.image_info(src)]

    def scan(self, page):
        """The scan as stored (its own pixels), grey when cleaned."""
        im = pdfio.page_image(self.src, page)
        rot = self.info[page - 1][2] % 360
        if self.stored[page - 1] and rot in _TURN:
            im = cv2.rotate(im, _TURN[rot])
        if self.clean:
            return _clean(cv2.cvtColor(im, cv2.COLOR_BGR2GRAY))
        return im

    def png_for_ai(self, page):
        """A 150 dpi PNG of the page (as Octavo sends it); a page scanned below that is sent as it is."""
        w_pt, h_pt, _ = self.info[page - 1]
        im = self.scan(page)
        f = (max(w_pt, h_pt) / 72 * AI_DPI) / max(im.shape[:2])
        if f < 1:
            im = cv2.resize(im, (round(im.shape[1] * f), round(im.shape[0] * f)), interpolation=cv2.INTER_AREA)
        return cv2.imencode(".png", im)[1].tobytes()


# ---------------------------------------------------------------- the command

def to_text(src, pages=None, engine="auto", clean=False, ai=None, progress=None, device="auto"):
    """-> (markdown, {page: engine}). ai: an AI or None. progress(done, total, stage)."""
    from . import ocr
    report = progress or (lambda d, n, s: None)
    doc = pdfio.open_pdf(src)
    try:
        todo = parse_pages(pages, len(doc))
        text, used = {}, {}
        if engine in ("auto", "layer"):
            for p in todo:
                s = layer_text(doc, p)
                if engine == "layer" or _chars(s) >= LAYER_MIN:
                    text[p], used[p] = s, "layer"
    finally:
        doc.close()
    rest = [p for p in todo if p not in used]
    use = engine
    if engine == "auto" and rest:
        if ocr.engine():
            use = "ndlocr"
        elif ai:
            use = "ai"
        else:
            raise RuntimeError(t("pages {pages} have no text layer, and no text recognition is set up: run "
                                 "`refolio setup --ocr`, or set AI_URL and AI_MODEL in {path}",
                                 pages=_ranges(rest), path=config.path()))
    images = _Pages(src, clean)
    if use == "ndlocr" and rest:
        with tempfile.TemporaryDirectory() as d:
            for k, p in enumerate(rest):
                cv2.imwrite(os.path.join(d, f"p{p:05d}.png"), images.scan(p))
                report(k + 1, len(rest), "pages")
            lines = ocr.recognize_dir(d, progress=lambda k, n: report(k, n, "ndlocr"), device=device)
        for p in rest:
            text[p] = "\n".join(x["text"] for x in lines.get(f"p{p:05d}", []))
            used[p] = "ndlocr"
    elif use == "ai" and rest:
        if not ai:
            raise RuntimeError(t("no AI is set: give --ai-url and --ai-model, or set AI_URL and AI_MODEL in {path}",
                                 path=config.path()))
        ai.check()
        for k, p in enumerate(rest):
            report(k, len(rest), "ai")
            text[p] = ai.read(images.png_for_ai(p))
            used[p] = "ai"
        report(len(rest), len(rest), "ai")
    md = "\n\n".join(PAGE.format(n=p) + "\n\n" + text[p].rstrip() for p in todo) + "\n"
    return md, {p: used[p] for p in todo}


def _ranges(ps):
    out, i = [], 0
    while i < len(ps):
        j = i
        while j + 1 < len(ps) and ps[j + 1] == ps[j] + 1:
            j += 1
        out.append(str(ps[i]) if i == j else f"{ps[i]}-{ps[j]}")
        i = j + 1
    return ",".join(out)

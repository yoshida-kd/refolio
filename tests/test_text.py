"""`refolio text`: a PDF -> Markdown per page, from the text layer, NDLOCR-Lite (a stand-in engine here) or an AI
on this machine (a stand-in server here), and nothing sent to a host that is not on this machine."""
import http.server
import json
import os
import stat
import sys
import threading

import cv2
import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from refolio import book, pdftext  # noqa: E402
from test_cli_json import run  # noqa: E402

W, H = 600, 800
LAYER = [dict(box=(50, 50, 550, 90), text="文字層のある頁です。二十字を超える長さの行。", vertical=False)]


def _pdf(path, with_text=(True, False, False)):
    """Three pages; the ones in with_text carry an invisible text layer, the others are bare scans."""
    img = np.full((H, W), 255, np.uint8)
    cv2.putText(img, "SCAN", (100, 400), cv2.FONT_HERSHEY_SIMPLEX, 3, 0, 8)
    jpg = cv2.imencode(".jpg", img)[1].tobytes()
    book.write_pdf(path, [(W, H, 2, jpg, (300.0, 400.0, 0), LAYER if t else []) for t in with_text], text=True)


@pytest.fixture
def fake_ndlocr(tmp_path, monkeypatch):
    """An executable that answers like ndlocr-lite --json-only: one JSON per image, the text "OCR <stem>"."""
    script = tmp_path / "fake_ndlocr.py"
    script.write_text("""import json, os, sys
a = sys.argv
src, out = a[a.index("--sourcedir") + 1], a[a.index("--output") + 1]
os.makedirs(out, exist_ok=True)
for f in sorted(os.listdir(src)):
    stem = os.path.splitext(f)[0]
    d = {"contents": [[{"boundingBox": [[0, 0], [10, 0], [10, 10], [0, 10]], "text": "OCR " + stem,
                        "isVertical": "false", "confidence": 0.9}]]}
    json.dump(d, open(os.path.join(out, stem + ".json"), "w"))
""", encoding="utf-8")
    if os.name == "nt":                                      # no shebang on Windows: a .cmd that runs the script
        exe = tmp_path / "ndlocr-lite.cmd"
        exe.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
    else:
        exe = tmp_path / "ndlocr-lite"
        exe.write_text(f"#!{sys.executable}\n" + script.read_text(encoding="utf-8"), encoding="utf-8")
        exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("REFOLIO_NDLOCR", str(exe))
    return exe


@pytest.fixture
def fake_ai():
    """A stand-in for a local OpenAI-compatible server; records what it was sent."""
    got = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            got.append(dict(path=self.path, headers=dict(self.headers), body=body))
            ans = json.dumps({"choices": [{"message": {"content": f"AI page {len(got)}"}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(ans)))
            self.end_headers()
            self.wfile.write(ans)

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/v1", got
    srv.shutdown()


def test_pages_spec():
    assert pdftext.parse_pages("1-3,5,2", 6) == [1, 2, 3, 5]
    assert pdftext.parse_pages(None, 3) == [1, 2, 3]
    for bad in ("0-2", "4", "x", "3-1"):
        with pytest.raises(RuntimeError):
            pdftext.parse_pages(bad, 3)


def test_auto_layer_then_ndlocr(tmp_path, fake_ndlocr):
    f, md = str(tmp_path / "b.pdf"), str(tmp_path / "b.md")
    _pdf(f)
    code, lines = run("text", f, "--out", md, "--json")
    assert code == 0, lines
    r = lines[-1]
    assert set(r) == {"event", "src", "pages", "engines", "out"}
    assert r["pages"] == 3 and r["engines"] == {"1": "layer", "2": "ndlocr", "3": "ndlocr"} and r["out"] == md
    text = open(md, encoding="utf-8").read()
    parts = text.split("=== page ")
    assert [p.split(" ===")[0] for p in parts[1:]] == ["1", "2", "3"]
    assert "文字層のある頁です" in parts[1] and "OCR p00002" in parts[2] and "OCR p00003" in parts[3]


def test_text_in_the_result_without_out(tmp_path, fake_ndlocr):
    f = str(tmp_path / "b.pdf")
    _pdf(f)
    code, lines = run("text", f, "--pages", "2", "--json")
    r = lines[-1]
    assert code == 0 and r["engines"] == {"2": "ndlocr"} and r["out"] is None
    assert r["text"].startswith("=== page 2 ===\n\nOCR p00002")


def test_engine_layer_reads_nothing_else(tmp_path):
    f = str(tmp_path / "b.pdf")
    _pdf(f)
    code, lines = run("text", f, "--engine", "layer", "--json")
    r = lines[-1]
    assert code == 0 and set(r["engines"].values()) == {"layer"}
    assert "=== page 3 ===" in r["text"]


def test_no_engine_says_how(tmp_path):
    f = str(tmp_path / "b.pdf")
    _pdf(f)
    code, lines = run("text", f, "--json")
    assert code == 1 and lines[-1]["event"] == "error"
    assert "refolio setup --ocr" in lines[-1]["message"] and "AI_URL" in lines[-1]["message"]
    assert "2-3" in lines[-1]["message"]


def test_ai_on_this_machine(tmp_path, fake_ai):
    url, got = fake_ai
    f = str(tmp_path / "b.pdf")
    _pdf(f)
    code, lines = run("text", f, "--engine", "ai", "--ai-url", url, "--ai-model", "m1", "--pages", "2-3", "--json")
    r = lines[-1]
    assert code == 0, lines
    assert r["engines"] == {"2": "ai", "3": "ai"}
    assert "=== page 2 ===\n\nAI page 1" in r["text"] and "=== page 3 ===\n\nAI page 2" in r["text"]
    assert len(got) == 2 and got[0]["path"] == "/v1/chat/completions"
    b = got[0]["body"]
    assert b["model"] == "m1" and b["stream"] is False
    assert b["messages"][0]["content"] == pdftext.PROMPT
    png = b["messages"][1]["content"][0]["image_url"]["url"]
    assert png.startswith("data:image/png;base64,")
    assert "Authorization" not in got[0]["headers"]          # Refolio sends no key
    import base64
    im = cv2.imdecode(np.frombuffer(base64.b64decode(png.split(",", 1)[1]), np.uint8), cv2.IMREAD_UNCHANGED)
    assert im.shape[1] == W                                  # scanned at 144 dpi: sent as it is
    big = str(tmp_path / "hi.pdf")                           # the same scan on a 150 pt page: 288 dpi
    book.write_pdf(big, [(W, H, 2, cv2.imencode(".jpg", np.full((H, W), 255, np.uint8))[1].tobytes(),
                          (150.0, 200.0, 0))])
    im = cv2.imdecode(np.frombuffer(pdftext._Pages(big, False).png_for_ai(1), np.uint8), cv2.IMREAD_UNCHANGED)
    assert im.shape[1] == round(150 / 72 * 150)              # brought down to 150 dpi


def test_ai_from_the_settings_file(tmp_path, fake_ai, monkeypatch):
    url, got = fake_ai
    cfg = tmp_path / "env"
    cfg.write_text(f"AI_URL={url}\nAI_MODEL=from-file\n", encoding="utf-8")
    cfg.chmod(0o600)
    monkeypatch.setenv("REFOLIO_CONFIG", str(cfg))
    f = str(tmp_path / "b.pdf")
    _pdf(f)
    code, lines = run("text", f, "--json")                   # auto: no NDLOCR here, so the AI
    assert code == 0 and lines[-1]["engines"] == {"1": "layer", "2": "ai", "3": "ai"}
    assert got[0]["body"]["model"] == "from-file"
    # --ai-url given: the file's AI_MODEL is not used either
    code, lines = run("text", f, "--engine", "ai", "--ai-url", url, "--json")
    assert code == 1 and "--ai-model" in lines[-1]["message"]


def test_refuses_a_host_not_on_this_machine(tmp_path, fake_ai):
    url, got = fake_ai
    f = str(tmp_path / "b.pdf")
    _pdf(f)
    code, lines = run("text", f, "--engine", "ai", "--ai-url", "http://example.com/v1", "--ai-model", "m", "--json")
    assert code == 1 and "example.com" in lines[-1]["message"] and "AI_ALLOW" in lines[-1]["message"]
    ai = pdftext.AI("http://gpu-box:8000/v1", "m", 5, ())
    assert not ai.local()
    assert pdftext.AI("http://gpu-box:8000/v1", "m", 5, ("gpu-box",)).local()
    assert pdftext.AI("http://[::1]:8000/v1", "m", 5, ()).local()
    assert pdftext.AI("http://localhost:8000/v1", "m", 5, ()).local()
    assert got == []


def test_ai_allow_is_not_added_together(tmp_path, monkeypatch):
    cfg = tmp_path / "env"
    cfg.write_text("AI_URL=http://box-a/v1\nAI_MODEL=m\nAI_ALLOW=box-a\n", encoding="utf-8")
    cfg.chmod(0o600)
    monkeypatch.setenv("REFOLIO_CONFIG", str(cfg))
    assert pdftext.AI.from_settings().local()
    assert not pdftext.AI.from_settings(allow="box-b").local()     # --ai-allow replaces AI_ALLOW


def test_ndlocr_never_sends(tmp_path, fake_ndlocr, fake_ai, monkeypatch):
    url, got = fake_ai
    monkeypatch.setenv("REFOLIO_AI_URL", url)
    monkeypatch.setenv("REFOLIO_AI_MODEL", "m")
    f = str(tmp_path / "b.pdf")
    _pdf(f, (False, False, False))
    for eng in ("ndlocr", "auto", "layer"):
        code, lines = run("text", f, "--engine", eng, "--json")
        assert code == 0
    assert got == []


def test_rotated_scan_is_read_upright(tmp_path):
    img = np.full((H, W), 255, np.uint8)
    img[:, :50] = 0                                          # a dark band at the image's left
    jpg = cv2.imencode(".jpg", img)[1].tobytes()
    f = str(tmp_path / "r.pdf")
    book.write_pdf(f, [(W, H, 2, jpg, (300.0, 400.0, 90))])
    up = pdftext._Pages(f, clean=False).scan(1)
    assert up.shape[:2] == (W, H) and up[:50].mean() < 60   # turned clockwise: the band is at the top

"""The --json contract with the VS Code extension and AI agents (vscode-extension/src/cli.ts reads these lines):
JSON Lines on stdout, zero or more "progress" lines, then exactly one "result" or "error" line."""
import json
import os
import subprocess
import sys

import cv2

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from synth import spread  # noqa: E402
from test_pdfio import _write  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def run(*args):
    env = dict(os.environ, REFOLIO_LANG="en", PYTHONPATH=ROOT)
    r = subprocess.run([sys.executable, "-m", "refolio.cli", *args], capture_output=True, text=True, encoding="utf-8",
                       env=env)                         # the CLI writes UTF-8 (on Windows too)
    lines = [json.loads(x) for x in r.stdout.splitlines()]
    assert lines, r.stderr
    assert all(x["event"] == "progress" for x in lines[:-1]), lines
    assert lines[-1]["event"] in ("result", "error")
    return r.returncode, lines


def test_make(tmp_path):
    src, dst = str(tmp_path / "in.pdf"), str(tmp_path / "out.pdf")
    _write(src)
    code, lines = run("make", src, dst, "--workers", "1", "--ocr", "off", "--sr", "off", "--layout", "off", "--gpu",
                      "off", "--json")
    assert code == 0
    assert [(x["done"], x["total"]) for x in lines[:-1]] == [(1, 3), (2, 3), (3, 3)]
    r = lines[-1]
    assert r["event"] == "result" and r["pages"] == 3 and r["dst"] == dst and os.path.exists(dst)
    assert set(r) == {"event", "src", "dst", "pages", "seconds", "ocr", "sr", "layout", "gpu"}
    assert r["ocr"] is False and r["sr"] is None and r["layout"] is None and r["gpu"] is None
    assert {x["stage"] for x in lines[:-1]} == {"pages"}


def test_make_splits_spreads(tmp_path):
    from refolio import book
    g, _ = spread(shadow=.4)
    jpg = cv2.imencode(".jpg", g, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tobytes()
    src, dst = str(tmp_path / "in.pdf"), str(tmp_path / "out.pdf")
    # 2400 x 1600 px at 200 dpi: a 12 x 8 inch spread of two 6 x 8 inch (152 x 203 mm) pages
    book.write_pdf(src, [(g.shape[1], g.shape[0], 2, jpg, (864.0, 576.0, 0))] * 2)
    code, lines = run("make", src, dst, "--workers", "1", "--ocr", "off", "--sr", "off", "--json")
    assert code == 0
    r = lines[-1]
    assert r["pages"] == 4 and r["layout"]["spreads"] == 2
    assert [x["stage"] for x in lines[:-1]] == ["analyse"] * 2 + ["pages"] * 4
    assert set(r["layout"]) == {"size", "mm", "dpi", "scale", "spreads", "split_check", "dewarped", "overhead",
                                "hand_check"}


def test_json_before_the_command_works_too(tmp_path):
    code, lines = run("--json", "doctor")
    assert code == 0 and lines[-1]["event"] == "result"


def test_error_is_one_line(tmp_path):
    code, lines = run("make", str(tmp_path / "missing.pdf"), str(tmp_path / "o.pdf"), "--json")
    assert code == 1 and len(lines) == 1 and lines[0]["event"] == "error" and "missing.pdf" in lines[0]["message"]


def test_doctor_shape():
    code, lines = run("doctor", "--json")
    r = lines[-1]
    assert code == 0
    assert {"version", "python", "platform", "home", "packages", "ocr", "sr", "config"} == set(r) - {"event"}
    assert set(r["config"]) == {"path", "exists", "sources"} and r["config"]["exists"] is False
    assert set(r["packages"]) == {"opencv", "numpy", "pypdfium2"} and "engine" in r["sr"]
    assert set(r["ocr"]) == {"engine", "gpu_runtime"}
    assert "ok" not in r["sr"]                               # the GPU is touched only with --gpu


def test_guard_identity_and_rows(tmp_path):
    g, _ = spread(shadow=0)
    f = str(tmp_path / "p_R.png")
    cv2.imwrite(f, g[:, 1240:])
    code, lines = run("guard", f, f, "--json")
    assert code == 0 and lines[-1]["n_failed"] == 0 and lines[-1]["glyphs"] > 0
    code, lines = run("pages", f, "--json")
    assert code == 0 and lines[-1]["rows"][0]["spine"] == "left"


def test_docs_both_languages():
    for lang in ("en", "ja"):
        code, lines = run("docs", "--lang", lang, "--json")
        assert code == 0 and "refolio make" in lines[-1]["text"]

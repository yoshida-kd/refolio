"""The extension's output rules (vscode-extension/src/output.ts): where a clean PDF goes, what it is called, and which
PDFs of a folder are made. Runs the compiled output.js with node; skipped where it has not been compiled."""
import json
import os
import shutil
import subprocess

import pytest

EXT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "vscode-extension")
JS = os.path.join(EXT, "out", "output.js")

pytestmark = pytest.mark.skipif(not os.path.exists(JS) or shutil.which("node") is None,
                                reason="vscode-extension is not compiled (npx tsc -p vscode-extension)")


def node(expr, **values):
    code = (f"const o = require({json.dumps(JS)});\n"
            + "".join(f"const {k} = {json.dumps(v)};\n" for k, v in values.items())
            + f"process.stdout.write(JSON.stringify({expr}));")
    return json.loads(subprocess.run(["node", "-e", code], capture_output=True, text=True, check=True).stdout)


def test_names_and_folders(tmp_path):
    src = str(tmp_path / "scans" / "book.pdf")
    beside = {"folder": "", "name": "{name}_refolio"}
    assert node("o.outputFor(src, r)", src=src, r=beside) == str(tmp_path / "scans" / "book_refolio.pdf")
    assert node("o.outputFor(src, r)", src=src, r={"folder": "out", "name": "{name}"}) == \
        str(tmp_path / "scans" / "out" / "book.pdf")
    assert node("o.outputFor(src, r)", src=src, r={"folder": "/tmp/clean", "name": "clean-{name}.pdf"}) == \
        "/tmp/clean/clean-book.pdf"
    # a pattern without {name} is a suffix, as the old setting was; an empty one is the default
    assert node("o.namePattern('_refolio')") == "{name}_refolio"
    assert node("o.namePattern('.refolio')") == "{name}.refolio"
    assert node("o.namePattern('')") == "{name}_refolio"
    assert node("o.badName('a/{name}')") == "slash"
    assert node("o.badName('{name}?')") == "character"
    assert node("o.badName('{name}_refolio') ?? null") is None


def _touch(root, *names):
    for n in names:
        p = root / n
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"%PDF-1.4\n")


def test_a_folder_leaves_out_its_results(tmp_path):
    # c.refolio.pdf: a result of the default name up to 0.1.3 ({name}.refolio), still not a scan
    _touch(tmp_path, "a.pdf", "a_refolio.pdf", "b.pdf", "notes.txt", "sub/c.pdf", "sub/c.refolio.pdf", "sub/d.pdf")
    rule = {"folder": "", "name": "{name}_refolio"}
    b = node("o.collect(root, r, false)", root=str(tmp_path), r=rule)
    assert [os.path.basename(s) for s, _ in b["items"]] == ["a.pdf", "b.pdf"]
    assert b["existing"] == 1 and b["skippedResults"] == 1
    b = node("o.collect(root, r, true)", root=str(tmp_path), r=rule)
    assert [os.path.relpath(s, tmp_path) for s, _ in b["items"]] == ["a.pdf", "b.pdf", "sub/c.pdf", "sub/d.pdf"]
    assert node("o.hasPdfsBelow(root, r)", root=str(tmp_path), r=rule) is True


def test_an_out_folder_is_never_read_as_scans(tmp_path):
    # results named like the scans, in "out" beside them: the out folders are left alone
    _touch(tmp_path, "a.pdf", "out/a.pdf", "sub/b.pdf", "sub/out/b.pdf")
    rule = {"folder": "out", "name": "{name}"}
    b = node("o.collect(root, r, true)", root=str(tmp_path), r=rule)
    assert [(os.path.relpath(s, tmp_path), os.path.relpath(d, tmp_path)) for s, d in b["items"]] == \
        [("a.pdf", "out/a.pdf"), ("sub/b.pdf", "sub/out/b.pdf")]
    assert b["existing"] == 2


def test_one_output_folder_keeps_the_subfolders(tmp_path):
    _touch(tmp_path, "scans/a.pdf", "scans/x/a.pdf")
    rule = {"folder": str(tmp_path / "clean"), "name": "{name}"}
    b = node("o.collect(root, r, true)", root=str(tmp_path / "scans"), r=rule)
    assert [os.path.relpath(d, tmp_path) for _, d in b["items"]] == ["clean/a.pdf", "clean/x/a.pdf"]
    # the output folder inside the folder being made is left out
    _touch(tmp_path, "scans/clean/a.pdf")
    rule = {"folder": str(tmp_path / "scans" / "clean"), "name": "{name}"}
    b = node("o.collect(root, r, true)", root=str(tmp_path / "scans"), r=rule)
    assert [os.path.relpath(s, tmp_path) for s, _ in b["items"]] == ["scans/a.pdf", "scans/x/a.pdf"]

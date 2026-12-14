"""The extension's translations: every vscode.l10n.t('...') has a Japanese entry (and nothing unused), the manifest's
%keys% exist in both package.nls files, and the TypeScript types in cli.ts name the fields the CLI prints."""
import json
import os
import re

EXT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "vscode-extension")


def _src():
    d = os.path.join(EXT, "src")
    return "\n".join(open(os.path.join(d, f), encoding="utf-8").read() for f in sorted(os.listdir(d)) if f.endswith(".ts"))


def _l10n_keys():
    keys = set()
    for m in re.finditer(r"l10n\.t\(\s*'((?:[^'\\]|\\.)*)'", _src()):
        keys.add(re.sub(r"\\(.)", r"\1", m[1]))
    return keys


def test_runtime_bundle_matches_code():
    keys = _l10n_keys()
    ja = json.load(open(os.path.join(EXT, "l10n", "bundle.l10n.ja.json"), encoding="utf-8"))
    assert sorted(keys - set(ja)) == [], "missing Japanese"
    assert sorted(set(ja) - keys) == [], "unused Japanese"
    for k, v in ja.items():
        assert set(re.findall(r"\{\d+\}", k)) == set(re.findall(r"\{\d+\}", v)), k


def test_manifest_strings():
    pkg = open(os.path.join(EXT, "package.json"), encoding="utf-8").read()
    used = set(re.findall(r'"%([\w.]+)%"', pkg))
    for f in ("package.nls.json", "package.nls.ja.json"):
        nls = json.load(open(os.path.join(EXT, f), encoding="utf-8"))
        assert used == set(nls), f


def test_versions_agree():
    from refolio import __version__
    pkg = json.load(open(os.path.join(EXT, "package.json"), encoding="utf-8"))
    assert pkg["refolioCli"] == __version__                    # the CLI the extension installs
    assert re.fullmatch(r"\d+\.\d+\.\d+", pkg["version"])      # the Marketplace takes major.minor.patch only
    assert __version__.startswith(pkg["version"])              # 0.1.0b1 goes with the extension 0.1.0


def test_cli_ts_names_the_result_fields():
    """The fields cli.ts reads from `make` and `doctor` are the ones tests/test_cli_json.py pins."""
    src = open(os.path.join(EXT, "src", "cli.ts"), encoding="utf-8").read()

    def fields(name):
        body = re.search(r"interface %s \{(.*?)\n\}" % name, src, re.S)[1]
        return set(re.findall(r"^\s+(\w+)\??:", body, re.M))
    assert fields("MakeResult") == {"src", "dst", "pages", "seconds", "ocr", "sr", "layout", "gpu"}
    assert fields("DoctorResult") == {"version", "python", "platform", "home", "packages", "ocr", "sr", "config"}
    assert fields("ConfigStatus") == {"path", "exists", "sources"}


def test_third_party_licenses_go_into_the_package():
    """uv, PDFium (WebAssembly) and the Japanese font are shipped in the .vsix: their license texts must be there too
    (fetch-pdfium.mjs copies PDFium's and the notices at packaging; uv's are kept in third_party/uv, the font's beside it)."""
    assert os.path.isfile(os.path.join(EXT, "third_party", "uv", "LICENSE-MIT"))
    assert os.path.isfile(os.path.join(EXT, "third_party", "uv", "LICENSE-APACHE"))
    assert os.path.isfile(os.path.join(EXT, "third_party", "pdfium", "LICENSES.md"))
    assert os.path.isfile(os.path.join(EXT, "media", "fonts", "OFL.txt"))
    s = open(os.path.join(EXT, "scripts", "fetch-pdfium.mjs"), encoding="utf-8").read()
    assert "LICENSES.md" in s and "THIRD_PARTY_NOTICES.md" in s
    assert re.search(r"const SHA256 = '[0-9a-f]{64}'", s)                # the wasm is pinned
    ignore = open(os.path.join(EXT, ".vscodeignore"), encoding="utf-8").read()
    assert "third_party" not in ignore and "THIRD_PARTY" not in ignore
    uv = open(os.path.join(EXT, "bin", "UV_VERSION"), encoding="utf-8").read().split()[0] \
        if os.path.isfile(os.path.join(EXT, "bin", "UV_VERSION")) else None
    notes = open(os.path.join(os.path.dirname(EXT), "THIRD_PARTY_NOTICES.md"), encoding="utf-8").read()
    if uv:
        assert f"| {uv} |" in notes                                 # the notice names the uv that is shipped

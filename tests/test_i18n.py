"""Every t("...") in the code has a Japanese entry with the same slots, and the table has nothing unused."""
import ast
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from refolio import i18n  # noqa: E402
from refolio.lang_ja import MESSAGES  # noqa: E402


def _keys():
    keys = set()
    pkg = os.path.join(ROOT, "refolio")
    for name in os.listdir(pkg):
        if not name.endswith(".py"):
            continue
        tree = ast.parse(open(os.path.join(pkg, name), encoding="utf-8").read())
        for n in ast.walk(tree):
            if (isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "t" and n.args
                    and isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str)):
                keys.add(n.args[0].value)
    return keys


def _slots(s):
    return set(re.findall(r"(?<!\{)\{(\w+)(?:\|[^{}]*)?\}(?!\})", s))


def test_table_matches_code():
    keys = _keys()
    assert keys, "no t() calls found"
    assert sorted(keys - set(MESSAGES)) == [], "missing Japanese"
    assert sorted(set(MESSAGES) - keys) == [], "unused Japanese"
    for k in keys:
        assert _slots(k) == _slots(MESSAGES[k]), k


def test_plural_and_language(monkeypatch):
    monkeypatch.setenv("REFOLIO_LANG", "en")
    assert i18n.t("Wrote {path} ({n|# page|# pages})", path="a", n=1) == "Wrote a (1 page)"
    assert i18n.t("Wrote {path} ({n|# page|# pages})", path="a", n=3) == "Wrote a (3 pages)"
    monkeypatch.setenv("REFOLIO_LANG", "ja_JP.UTF-8")
    assert i18n.t("Wrote {path} ({n|# page|# pages})", path="a", n=3) == "a を書きました（3 頁）"

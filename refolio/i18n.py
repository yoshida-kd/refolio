"""Display language (the same scheme as Octavo and Priorwork).

Strings in the code are English; the Japanese is in lang_ja.py. Show them through t():

    print(t("Wrote {path} ({n|# page|# pages})", path=dst, n=n))

Language: REFOLIO_LANG (environment, then the settings file; ja* -> Japanese, anything else -> English), else LC_ALL / LC_MESSAGES / LANG, else English.
A missing translation prints the English (never fails). The VS Code extension passes REFOLIO_LANG from VS Code's
display language. Slots are `{name}` only (no str.format); `{n|# page|# pages}` picks the English singular or plural
(`#` inside a form is the number); the Japanese uses `{n}`. tests/test_i18n.py checks the table against the code.
"""
import os
import re

_SLOT = re.compile(r"(?<!\{)\{(\w+)\}(?!\})")
_PLURAL = re.compile(r"(?<!\{)\{(\w+)\|([^{}|]*)\|([^{}|]*)\}(?!\})")


def normalize(lang):
    return "ja" if (lang or "").lower().startswith("ja") else "en"


def language():
    from . import config
    v = config.get("REFOLIO_LANG")
    if v:
        return normalize(v)
    for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
        v = os.environ.get(var)
        if v:
            return normalize(v)
    return "en"


def _count(v):
    if isinstance(v, (list, tuple, set, dict)):
        return len(v)
    try:
        return int(str(v).replace(",", ""))
    except ValueError:
        return None


def fill(text, /, **kw):
    if not kw:
        return text

    def plural(m):
        name, one, other = m.groups()
        if name not in kw:
            return m.group(0)
        return (one if _count(kw[name]) == 1 else other).replace("#", str(kw[name]))
    text = _PLURAL.sub(plural, text)
    return _SLOT.sub(lambda m: str(kw[m.group(1)]) if m.group(1) in kw else m.group(0), text)


def t(s, /, **kw):
    table = {}
    if language() == "ja":
        from .lang_ja import MESSAGES as table
    return fill(table.get(s, s), **kw)

"""The settings file shared by Refolio, Priorwork and Octavo (one per machine).

Where: $REFOLIO_CONFIG, else ${XDG_CONFIG_HOME}/refolio/env on Linux when XDG_CONFIG_HOME is set, else
~/.config/refolio/env on every OS (Windows too: %USERPROFILE%\\.config\\refolio\\env).
Tools and models stay in paths.home(); only settings live here.

Format (.env): KEY=value per line; `#` starts a comment line; a value may be in "..." or '...'; no `export`, no
${...} expansion; unknown keys are ignored. Keys Refolio reads: REFOLIO_HOME, REFOLIO_ESRGAN, REFOLIO_NDLOCR,
REFOLIO_UV, REFOLIO_LANG, and AI_URL, AI_MODEL, AI_TIMEOUT, AI_ALLOW for `refolio text --engine ai`. Refolio never
reads an AI key.

Which value wins: the process environment under Refolio's name (REFOLIO_HOME, or REFOLIO_AI_URL for AI_URL), then
this file. A bare AI_URL in the environment is not read (it may belong to other software).
"""
import os
import re
import stat
import sys

_LINE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")
_cache = {}


def path():
    v = os.environ.get("REFOLIO_CONFIG")
    if v:
        return v
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg and sys.platform.startswith("linux"):
        return os.path.join(xdg, "refolio", "env")
    return os.path.join(os.path.expanduser("~"), ".config", "refolio", "env")


def parse(text):
    """The text of an env file -> {key: value}. A later line wins over an earlier one."""
    out = {}
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = _LINE.match(line)
        if not m:
            continue
        k, v = m.groups()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        out[k] = v
    return out


def _loose(p):
    """True when a POSIX file can be read by others than its owner (looser than 600)."""
    if os.name != "posix":
        return False
    return bool(os.stat(p).st_mode & (stat.S_IRWXG | stat.S_IRWXO))


def load(p=None):
    """{key: value} of the file (empty when there is none). Read again only when the file changes."""
    p = p or path()
    try:
        st = os.stat(p)
    except OSError:
        return {}
    key = (p, st.st_mtime_ns, st.st_size)
    if key not in _cache:
        with open(p, encoding="utf-8-sig") as fh:
            _cache[key] = parse(fh.read())
        if _loose(p):
            from .i18n import t
            print(t("refolio: {path} can be read by other users; it should be mode 600 (chmod 600 {path})", path=p),
                  file=sys.stderr)
    return _cache[key]


def _env_name(key):
    return key if key.startswith("REFOLIO_") else "REFOLIO_" + key


def lookup(key):
    """(value, source) with source "env", "file" or None. Empty values count as not set."""
    v = os.environ.get(_env_name(key))
    if v:
        return v, "env"
    v = load().get(key)
    if v:
        return v, "file"
    return None, None


def get(key, default=None):
    return lookup(key)[0] or default


KEYS = ("REFOLIO_HOME", "REFOLIO_ESRGAN", "REFOLIO_NDLOCR", "REFOLIO_UV", "REFOLIO_LANG",
        "AI_URL", "AI_MODEL", "AI_TIMEOUT", "AI_ALLOW")


def report():
    """For `doctor`: the file and where each setting Refolio reads comes from (values are not shown)."""
    p = path()
    return dict(path=p, exists=os.path.isfile(p), sources={k: s for k in KEYS for _v, s in [lookup(k)] if s})

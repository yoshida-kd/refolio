"""Where Refolio keeps the tools and models it downloads (shared by the CLI and the VS Code extension).

REFOLIO_HOME (environment, then the settings file: config.py) wins; otherwise the platform's per-user data folder:
    Linux    ${XDG_DATA_HOME:-~/.local/share}/refolio
    macOS    ~/Library/Application Support/refolio
    Windows  %LOCALAPPDATA%\\refolio
"""
import os
import sys

from . import config


def home():
    v = config.get("REFOLIO_HOME")
    if v:
        return v
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Application Support/refolio")
    if os.name == "nt":
        return os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~\\AppData\\Local"), "refolio")
    return os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "refolio")


def tools():
    return os.path.join(home(), "tools")

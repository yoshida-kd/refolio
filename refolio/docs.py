"""`refolio docs`: the reference for AI agents, shipped inside the package (refolio/docs/reference.<lang>.md)."""
from importlib import resources

from .i18n import language


def reference(lang=None):
    lang = lang or language()
    return resources.files("refolio").joinpath("docs", f"reference.{lang}.md").read_text(encoding="utf-8")

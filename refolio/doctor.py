"""What is installed: the report behind `refolio doctor` (and the extension's status in the sidebar).

Nothing here touches the GPU unless gpu=True (then the super-resolution engine runs once on a 16 px image).
"""
import platform
import sys

from . import __version__, config, ocr, paths, sr
from .i18n import t


def report(gpu=False):
    import cv2
    import numpy
    import pypdfium2
    r = dict(
        version=__version__,
        python=sys.version.split()[0],
        platform=f"{sys.platform}-{platform.machine().lower()}",
        home=paths.home(),
        packages=dict(opencv=cv2.__version__, numpy=numpy.__version__,
                      pypdfium2=pypdfium2.version.PYPDFIUM_INFO.version),
        ocr=dict(engine=ocr.engine(), gpu_runtime=ocr.has_gpu_runtime()),
        sr=dict(engine=sr.engine()),
        config=config.report(),
    )
    if gpu:
        r["sr"].update(sr.probe())
    return r


def human(r):
    lines = [f"refolio {r['version']}  (Python {r['python']}, {r['platform']})",
             t("data folder: {path}", path=r["home"]),
             "  " + ", ".join(f"{k} {v}" for k, v in r["packages"].items())]
    if r["ocr"]["engine"]:
        lines.append(t("text recognition: {path}", path=r["ocr"]["engine"])
                     + (" (onnxruntime-gpu)" if r["ocr"]["gpu_runtime"] else ""))
    else:
        lines.append(t("text recognition: not installed (refolio setup --ocr)"))
    c = r["config"]
    src = ", ".join(f"{k} ({t('environment') if v == 'env' else t('file')})" for k, v in c["sources"].items())
    lines.append(t("settings: {path}", path=c["path"]) if c["exists"] else t("settings: {path} (none)", path=c["path"]))
    if src:
        lines.append("  " + src)
    s = r["sr"]
    if s["engine"]:
        lines.append(t("super-resolution engine: {path}", path=s["engine"]))
    else:
        lines.append(t("super-resolution engine: not installed"))
    if "ok" in s:
        if s["ok"]:
            names = ", ".join(g["name"] for g in s["gpus"]) or "?"
            lines.append(t("GPU: works ({names})", names=names))
        else:
            lines.append(t("GPU: does not work ({error})", error=s["error"]))
    return "\n".join(lines)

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


WORKER_BYTES = 1.5e9     # a make / layout worker at its peak (METI 2009, 600 dpi spreads: 1.35 GB, 12-08)


def available_memory():
    """Bytes of memory free for new processes, or None when it cannot be told."""
    import sys
    try:
        if sys.platform.startswith("linux"):
            with open("/proc/meminfo") as f:
                for line in f:
                    if line.startswith("MemAvailable:"):
                        return int(line.split()[1]) * 1024
        elif sys.platform == "win32":
            import ctypes

            class M(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + \
                           [(n, ctypes.c_ulonglong) for n in ("total", "avail", "tpf", "apf", "tv", "av", "aev")]
            m = M()
            m.dwLength = ctypes.sizeof(M)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
                return int(m.avail)
        elif sys.platform == "darwin":                     # macOS frees file cache on demand: 70% of the total
            return int(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") * .7)
    except (OSError, ValueError, AttributeError):
        pass
    return None


def default_workers():
    """Processes for make / layout: one per CPU, as many as the free memory holds (WORKER_BYTES each). Half the
    CPUs (the rule before 12-08, for CPUs with two threads a core) left half of a CPU without them idle: METI 2009,
    79 pages on a 20-core Core Ultra 7 265K: 10 workers 82 s, 16 62.5 s, 20 64 s."""
    n = (os.process_cpu_count() if hasattr(os, "process_cpu_count") else None) or os.cpu_count() or 2
    mem = available_memory()
    if mem:
        n = min(n, int(mem // WORKER_BYTES))
    return max(1, n)

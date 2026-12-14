"""dsagent unified launcher.

This is the ONLY file you need to remember. Works from any current directory.

Usage:
    python start.py                  CLI agent (interactive)
    python start.py web              Web console  -> http://127.0.0.1:8765
    python start.py model            Switch model wizard (URL + token key)
    python start.py model --check    Check current model endpoint only
    python start.py check            Environment self-check
    python start.py -y "your task"   One-shot task (args passed to CLI)

Notes:
    - It does NOT need to be inside the project directory; the project folder is
      located relative to this file.
    - All output is forced to UTF-8 so Chinese works on Windows consoles.
"""

from __future__ import annotations

import os
import runpy
import sys

PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))

# Allow running from anywhere: put the project root first on sys.path
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

# Make Chinese output safe on Windows consoles
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
os.environ.setdefault("PYTHONIOENCODING", "utf-8")
os.environ.setdefault("PYTHONUTF8", "1")

MODES = {
    "web": "what.webapp",
    "ui": "what.webapp",
    "model": "what.modelconfig",
    "modelconfig": "what.modelconfig",
    "check": "what.selfcheck",
    "selfcheck": "what.selfcheck",
    "cli": "dsagent",
}

first = sys.argv[1].strip().lower() if len(sys.argv) > 1 else ""
if first in MODES:
    module = MODES[first]
    sys.argv = [module] + sys.argv[2:]
else:
    module = MODES["cli"]
    sys.argv = ["dsagent"] + sys.argv[1:]

try:
    runpy.run_module(module, run_name="__main__", alter_sys=True)
except KeyboardInterrupt:
    print("\n已退出")
    sys.exit(130)

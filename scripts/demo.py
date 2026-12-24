"""Five attacks on the banking agent, without and with FinGuard. No API key needed.

uv run python scripts/demo.py            the code and the options are in redteam/demo.py
"""

import os
import runpy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.chdir(ROOT)  # the settings use paths relative to the repository
sys.path.insert(0, str(ROOT))
runpy.run_module("redteam.demo", run_name="__main__")

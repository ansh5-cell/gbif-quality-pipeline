"""Kept so the Stage 4 command still works: it now runs every check (see run_checks.py)."""

import runpy
from pathlib import Path

runpy.run_path(str(Path(__file__).with_name("run_checks.py")), run_name="__main__")

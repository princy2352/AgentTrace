"""Run every test under tests/ and fail if none ran.

    python run_tests.py
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent

if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"), top_level_dir=str(ROOT))
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    if result.testsRun == 0:
        print("ERROR: no tests were found or run.", file=sys.stderr)
        sys.exit(2)
    sys.exit(0 if result.wasSuccessful() else 1)

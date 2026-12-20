"""A stand-in for the Claude API, for the test of the whole installation."""

import os
import pathlib
import sys
import threading

os.environ.setdefault("TEST_DATABASE_URL", "postgresql://none@none/none")
sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))
import conftest

c = conftest.Claude(("0.0.0.0", 9911))
print("stand-in for Claude is ready", flush=True)
threading.Event().wait()

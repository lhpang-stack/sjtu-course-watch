"""Shared offline regressions; no school requests, native alarms or user data."""
from pathlib import Path
import subprocess
import sys
root = Path(__file__).resolve().parents[1]
subprocess.run([sys.executable, str(root / "scripts/sync_version.py"), "--check"], cwd=root, check=True)
subprocess.run([sys.executable, "-X", "utf8", "-m", "unittest", "discover", "-s", "tests", "-v"], cwd=root, check=True)
files = [*sorted((root / "tests/extension").glob("test-*.cjs")), *sorted((root / "tests").glob("test_*.cjs"))]
subprocess.run(["node", "--test", *map(str, files)], cwd=root, check=True)

"""Source and native-build entry point. Works from any current directory."""
from pathlib import Path
import sys

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sjtu_course_watch.launcher import main

if __name__ == "__main__":
    raise SystemExit(main())

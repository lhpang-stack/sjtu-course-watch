"""Retain third-party notices supplied inside the desktop dependency wheels."""
import importlib.metadata
from pathlib import Path
import shutil
import sys


def main():
    destination = Path(sys.argv[1])
    destination.mkdir(parents=True, exist_ok=True)
    for name in ['pypinyin', 'numpy', 'PyYAML', 'opencc-python-reimplemented']:
        distribution = importlib.metadata.distribution(name)
        for entry in distribution.files:
            parts = Path(str(entry)).parts
            if not any('license' in part.lower() or 'copying' in part.lower() for part in parts):
                continue
            source = Path(distribution.locate_file(entry))
            if not source.is_file():
                continue
            target = destination / name / Path(*parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)


if __name__ == '__main__':
    main()

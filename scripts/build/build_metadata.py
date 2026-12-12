"""Shared provenance for both packages; a candidate is not a published Git tag."""
from pathlib import Path
import hashlib
import json
import runpy
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]


def build_metadata(target, architecture, python=None, *, runtime=None):
    version = runpy.run_path(str(ROOT / 'src/sjtu_course_watch/version.py'))
    runtime = runtime or json.loads(subprocess.check_output([
        str(python or sys.executable), '-c',
        "import importlib.metadata,json,platform; print(json.dumps({"
        "'python':platform.python_version(),"
        "'builder':'PyInstaller '+importlib.metadata.version('pyinstaller')}))",
    ], text=True))
    files = [path for folder in ['src', 'scripts', 'packaging', 'licenses']
             for path in (ROOT / folder).rglob('*')
             if path.is_file() and '__pycache__' not in path.parts and path.suffix != '.pyc']
    hashes = {path.relative_to(ROOT).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
              for path in sorted(files)}
    commit, dirty = None, None
    try:
        commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True,
                                         stderr=subprocess.DEVNULL).strip()
        dirty = bool(subprocess.check_output(['git', 'status', '--porcelain'], cwd=ROOT,
                                             text=True, stderr=subprocess.DEVNULL).strip())
    except (OSError, subprocess.CalledProcessError):
        pass  # A downloaded source archive still records exact file hashes.
    return {
        'product': 'sjtu-course-watch', 'version': version['VERSION'],
        'releaseChannel': version['RELEASE_CHANNEL'], 'protocol': version['PROTOCOL'],
        'revision': commit or 'source-tree', 'sourceCommit': commit, 'sourceDirty': dirty,
        'platform': target, 'architecture': architecture,
        **runtime,
        'sourceHashes': hashes,
    }

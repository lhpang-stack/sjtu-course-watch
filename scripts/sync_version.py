"""Keep browser version literals in sync with version.py (no runtime code generation)."""
import argparse
import json
from pathlib import Path
import re
import runpy

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--set', metavar='X.Y.Z', help='Set a new application version and update browser files')
    parser.add_argument('--check', action='store_true', help='Validate only; this is also the default')
    args = parser.parse_args()
    if args.set and args.check:
        parser.error('--set and --check are mutually exclusive')
    if args.set and not re.fullmatch(r'(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)', args.set):
        parser.error('Version must be X.Y.Z with non-negative integer components')
    source = ROOT/'src/sjtu_course_watch/version.py'
    if args.set:
        source.write_text(re.sub(r'VERSION = "[^"]+"', f'VERSION = "{args.set}"', source.read_text(encoding='utf-8')), encoding='utf-8')
    version = runpy.run_path(str(source))['VERSION']
    manifest_path = ROOT/'src/sjtu_course_watch/resources/extension/manifest.json'
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    if args.set:
        manifest['version'] = version
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    mismatches = [] if manifest['version'] == version else ['extension/manifest.json']
    for name in ['reader.js', 'worker.js']:
        path = ROOT/'src/sjtu_course_watch/resources/extension'/name
        value = path.read_text(encoding='utf-8')
        if args.set:
            value = re.sub(r"const VERSION = '[^']+'", f"const VERSION = '{version}'", value)
            path.write_text(value, encoding='utf-8')
        match = re.search(r"const VERSION = '([^']+)'", value)
        if not match or match[1] != version:
            mismatches.append(str(path.relative_to(ROOT)))
    if mismatches:
        raise SystemExit('Version mismatch: '+', '.join(mismatches))
    print('Version synchronized: '+version)


if __name__ == '__main__':
    main()

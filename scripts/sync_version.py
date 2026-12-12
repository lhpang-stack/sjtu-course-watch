"""Synchronize version literals and the RELEASE.md status from version.py."""
import argparse
import json
from pathlib import Path
import re
import runpy

ROOT = Path(__file__).resolve().parents[1]
SEMVER = r'(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)'


def replace_literal(content, pattern, replacement, name):
    substitute = replacement if callable(replacement) else lambda _: replacement
    content, count = re.subn(pattern, substitute, content, flags=re.M)
    if count != 1:
        raise SystemExit(f'Expected one version literal in {name}')
    return content


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--set', metavar='X.Y.Z', help='Set a new application version and update browser files')
    parser.add_argument('--check', action='store_true', help='Validate only; this is also the default')
    parser.add_argument('--channel', choices=['candidate', 'stable'], help='Set the build channel')
    parser.add_argument('--docs', action='store_true', help='Refresh the RELEASE.md version status')
    args = parser.parse_args(argv)
    if args.check and (args.set or args.channel or args.docs):
        parser.error('--check cannot be combined with updates')
    source = ROOT / 'src/sjtu_course_watch/version.py'
    metadata = runpy.run_path(str(source))
    version = args.set or metadata['VERSION']
    channel = args.channel or metadata['RELEASE_CHANNEL']
    released = metadata['LATEST_RELEASED_VERSION']
    if not all(re.fullmatch(SEMVER, value) for value in (version, released)):
        parser.error('Version must be X.Y.Z with non-negative integer components')
    if channel not in {'candidate', 'stable'}:
        raise SystemExit('Invalid release channel')
    if tuple(map(int, released.split('.'))) > tuple(map(int, version.split('.'))):
        raise SystemExit('Released version cannot exceed the source version')

    # Preflight every file before making any changes; --check never writes.
    updates = {}
    content = source.read_text(encoding='utf-8')
    if args.set:
        content = replace_literal(content, r'^VERSION = "[^"]+"', f'VERSION = "{version}"', source.name)
    if args.channel:
        content = replace_literal(content, r'^RELEASE_CHANNEL = "[^"]+"', f'RELEASE_CHANNEL = "{channel}"', source.name)
    if args.set or args.channel:
        updates[source] = content

    extension = ROOT / 'src/sjtu_course_watch/resources/extension'
    manifest_path = extension / 'manifest.json'
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    if args.set:
        manifest['version'] = version
        updates[manifest_path] = json.dumps(manifest, ensure_ascii=False, indent=2) + '\n'
    mismatches = [] if manifest['version'] == version else ['extension/manifest.json']
    for name in ['reader.js', 'worker.js']:
        path = extension / name
        value = path.read_text(encoding='utf-8')
        if args.set:
            value = replace_literal(value, r"^([ \t]*)const VERSION = '[^']+';",
                                    lambda match: f"{match[1]}const VERSION = '{version}';", name)
            updates[path] = value
        match = re.search(r"^[ \t]*const VERSION = '([^']+)';", value, flags=re.M)
        if not match or match[1] != version:
            mismatches.append(str(path.relative_to(ROOT)))
    if mismatches:
        raise SystemExit('Version mismatch: ' + ', '.join(mismatches))

    release_doc = ROOT / 'docs/development/RELEASE.md'
    state = '候选版，待验收' if channel == 'candidate' else '正式构建'
    status = ('<!-- version-status:start -->\n'
              '| 状态 | 版本 | 获取方式 |\n| --- | --- | --- |\n'
              f'| 已发布 | {released} | [GitHub Releases](https://github.com/lhpang-stack/sjtu-course-watch/releases/latest) |\n'
              f'| 当前源码（{state}） | {version} | [本机构建](../../packaging/README.md) · [实机验收](ACCEPTANCE.md) |\n'
              '<!-- version-status:end -->')
    content = release_doc.read_text(encoding='utf-8')
    marker = r'<!-- version-status:start -->[\s\S]*?<!-- version-status:end -->'
    current = re.findall(marker, content)
    if len(current) != 1:
        raise SystemExit('RELEASE.md must contain one version status section')
    if args.set or args.channel or args.docs:
        updates[release_doc] = re.sub(marker, lambda _: status, content)
    elif current[0] != status:
        raise SystemExit('RELEASE.md version status mismatch; run scripts/sync_version.py --docs')
    for path, value in updates.items():
        path.write_text(value, encoding='utf-8')
    print(f'Version synchronized: {version} ({channel}); latest release: {released}')


if __name__ == '__main__':
    main()

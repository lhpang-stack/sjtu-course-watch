"""Check the extracted Windows ZIP with no Python/Node on the child PATH."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from verify_local_service import run_check
from check_packaged_desktop import check_desktop


def main():
    archive = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(prefix='SJTU 解压 包测试 ') as directory:
        with zipfile.ZipFile(archive) as bundle:
            # Only accept members inside the isolated extraction directory.
            for member in bundle.namelist():
                if not (Path(directory)/member).resolve().is_relative_to(Path(directory).resolve()):
                    raise ValueError('Unsafe archive member')
            bundle.extractall(directory)
        binary = Path(directory)/'SJTU选课助手/SJTU选课助手.exe'
        report = run_check(binary)
        report['desktop'] = check_desktop(binary, archive, directory)
        report['archiveSha256'] = hashlib.sha256(archive.read_bytes()).hexdigest()
    output = archive.with_suffix('.smoke.json')
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())

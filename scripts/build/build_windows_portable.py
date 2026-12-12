"""Cross-build the embedded Windows desktop ZIP. A Windows smoke test is separate."""
import argparse
import ast
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

from build_metadata import build_metadata
from prepare_translation_models import prepare as prepare_models
from prepare_windows import TOOLS, compile_host, digest, prepare, verify
from windows_host import ROOT

NAME = "SJTU选课助手"


def copy_application(runtime, metadata):
    tracked = subprocess.check_output(["git", "ls-files", "-z", "src/sjtu_course_watch"],
                                      cwd=ROOT).decode().split("\0")
    for relative in filter(None, tracked):
        source = ROOT / relative
        if source.is_symlink() or digest(source) != metadata["sourceHashes"][relative]:
            raise ValueError(f"Unexpected source: {relative}")
        if source.suffix == ".py":
            ast.parse(source.read_text(encoding="utf-8"), filename=relative, feature_version=(3, 12))
        dest = runtime / source.relative_to(ROOT / "src")
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, dest)
    models = prepare_models()
    target = runtime / "sjtu_course_watch/resources/models"
    shutil.copytree(models / "zh_en", target / "zh_en")
    shutil.copyfile(models / "manifest.json", target / "manifest.json")
    notices = runtime / "licenses"
    notices.mkdir()
    for notice in (ROOT / "licenses").glob("*.txt"):
        shutil.copyfile(notice, notices / notice.name)
    shutil.copyfile(TOOLS / "toolchain/ziglang/LICENSE", notices / "Zig.txt")
    (runtime / "build-info.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")


def validate_archive(archive, temp, expected):
    with zipfile.ZipFile(archive) as bundle:
        names = bundle.namelist()
        if len(names) != len(set(n.casefold() for n in names)):
            raise ValueError("Duplicate Windows path")
        for name in names:
            if not name.startswith(NAME + "/") or any(c in name for c in ("\\", ":")) or ".." in name.split("/"):
                raise ValueError(f"Unexpected archive member: {name}")
        bundle.extractall(temp)
    root = temp / NAME
    runtime = root / "_internal"
    verify(root / (NAME + ".exe"), runtime)
    if json.loads((runtime / "build-info.json").read_text(encoding="utf-8")) != expected:
        raise ValueError("Build metadata changed")
    for source, checksum in expected["sourceHashes"].items():
        if source.startswith("src/") and digest(runtime / source[4:]) != checksum:
            raise ValueError(f"Application file mismatch: {source}")
    models = runtime / "sjtu_course_watch/resources/models"
    if set(p.name for p in models.iterdir()) != {"manifest.json", "zh_en"}:
        raise ValueError("Unexpected translation models")
    for filename in ("model/model.bin", "sentencepiece.model"):
        if digest(models / "zh_en" / filename) != digest(ROOT / "build/translation-models/models/zh_en" / filename):
            raise ValueError("Model mismatch")
    return len(names)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "dist/windows-portable")
    output = parser.parse_args().output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(TOOLS / "toolchain"))
    zig = subprocess.check_output([TOOLS / "toolchain/ziglang/zig", "version"], text=True).strip()
    metadata = build_metadata("Windows", "x64", runtime={"python": "3.12.10", "builder": "Zig " + zig})
    if metadata["sourceDirty"] is not False:
        raise RuntimeError("Use a clean Git checkout for delivery")
    metadata.update(signed=False, windowsExecutionVerified=False)
    with tempfile.TemporaryDirectory(dir=output) as temporary:
        stage = Path(temporary)
        root = stage / NAME
        runtime = root / "_internal"
        runtime.mkdir(parents=True)
        prepare(runtime)
        shutil.copyfile(compile_host(TOOLS), root / (NAME + ".exe"))
        shutil.copyfile(ROOT / "packaging/windows/INSTALL.zh-CN.txt", root / "开始使用.txt")
        copy_application(runtime, metadata)
        archive = stage / (NAME + "-Windows-x64.zip")
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=5) as bundle:
            for path in sorted(root.rglob("*")):
                if path.is_file():
                    bundle.write(path, path.relative_to(stage).as_posix())
        count = validate_archive(archive, stage / "解压 检查", metadata)
        checksum = digest(archive)
        report = dict(sourceCommit=metadata["sourceCommit"], sha256=checksum, entries=count,
                      staticChecksPassed=True, windowsExecutionVerified=False)
        archive.replace(output / archive.name)
        (output / (archive.stem + ".static.json")).write_text(json.dumps(report, indent=2))
        print(json.dumps(report))


if __name__ == "__main__":
    main()
